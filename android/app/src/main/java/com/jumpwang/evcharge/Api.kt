package com.jumpwang.evcharge

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Call
import okhttp3.FormBody
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class TokenExpiredException(msg: String) : Exception(msg)

/** 网络不可达（连接失败/超时/DNS）——与令牌状态无关，不要触发换令牌逻辑 */
class NetworkException(msg: String) : Exception(msg)

/**
 * 把异常写成一行: 每一层都是"类名: 消息", 后面每一项是前面一项的原因, 用" ← "连接。
 * App 不自动重试(下载安装包是唯一的例外, 见 Updater), 失败的原因要原样给用户看, 由用户决定什么时候再刷新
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

/** 车充安小程序API客户端（接口地址/参数经由小程序包逆向验证） */
object Api {
    private const val BASE = "https://mini.99cda.com/cda-mini-program/"

    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    private val relayClient = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(50, TimeUnit.SECONDS) // 中继可能需要拉起小程序重扫，耗时较长
        .build()

    // 下载安装包单独用一个客户端: 两次收到数据之间最多等 60 秒(文件有十几 MB, 网络慢时不能按接口的超时算)
    private val downloadClient = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    var openId: String = ""
    var authorization: String = ""

    /** 设备号(16位) -> GID等设备元信息 */
    suspend fun deviceByQr(qrDevice: String): Pair<String, String> =
        withContext(Dispatchers.IO) {
            val body = FormBody.Builder()
                .add("openId", openId)
                .add("qrCodeType", "device")
                .add("qrCode", qrDevice)
                .build()
            val o = post("getChargingBikeByQrCode.do", body)
            val d = o.optJSONObject("data") ?: throw IllegalStateException("设备不存在")
            val gid = d.optString("GID").ifEmpty { throw IllegalStateException("设备无GID") }
            gid to d.optString("operatorId")
        }

    /** GID -> 全部插口实时状态 + 场地/设备名 */
    suspend fun stationStatus(gid: String, operatorId: String): StationSnapshot =
        withContext(Dispatchers.IO) {
            val body = FormBody.Builder()
                .add("openId", openId)
                .add("operatorId", operatorId)
                .add("timestamp", System.currentTimeMillis().toString())
                .add("GID", gid)
                .build()
            val o = post("chargingBike.do", body)
            val d = o.optJSONObject("data") ?: throw IllegalStateException("无数据")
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
            StationSnapshot(
                channels = channels.sortedBy { it.no },
                deviceName = d.optString("deviceName").trim().ifEmpty { null },   // 平台有些名字带首尾空格
            )
        }

    /**
     * 一次请求取得学校周边每台设备的空闲数、总数和是否在线。全校页的概况用这个, 不逐台查。
     * 接口按"中心点+半径"查, 返回的设备跨运营商, 由调用方按自己的名单筛选。
     * 实测(2026-11-24): 中心为学校中心、半径 1500 米时返回 83 台, 28KB, 约 2.7 秒。必须放在 IO 线程调用。
     */
    suspend fun nearbyOverview(): Map<String, NearbyStatus> = withContext(Dispatchers.IO) {
        val body = FormBody.Builder()
            .add("openId", openId)
            .add("operatorId", "100664")
            .add("timestamp", System.currentTimeMillis().toString())
            // 参数名是"纬度,经度", 实际必须传"经度,纬度"(2026-11-23 对照实验确认)
            .add("latitudeAndLongitude", "116.316,39.960")
            .add("distance", "1500")
            .add("offSet", "0")
            .add("pageSize", "500")
            .build()
        val list = post("getNearDevice.do", body).optJSONObject("data")?.optJSONArray("deviceList") ?: JSONArray()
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
        out
    }

    private fun post(api: String, body: FormBody): JSONObject {
        val req = Request.Builder()
            .url(BASE + api)
            .header("authorization", authorization)
            .post(body)
            .build()
        val t0 = System.nanoTime()
        val resp = try {
            client.newCall(req).execute()
        } catch (e: java.io.IOException) {
            // 发出请求时出错: 域名解析不了、连不上、8 秒内没连上(connect timed out)、
            // 或者连上了但平台 15 秒内没有回应(timeout)
            throw NetworkException("请求平台没有成功（${describe(e)}，用时 ${elapsedSec(t0)} 秒）")
        }
        resp.use {
            val text = try {
                it.body?.string() ?: throw NetworkException("平台没有返回内容（HTTP ${it.code}）")
            } catch (e: java.io.IOException) {
                // 连上了但没把回应传完: 15 秒内没有新的数据(timeout)或连接中途断开
                throw NetworkException("平台的回应没有传完（${describe(e)}，用时 ${elapsedSec(t0)} 秒）")
            }
            val o = try {
                JSONObject(text)
            } catch (e: Exception) {
                // 平台返回的不是 JSON(例如网关的错误页面)。带上开头一段, 便于看出是什么
                throw IllegalStateException("平台返回的内容不是 JSON（HTTP ${it.code}）：${text.take(80)}")
            }
            when (o.optString("code")) {
                "00" -> return o
                "02" -> throw TokenExpiredException("令牌已过期")  // 平台明确判定，事实
                else -> throw IllegalStateException(o.optString("msg", "查询失败"))
            }
        }
    }

    /** 把令牌服务地址和接口名拼成完整URL。baseUrl 可带查询串，如 http://host:8734/?key=abc */
    private fun relayUrl(baseUrl: String, api: String): String {
        val base = baseUrl.trim()
        val qi = base.indexOf('?')
        val path = if (qi >= 0) base.substring(0, qi) else base
        val query = if (qi >= 0) base.substring(qi) else ""
        return path.trimEnd('/') + api + query
    }

    /** 从PC端中继服务获取最新令牌；成功返回null并更新Api字段，失败返回错误信息。
     *  baseUrl 可带查询串，如 http://host:8734/?key=abc */
    fun fetchFromRelay(baseUrl: String): String? {
        val req = Request.Builder()
            .url(relayUrl(baseUrl, "/token"))
            .get()
            .build()
        val t0 = System.nanoTime()
        return try {
            relayClient.newCall(req).execute().use { resp ->
                val text = resp.body?.string() ?: return "令牌服务没有返回内容（HTTP ${resp.code}）"
                val o = try {
                    JSONObject(text)
                } catch (e: Exception) {
                    return "令牌服务返回的内容不是 JSON（HTTP ${resp.code}）：${text.take(80)}"
                }
                if (o.optBoolean("ok")) {
                    openId = o.optString("openId")
                    authorization = o.optString("authorization")
                    null
                } else "令牌服务返回失败（HTTP ${resp.code}）：${o.optString("msg", "没有说明")}"
            }
        } catch (e: java.io.IOException) {
            "请求令牌服务没有成功（${describe(e)}，用时 ${elapsedSec(t0)} 秒）"
        }
    }

    /**
     * 从令牌服务取指定设备的位置(GCJ-02): GID -> 平台登记的位置。地址与令牌服务相同。
     * 平台自己的查询接口只能按中心点加半径查，而且很慢(返回上千条要近一分钟)，所以由服务器每 2 小时
     * 拉一次全表；App 只取自己列表里的那几台(请求带上编号，响应约 1KB；不带编号会返回整张表 388KB)。
     * gids 不能为空。必须放在 IO 线程调用。失败时抛 NetworkException，消息说明原因。
     */
    fun fetchDeviceLocations(baseUrl: String, gids: Collection<String>): Map<String, DeviceLocation> {
        val url = relayUrl(baseUrl, "/devices").toHttpUrl().newBuilder()
            .addQueryParameter("gids", gids.joinToString(","))
            .build()
        val req = Request.Builder().url(url).get().build()
        val t0 = System.nanoTime()
        val resp = try {
            relayClient.newCall(req).execute()
        } catch (e: java.io.IOException) {
            throw NetworkException("请求令牌服务没有成功（${describe(e)}，用时 ${elapsedSec(t0)} 秒）")
        }
        resp.use {
            val text = try {
                it.body?.string() ?: throw NetworkException("令牌服务没有返回内容（HTTP ${it.code}）")
            } catch (e: java.io.IOException) {
                android.util.Log.w("EvCharge", "fetchDeviceLocations: 读响应失败 http=${it.code} len=${it.body?.contentLength()}", e)
                throw NetworkException("令牌服务的回应没有传完（${describe(e)}，用时 ${elapsedSec(t0)} 秒）")
            }
            if (!it.isSuccessful) {
                val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
                throw NetworkException(msg.ifEmpty { "令牌服务返回 HTTP ${it.code}" })
            }
            val devices = try { JSONObject(text).optJSONObject("devices") } catch (e: Exception) { null }
                ?: throw IllegalStateException("位置表格式异常")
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
    }

    /** 向令牌服务发一次请求, 返回 (HTTP 状态码, 回应正文)。连不上、回应没传完时抛 NetworkException 并说明原因 */
    private fun relayCall(req: Request): Pair<Int, String> {
        val t0 = System.nanoTime()
        val resp = try {
            relayClient.newCall(req).execute()
        } catch (e: java.io.IOException) {
            throw NetworkException("请求令牌服务没有成功（${describe(e)}，用时 ${elapsedSec(t0)} 秒）")
        }
        resp.use {
            val text = try {
                it.body?.string() ?: throw NetworkException("令牌服务没有返回内容（HTTP ${it.code}）")
            } catch (e: java.io.IOException) {
                throw NetworkException("令牌服务的回应没有传完（${describe(e)}，用时 ${elapsedSec(t0)} 秒）")
            }
            return it.code to text
        }
    }

    /**
     * 从令牌服务取现场记录的桩位置(GCJ-02): 桩编号 -> 分组后的结果(每台桩记录最多的一组)。
     * 必须放在 IO 线程调用。失败时抛 NetworkException, 消息说明原因
     */
    fun fetchFixes(baseUrl: String): Map<String, PileFix> {
        val (code, text) = relayCall(Request.Builder().url(relayUrl(baseUrl, "/fixes")).get().build())
        if (code == 404) {
            throw NetworkException("令牌服务没有这个接口（HTTP 404）：服务器还没有更新到带现场记录的版本")
        }
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "令牌服务返回 HTTP $code" })
        }
        return try {
            parseFixes(text)
        } catch (e: IllegalStateException) {
            throw NetworkException(e.message ?: "位置记录格式异常")
        }
    }

    /**
     * 上传一条现场记录(桩编号、位置 GCJ-02、精度、名字), 返回服务器分组之后这台桩的结果。
     * 必须放在 IO 线程调用。服务器认为不合格(位置不在学校范围、精度超限、名字太长等)时,
     * 它给的原因原样放在消息里
     */
    fun uploadFix(baseUrl: String, gid: String, lat: Double, lng: Double, acc: Float, name: String): PileFix {
        val body = JSONObject().put("gid", gid)
            .put("lat", Math.round(lat * 1e6) / 1e6)
            .put("lng", Math.round(lng * 1e6) / 1e6)
            .put("acc", Math.round(acc * 10) / 10.0)
            .put("name", name)
        val req = Request.Builder()
            .url(relayUrl(baseUrl, "/fix"))
            .post(body.toString().toRequestBody("application/json; charset=utf-8".toMediaType()))
            .build()
        val (code, text) = relayCall(req)
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "令牌服务返回 HTTP $code" })
        }
        return try {
            parseUploadedFix(gid, text)
        } catch (e: IllegalStateException) {
            throw NetworkException(e.message ?: "位置记录格式异常")
        }
    }

    /** 问令牌服务最新发布的版本。还没有发布过时返回 null。必须放在 IO 线程调用。失败时抛 NetworkException, 消息说明原因 */
    fun fetchLatestRelease(baseUrl: String): AppRelease? {
        val (code, text) = relayCall(Request.Builder().url(relayUrl(baseUrl, "/app/latest")).get().build())
        if (code == 404) {
            throw NetworkException("令牌服务没有这个接口（HTTP 404）：服务器还没有更新到带应用更新功能的版本")
        }
        if (code != 200) {
            val msg = try { JSONObject(text).optString("msg") } catch (e: Exception) { "" }
            throw NetworkException(msg.ifEmpty { "令牌服务返回 HTTP $code" })
        }
        return try {
            parseLatestRelease(text)
        } catch (e: IllegalStateException) {
            throw NetworkException(e.message ?: "版本信息格式异常")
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
