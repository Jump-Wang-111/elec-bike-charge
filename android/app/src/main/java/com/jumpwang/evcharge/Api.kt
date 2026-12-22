package com.jumpwang.evcharge

import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.ConnectionPool
import okhttp3.FormBody
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.coroutines.coroutineContext
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.random.Random

/** 平台(经由服务器)明确说令牌不能用(code 02)。令牌只在服务器上, 手机上没有, App 对此做不了什么 */
class TokenExpiredException(msg: String) : Exception(msg)

/** 请求没有成功: 连不上、超时、应答没传完、服务器回错误码……消息里写明原因 */
class NetworkException(msg: String) : Exception(msg)

/**
 * 把异常写成一行: 每一层都是"类名: 消息", 后面每一项是前面一项的原因, 用" ← "连接。
 */
internal fun describe(e: Throwable): String {
    val parts = ArrayList<String>()
    var t: Throwable? = e
    while (t != null && parts.size < 4) {
        parts += "${t.javaClass.simpleName}: ${t.message ?: "(没有消息)"}"
        t = t.cause?.takeIf { it !== t }
    }
    return parts.joinToString(" ← ")
}

/** 从 [t0](System.nanoTime) 到现在过了几秒, 写成一位小数 */
internal fun elapsedSec(t0: Long): String = String.format("%.1f", (System.nanoTime() - t0) / 1e9)

/** 界面上"正在重试"的那一行: 第几次、几秒后再试、这一次的原因(只取原因的第一句, 完整的原因在最终失败时才写) */
internal fun retryLine(attempt: Int, waitMs: Long, reason: String): String =
    "网络不稳，正在重试（第 $attempt 次，%.1f 秒后再试）：%s".format(waitMs / 1000.0, reason.substringBefore('（'))

/**
 * 车充安小程序 API 的客户端。从 1.3.0 起 App 不直接访问平台: 对平台的查询全部发给我们的服务器
 * (POST /platform/<接口名>, 服务器用自己的令牌去问平台, 再把平台的回答转回来)。
 * 平台只看到服务器的地址; 令牌不进手机; 平台换了域名只改服务器上的配置。
 * 从 1.3.1 起全校充电桩的名单也在服务器上维护(GET /piles), App 每次冷启动向服务器要一次。
 */
object Api {
    // ---------- 重试规则(用户 2026-11-30 定), 只写在 exchange 一处 ----------
    // 重试的情况: 请求没有完成(建连接失败、建连接超过 5 秒、等应答超过 15 秒、连接中途断开、应答没传完),
    //            或者服务器、公网网关回 502、503、504。
    // 不重试的情况: 200; 403(密钥不对)、404、429(请求过于频繁)和其他状态码; 平台回 code 02。
    // 最多重试 5 次, 重试前依次等 1、2、4、8、16 秒(各加 0 到 0.5 秒的随机量, 免得大家同时再发)。
    // 整个请求连同等待最多 45 秒, 到时间就掐断正在进行的请求。
    // 两类请求不重试: 上传现场记录(写操作, 重发会多记一条)和下载安装包(Updater 有自己的断点续传)。
    private val RETRY_CODES = setOf(502, 503, 504)
    private val WAITS_SEC = longArrayOf(1, 2, 4, 8, 16)
    private const val LIMIT_NANOS = 45_000_000_000L

    /** 发给服务器的所有请求共用这一个客户端: 建连接最多 5 秒, 两次收到数据之间最多 15 秒。
     *  同一台服务器的几个请求走同一条连接(服务器从 2026-11-30 起支持保持连接)。
     *  OkHttp 自带的"连接断了就悄悄换一条再试"关掉: 重试只由 exchange 按上面的规则做, 界面上显示的次数就是实际次数。
     *  空闲的连接 App 自己 60 秒就关(服务器是 65 秒关): App 放一会儿再回来时, 手里不会有一条已经被对方关掉、一发就失败的连接 */
    private val client = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false)
        .connectionPool(ConnectionPool(5, 60, TimeUnit.SECONDS))
        .build()

    // 下载安装包单独用一个客户端: 两次收到数据之间最多等 60 秒(文件有十几 MB, 网络慢时不能按接口的超时算)
    private val downloadClient = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    /** 到 45 秒上限时掐断请求用的定时器(整个 App 共用一个线程) */
    private val watchdog = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "evcharge-watchdog").apply { isDaemon = true }
    }

    /** 每次重试之前被调用一次: 第几次重试、要等多少毫秒、这一次失败的原因。界面上用它显示"正在重试" */
    fun interface RetryListener {
        fun onRetry(attempt: Int, waitMs: Long, reason: String)
    }

    /** 不关心重试过程的调用方用这个 */
    val NO_RETRY_LISTENER = RetryListener { _, _, _ -> }

    /**
     * 发一个请求, 读完应答, 返回 (HTTP 状态码, 正文)。失败时按上面的规则重试; 最后还是失败时抛 NetworkException,
     * 消息里写明原因和重试过几次。[retry] 为 false 时不重试(上传现场记录)。
     * 调用方所在的协程被取消(离开页面、重新刷新)时, 正在进行的请求和等待立刻停下, 抛 CancellationException。
     */
    private suspend fun exchange(
        req: Request,
        retry: Boolean,
        onRetry: RetryListener = NO_RETRY_LISTENER,
    ): Pair<Int, String> {
        val start = System.nanoTime()
        val deadline = start + LIMIT_NANOS
        var attempt = 0            // 已经重试了几次
        while (true) {
            val call = client.newCall(req)
            // 到 45 秒上限就掐断这个请求, 不等它自己的超时
            val timer = watchdog.schedule({ call.cancel() }, (deadline - System.nanoTime()).coerceAtLeast(0L), TimeUnit.NANOSECONDS)
            // 这一次失败的原因。请求成功(或者是不重试的状态码)时在上面 return 了
            val reason = try {
                val (code, text) = call.await()
                if (!retry || code !in RETRY_CODES) return code to text
                val why = messageOf(text)          // 服务器给的说明; 没有说明时只写状态码。说明放在句尾的括号里: 界面上"正在重试"的那一行只取第一个括号之前的部分(retryLine)
                if (why.isEmpty()) "服务器返回异常，HTTP $code" else "服务器返回异常，HTTP $code（$why）"
            } catch (e: IOException) {
                transportReason(e, deadline)
            } finally {
                timer.cancel(false)
            }
            coroutineContext.ensureActive()          // 被取消时从这里抛出 CancellationException, 不再重试
            if (!retry) throw NetworkException(reason)
            if (attempt >= WAITS_SEC.size) {
                throw NetworkException("已重试 $attempt 次，还是不行。最后一次的原因：$reason，一共用了 ${elapsedSec(start)} 秒")
            }
            val waitMs = WAITS_SEC[attempt] * 1000 + Random.nextLong(0, 500)
            if (System.nanoTime() + waitMs * 1_000_000 >= deadline) {
                throw NetworkException("已到 45 秒上限，不再重试（已重试 $attempt 次）。最后一次的原因：$reason")
            }
            onRetry.onRetry(attempt + 1, waitMs, reason)
            delay(waitMs)
            attempt++
        }
    }

    /**
     * 发出这个请求并读完正文, 返回 (HTTP 状态码, 正文)。
     * 建连接、发请求、读正文都在这个可取消的等待里: 协程被取消时立刻掐断请求, 读正文也不会拖到超时。
     */
    private suspend fun Call.await(): Pair<Int, String> = suspendCancellableCoroutine { cont ->
        enqueue(object : Callback {
            override fun onResponse(call: Call, response: Response) {
                try {
                    val text = response.body?.string() ?: throw IOException("服务器没有返回内容，HTTP ${response.code}")
                    cont.resume(response.code to text)
                } catch (e: IOException) {
                    cont.resumeWithException(e)          // 读正文时出错: 应答没传完
                } finally {
                    response.close()
                }
            }

            override fun onFailure(call: Call, e: IOException) {
                cont.resumeWithException(e)
            }
        })
        cont.invokeOnCancellation { cancel() }
    }

    /** "请求没有完成"的原因写成一句用户能看懂的话, 后面带异常的原样描述 */
    private fun transportReason(e: IOException, deadline: Long): String {
        val what = when {
            System.nanoTime() >= deadline -> "已到 45 秒上限，请求已停止"
            e is java.net.UnknownHostException -> "找不到这个服务器地址"
            e is java.net.SocketTimeoutException && (e.message ?: "").contains("connect") ->
                "5 秒内没有连上服务器"
            e is java.net.SocketTimeoutException -> "15 秒内没有收到服务器完整回复"
            e is java.net.ConnectException -> "连不上服务器"
            e is java.io.EOFException || (e.message ?: "").contains("unexpected end of stream", ignoreCase = true) ->
                "没有收完服务器的回复"
            else -> "连接中途出了问题"
        }
        return "$what（${describe(e)}）"
    }

    private fun messageOf(text: String): String = try {
        JSONObject(text).optString("msg")
    } catch (e: Exception) { "" }.ifEmpty { text.take(60) }

    // ---------- 查询平台(经由服务器) ----------

    /**
     * 扫码得到的码 -> (GID, 运营商编号)。qrType 是 QrCode.TYPE_DEVICE(设备码)或 TYPE_CHANNEL(插口码),
     * 原样作为 qrCodeType 交给服务器; 两种码平台都回它所属的设备
     */
    suspend fun deviceByQr(baseUrl: String, qrDevice: String, qrType: String = QrCode.TYPE_DEVICE,
                           onRetry: RetryListener = NO_RETRY_LISTENER): Pair<String, String> {
        val body = FormBody.Builder()
            .add("qrCodeType", qrType)
            .add("qrCode", qrDevice)
            .build()
        val d = platform(baseUrl, "getChargingBikeByQrCode.do", body, onRetry).optJSONObject("data")
            ?: throw IllegalStateException("找不到这台充电桩")
        val gid = d.optString("GID").ifEmpty { throw IllegalStateException("这台充电桩缺少编号信息") }
        return gid to d.optString("operatorId")
    }

    /** GID -> 全部插口实时状态 + 场地/设备名 */
    suspend fun stationStatus(
        baseUrl: String, gid: String, operatorId: String,
        onRetry: RetryListener = NO_RETRY_LISTENER,
    ): StationSnapshot {
        val body = FormBody.Builder()
            .add("operatorId", operatorId)
            .add("GID", gid)
            .build()
        val d = platform(baseUrl, "chargingBike.do", body, onRetry).optJSONObject("data")
            ?: throw IllegalStateException("暂无数据")
        val cm = d.optJSONObject("channelMap") ?: JSONObject()
        val channels = mutableListOf<Channel>()
        for (key in cm.keys()) {
            val c = cm.optJSONObject(key) ?: continue
            channels.add(
                Channel(
                    no = key.toIntOrNull() ?: continue,
                    status = c.optString("channelStatus", "?"),
                    startChargeTime = if (c.isNull("startChargeTime")) null
                    else c.optLong("startChargeTime", 0L).let { if (it <= 0) null else it },
                    chargedQuantity = c.optDouble("chargedQuantity", 0.0),
                    userId = if (c.isNull("userId")) null else c.optLong("userId", 0),
                )
            )
        }
        return StationSnapshot(
            channels = channels.sortedBy { it.no },
            deviceName = d.optString("deviceName").trim().ifEmpty { null },   // 平台有些名字带首尾空格
        )
    }

    /**
     * 全校页的概况: 只要名单里这些设备的空闲数、总数和是否在线。服务器向平台问的是"学校中心 1.5 公里内",
     * 再只留下 [gids] 里的设备; 10 秒内所有人的请求共用同一份回答(服务器上做, App 不用管)。
     */
    suspend fun nearbyOverview(
        baseUrl: String, gids: Collection<String>,
        onRetry: RetryListener = NO_RETRY_LISTENER,
    ): Map<String, NearbyStatus> {
        val body = FormBody.Builder()
            .add("gids", gids.joinToString(","))
            .build()
        val list = platform(baseUrl, "getNearDevice.do", body, onRetry).optJSONObject("data")?.optJSONArray("deviceList")
            ?: JSONArray()
        val out = HashMap<String, NearbyStatus>()
        for (i in 0 until list.length()) {
            val e = list.optJSONObject(i) ?: continue
            val gid = e.optString("GID")
            if (gid.isEmpty()) continue
            // 离线的设备没有插口数字段
            out[gid] = NearbyStatus(
                free = if (e.has("freeChannel")) e.optInt("freeChannel") else null,
                total = if (e.has("allChannel")) e.optInt("allChannel") else null,
                online = e.optString("deviceStatus") == "在线",
            )
        }
        return out
    }

    /**
     * POST /platform/<接口名>。只带业务字段: openId、令牌、timestamp 都由服务器填。
     * 服务器只要拿到平台的回答就回 200(平台的 code 原样在里面); 没问成平台才回 502/503(会先按规则重试)。
     */
    private suspend fun platform(baseUrl: String, api: String, body: FormBody, onRetry: RetryListener): JSONObject {
        val req = Request.Builder().url(relayUrl(baseUrl, "/platform/$api")).post(body).build()
        val (code, text) = exchange(req, retry = true, onRetry)
        val o = try {
            JSONObject(text)
        } catch (e: Exception) {
            throw IllegalStateException("服务器返回的内容格式不对，HTTP $code：${text.take(80)}")
        }
        if (code != 200) {
            throw NetworkException(o.optString("msg").ifEmpty { "服务器返回异常，HTTP $code" })
        }
        val p = o.optJSONObject("platform")
            ?: throw IllegalStateException("服务器回复里没有充电平台的数据，HTTP $code：${text.take(80)}")
        when (p.optString("code")) {
            "00" -> return p
            "02" -> throw TokenExpiredException("服务器上的令牌已过期")   // 平台明确判定，事实
            else -> throw IllegalStateException(p.optString("msg", "查询失败"))
        }
    }

    // ---------- 服务器的其他接口 ----------

    /** 把服务器地址和接口名拼成完整URL。baseUrl 可带查询串，如 http://host:8734/?key=abc */
    private fun relayUrl(baseUrl: String, api: String): String {
        val base = baseUrl.trim()
        val qi = base.indexOf('?')
        val path = if (qi >= 0) base.substring(0, qi) else base
        val query = if (qi >= 0) base.substring(qi) else ""
        return path.trimEnd('/') + api + query
    }

    /**
     * 从服务器取指定设备的位置(GCJ-02): GID -> 平台登记的位置。
     * 平台自己的查询接口只能按中心点加半径查，而且很慢(返回上千条要近一分钟)，所以由服务器每 2 小时
     * 拉一次全表；App 只取自己列表里的那几台(请求带上编号，响应约 1KB；不带编号会返回整张表 388KB)。
     * gids 不能为空。失败时抛 NetworkException，消息说明原因。
     */
    suspend fun fetchDeviceLocations(
        baseUrl: String, gids: Collection<String>,
        onRetry: RetryListener = NO_RETRY_LISTENER,
    ): Map<String, DeviceLocation> {
        val url = relayUrl(baseUrl, "/devices").toHttpUrl().newBuilder()
            .addQueryParameter("gids", gids.joinToString(","))
            .build()
        val req = Request.Builder().url(url).get().build()
        val (code, text) = exchange(req, retry = true, onRetry)
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "服务器返回异常，HTTP $code" })
        }
        val devices = try { JSONObject(text).optJSONObject("devices") } catch (e: Exception) { null }
            ?: throw IllegalStateException("位置表格式不对")
        val out = HashMap<String, DeviceLocation>()
        for (gid in devices.keys()) {
            val o = devices.optJSONObject(gid) ?: continue
            val lat = o.optDouble("lat")
            val lng = o.optDouble("lng")
            if (lat.isNaN() || lng.isNaN()) continue
            out[gid] = DeviceLocation(lat, lng, o.optString("address"),
                o.optString("name").ifEmpty { null })
        }
        return out
    }

    /**
     * 从服务器取现场记录的桩位置(GCJ-02): 桩编号 -> 分组后的结果(每台桩记录最多的一组)。
     * 失败时抛 NetworkException, 消息说明原因
     */
    suspend fun fetchFixes(baseUrl: String, onRetry: RetryListener = NO_RETRY_LISTENER): Map<String, PileFix> {
        val (code, text) = exchange(Request.Builder().url(relayUrl(baseUrl, "/fixes")).get().build(), retry = true, onRetry)
        if (code == 404) {
            throw NetworkException("服务器还没升级，暂不支持现场记录，HTTP 404")
        }
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "服务器返回异常，HTTP $code" })
        }
        return try {
            parseFixes(text)
        } catch (e: IllegalStateException) {
            throw NetworkException(e.message ?: "现场记录格式不对")
        }
    }

    /**
     * 上传一条现场记录(桩编号、位置 GCJ-02、精度、名字), 返回服务器分组之后这台桩的结果。
     * 这是写操作, 不重试(重发会多记一条); 没传成功时抛 NetworkException, 由用户决定要不要再点一次。
     * 服务器认为不合格(位置不在学校范围、精度超限、名字太长等)时, 它给的原因原样放在消息里
     */
    suspend fun uploadFix(baseUrl: String, gid: String, lat: Double, lng: Double, acc: Float, name: String): PileFix {
        val body = JSONObject().put("gid", gid)
            .put("lat", Math.round(lat * 1e6) / 1e6)
            .put("lng", Math.round(lng * 1e6) / 1e6)
            .put("acc", Math.round(acc * 10) / 10.0)
            .put("name", name)
        val req = Request.Builder()
            .url(relayUrl(baseUrl, "/fix"))
            .post(body.toString().toRequestBody("application/json; charset=utf-8".toMediaType()))
            .build()
        val (code, text) = exchange(req, retry = false)
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "服务器返回异常，HTTP $code" })
        }
        return try {
            parseUploadedFix(gid, text)
        } catch (e: IllegalStateException) {
            throw NetworkException(e.message ?: "现场记录格式不对")
        }
    }

    /** 问服务器最新发布的版本。还没有发布过时返回 null。失败时抛 NetworkException, 消息说明原因 */
    suspend fun fetchLatestRelease(baseUrl: String, onRetry: RetryListener = NO_RETRY_LISTENER): AppRelease? {
        val (code, text) = exchange(Request.Builder().url(relayUrl(baseUrl, "/app/latest")).get().build(), retry = true, onRetry)
        if (code == 404) {
            throw NetworkException("服务器还没升级，暂不支持应用更新，HTTP 404")
        }
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "服务器返回异常，HTTP $code" })
        }
        return try {
            parseLatestRelease(text)
        } catch (e: IllegalStateException) {
            throw NetworkException(e.message ?: "版本信息格式不对")
        }
    }

    // ---------- 全校充电桩的名单(1.3.1 起在服务器上维护) ----------

    /**
     * 向服务器取全校充电桩的名单。名单在服务器上维护(加桩、删桩不用发新的安装包), App 不再自带一份。
     * 带上本机存着的版本([version] 是上一份名单文件内容的 SHA-256): 没有变时服务器回 304, 返回 null;
     * 变了回 200 和整份名单。网络不好时按规则重试。失败时抛 NetworkException, 消息写明原因
     */
    suspend fun fetchSchoolPiles(baseUrl: String, version: String, onRetry: RetryListener = NO_RETRY_LISTENER): SchoolPiles? {
        val b = Request.Builder().url(relayUrl(baseUrl, "/piles")).get()
        if (version.isNotEmpty()) b.header("If-None-Match", "\"$version\"")
        val (code, text) = exchange(b.build(), retry = true, onRetry)
        if (code == 304) return null
        if (code == 404) {
            throw NetworkException("服务器还没升级，暂不支持全校名单，HTTP 404")
        }
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "服务器返回异常，HTTP $code" })
        }
        return try {
            parseSchoolPiles(text)
        } catch (e: IllegalStateException) {
            throw NetworkException(e.message ?: "名单格式不对")
        }
    }

    /**
     * 准备一个"下载安装包"的请求(从第 fromByte 个字节开始; 为 0 时是要整个文件), 还没有发出。
     * 返回 okhttp3.Call 是为了让调用方在暂停、取消时能把它掐断。必须放在 IO 线程调用
     */
    fun apkDownloadCall(baseUrl: String, fromByte: Long): Call {
        val b = Request.Builder().url(relayUrl(baseUrl, "/app/apk")).get()
        if (fromByte > 0) b.header("Range", "bytes=$fromByte-")
        return downloadClient.newCall(b.build())
    }
}
