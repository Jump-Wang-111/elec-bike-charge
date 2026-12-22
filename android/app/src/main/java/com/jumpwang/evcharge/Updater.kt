package com.jumpwang.evcharge

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Call
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.security.MessageDigest

/** 令牌服务上发布的一个版本(/app/latest 给的): 版本号、版本名、安装包的大小和校验值、更新内容、发布时间 */
data class AppRelease(
    val versionCode: Long,
    val versionName: String,
    val size: Long,
    val sha256: String,
    val notes: String,
    val published: String,
)

/** 安装的这个 App 的版本号; 读不出来时返回 0 */
internal fun versionCode(context: Context): Long = try {
    val pi = context.packageManager.getPackageInfo(context.packageName, 0)
    if (Build.VERSION.SDK_INT >= 28) pi.longVersionCode else @Suppress("DEPRECATION") pi.versionCode.toLong()
} catch (e: Exception) {
    0L
}

/** 解析 /app/latest 的回应。还没有发布过时返回 null; 格式不对抛 IllegalStateException */
internal fun parseLatestRelease(text: String): AppRelease? {
    val o = JSONObject(text)
    if (!o.optBoolean("ok")) throw IllegalStateException(o.optString("msg").ifEmpty { "服务器没有说明原因" })
    if (o.isNull("release")) return null
    val r = o.getJSONObject("release")
    val rel = try {
        AppRelease(
            versionCode = r.getLong("versionCode"),
            versionName = r.getString("versionName"),
            size = r.getLong("size"),
            sha256 = r.getString("sha256"),
            notes = r.getString("notes"),
            published = r.getString("published"),
        )
    } catch (e: org.json.JSONException) {
        throw IllegalStateException("版本信息格式不对（缺少内容或类型不对：${e.message}）")
    }
    if (rel.versionCode <= 0 || rel.size <= 0 || rel.sha256.length != 64) throw IllegalStateException("版本信息的内容不对")
    return rel
}

/** 最近一次"检查更新"的结果 */
sealed class CheckState {
    /** 还没有检查过 */
    object None : CheckState()
    /** 正在检查。[previous] 是检查之前的结果 */
    data class Running(val previous: CheckState?) : CheckState()
    /** 查过了: 没有比现在装的更新的版本 */
    data class UpToDate(val checkedAt: Long) : CheckState()
    /** 查到了新版本 */
    data class Found(val release: AppRelease, val checkedAt: Long) : CheckState()
    /** 没有查成。[message] 是原因; [manual] 表示这一次是用户在设置里点的 */
    data class Failed(val message: String, val checkedAt: Long, val manual: Boolean) : CheckState()
}

/** 新版本的下载、核对、安装进行到哪一步 */
sealed class JobState {
    /** 没有在下载, 手里也没有下好的安装包 */
    object None : JobState()
    /** 没有在下载。[received] 是以前下过的字节数(0 表示没有) */
    data class Available(val release: AppRelease, val received: Long) : JobState()
    /** 正在下载。[breaks] 是这一轮里断了几次, [lastError] 是最近一次的原因;
     *  [waitingSec] 不为 null 表示正等着这么多秒再重试 */
    data class Downloading(val release: AppRelease, val received: Long, val breaks: Int, val lastError: String?, val waitingSec: Int?) : JobState()
    /** 用户点了暂停, 已下载的部分留着 */
    data class Paused(val release: AppRelease, val received: Long) : JobState()
    /** 连续 Updater.MAX_TRIES 次没有下完, 停下来等人点"继续下载" */
    data class GaveUp(val release: AppRelease, val received: Long, val message: String) : JobState()
    /** 下载完了, 正在核对校验值和签名 */
    data class Verifying(val release: AppRelease) : JobState()
    /** 下完了, 但校验值不对: 文件已经删掉 */
    data class VerifyFailed(val release: AppRelease) : JobState()
    /** 出了不该重试的错(签名不对、服务器拒绝了、写不进手机存储): [message] 说明原因 */
    data class Failed(val release: AppRelease, val message: String) : JobState()
    /** 下载完并核对通过, 可以安装 */
    data class Ready(val release: AppRelease) : JobState()
    /** 已经交给系统的安装器 */
    data class Installing(val release: AppRelease) : JobState()
    /** 系统的安装器退回来了, 没有装成(安装包还在) */
    data class InstallCancelled(val release: AppRelease) : JobState()
}

/** 这一步对应的版本; 没有时为 null */
val JobState.release: AppRelease?
    get() = when (this) {
        JobState.None -> null
        is JobState.Available -> release
        is JobState.Downloading -> release
        is JobState.Paused -> release
        is JobState.GaveUp -> release
        is JobState.Verifying -> release
        is JobState.VerifyFailed -> release
        is JobState.Failed -> release
        is JobState.Ready -> release
        is JobState.Installing -> release
        is JobState.InstallCancelled -> release
    }

internal fun fmtMB(bytes: Long): String = String.format(java.util.Locale.ROOT, "%.1f MB", bytes / 1e6)

/**
 * App 更新: 向令牌服务查有没有新版本; 有的话下载安装包、核对、交给系统安装。
 *
 * 状态放在这个对象里(进程内常驻), 所以下载不随页面关闭而中断, 转屏也不丢; 进程被系统杀掉后再打开, 可以从已下载的部分接着下。
 *
 * 自动重试只用在"下载安装包"这一步, 别的请求(检查更新、刷新状态)照旧不重试:
 * 连不上、超时、回应没传完、服务器或网关回 502/503/504/429 时, 等几秒再从断点接着下(带着 Range);
 * 连续 MAX_TRIES 次没下完就停下, 把原因留在页面上, 由人决定要不要继续。
 * 密钥不对(403)、没有发布(404)、续传的起点不对(416)、校验值或签名不对、写不进手机存储: 不重试, 直接说明原因。
 */
object Updater {
    const val MAX_TRIES = 5                                 // 连续失败这么多次就停下
    private val RETRY_WAIT_SEC = intArrayOf(2, 4, 8, 16)    // 每次重试之前等几秒
    private const val AUTHORITY_SUFFIX = ".files"           // FileProvider 的名字, 见 AndroidManifest.xml

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val _check = MutableStateFlow<CheckState>(CheckState.None)
    private val _job = MutableStateFlow<JobState>(JobState.None)
    val check: StateFlow<CheckState> = _check
    val job: StateFlow<JobState> = _job
    private var download: Job? = null
    @Volatile private var currentCall: Call? = null         // 正在进行的那个下载请求(暂停、取消时要把它掐断)
    private var pauseRequested = false
    private var autoChecked = false                         // 这个进程里启动时自动检查过没有

    /** 每次冷启动时调用一次: 把已经装上的旧版本的安装包清掉 */
    fun init(context: Context) {
        val app = context.applicationContext
        scope.launch(Dispatchers.IO) { sweepInstalled(app) }
    }

    /** 冷启动时的自动检查: 每个进程只做一次, 没有配置令牌服务地址时不做 */
    fun autoCheck(context: Context, baseUrl: String) {
        if (autoChecked) return
        autoChecked = true
        check(context, baseUrl, manual = false)
    }

    /** 向服务器查一次有没有新版本。网络不好时 Api 按规则重试(最多 45 秒); 还不行时把原因记下来 */
    fun check(context: Context, baseUrl: String, manual: Boolean) {
        if (baseUrl.isEmpty()) return
        val prev = _check.value
        _check.value = CheckState.Running(if (prev is CheckState.Running) prev.previous else prev)
        val app = context.applicationContext
        scope.launch {
            try {
                val release = withContext(Dispatchers.IO) { Api.fetchLatestRelease(baseUrl) }
                val now = System.currentTimeMillis()
                if (release == null || release.versionCode <= versionCode(app)) {
                    _check.value = CheckState.UpToDate(now)
                    withContext(Dispatchers.IO) { sweepInstalled(app) }
                } else {
                    _check.value = CheckState.Found(release, now)
                    reconcile(app, release)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _check.value = CheckState.Failed(e.message ?: "检查更新失败", System.currentTimeMillis(), manual)
            }
        }
    }

    /** 开始(或接着)下载。下载完并核对通过后状态变成 Ready */
    fun startDownload(context: Context, baseUrl: String) {
        val rel = _job.value.release ?: (_check.value as? CheckState.Found)?.release ?: return
        val app = context.applicationContext
        val previous = download
        pauseRequested = false
        // 用户又开始下载了: 之前点过的"暂不更新"作废, 之后取消下载时首页会重新提示
        Store.get(context).updateSnoozed = 0
        download = scope.launch {
            previous?.join()            // 上一个下载完全停下(不再往文件里写)之后才开始
            downloadLoop(app, baseUrl, rel)
        }
    }

    /** 暂停下载: 已收到的部分留着 */
    fun pause() {
        if (_job.value !is JobState.Downloading) return
        pauseRequested = true
        currentCall?.cancel()
        download?.cancel()
    }

    /** 取消这次更新: 停下下载, 删掉已下载的部分 */
    fun cancel(context: Context) {
        val app = context.applicationContext
        pauseRequested = false
        currentCall?.cancel()
        val j = download
        download = null
        _job.value = JobState.None
        scope.launch {
            j?.join()
            withContext(Dispatchers.IO) { updatesDir(app).listFiles()?.forEach { it.delete() } }
        }
    }

    /** "暂不更新": 这个版本不在首页提示了(出了更新的版本会再提示) */
    fun snooze(context: Context, release: AppRelease) {
        Store.get(context).updateSnoozed = release.versionCode
    }

    fun canInstall(context: Context): Boolean = context.packageManager.canRequestPackageInstalls()

    /** 系统的"安装未知应用"设置页(只对本 App) */
    fun installPermissionIntent(context: Context): Intent =
        Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}"))

    /** 把下好的安装包交给系统安装器的那个 Intent。此时手里没有可安装的安装包时返回 null */
    fun installIntent(context: Context): Intent? {
        val j = _job.value
        val rel = j.release ?: return null
        val apk = File(updatesDir(context.applicationContext), rel.sha256 + ".apk")
        if (!apk.isFile) {
            _job.value = JobState.Available(rel, 0)
            return null
        }
        val uri = FileProvider.getUriForFile(context, context.packageName + AUTHORITY_SUFFIX, apk)
        return Intent(Intent.ACTION_INSTALL_PACKAGE)
            .setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    /** 已经交给系统安装器了 */
    fun markInstallLaunched() {
        _job.value.release?.let { _job.value = JobState.Installing(it) }
    }

    /** 系统安装器退回来了(没有装成: 装成的话这个进程已经被换掉了) */
    fun onInstallReturned() {
        val j = _job.value
        if (j is JobState.Installing) _job.value = JobState.InstallCancelled(j.release)
    }

    // ---------- 内部 ----------

    private fun updatesDir(context: Context): File = File(context.cacheDir, "updates")

    /** 删掉已经装上的版本(及更老的版本)的安装包: 装好之后它们没有用了 */
    private fun sweepInstalled(context: Context) {
        val installed = versionCode(context)
        if (installed <= 0) return
        val pm = context.packageManager
        updatesDir(context).listFiles()?.forEach { f ->
            if (!f.name.endsWith(".apk")) return@forEach
            val v = try {
                val pi = pm.getPackageArchiveInfo(f.path, 0) ?: return@forEach
                if (Build.VERSION.SDK_INT >= 28) pi.longVersionCode else @Suppress("DEPRECATION") pi.versionCode.toLong()
            } catch (e: Exception) {
                return@forEach
            }
            if (v <= installed) f.delete()
        }
    }

    /** 查到了新版本之后, 让手里的东西和它对上: 别的版本的文件删掉; 这个版本已经下好(或下过一部分)的话恢复出来 */
    private suspend fun reconcile(context: Context, release: AppRelease) {
        val current = _job.value
        if (current.release == release && (download?.isActive == true || current !is JobState.Available)) return
        val next = withContext(Dispatchers.IO) {
            val dir = updatesDir(context)
            dir.listFiles()?.forEach {
                if (it.name != release.sha256 + ".part" && it.name != release.sha256 + ".apk") it.delete()
            }
            val part = File(dir, release.sha256 + ".part")
            when {
                File(dir, release.sha256 + ".apk").isFile -> JobState.Ready(release)
                part.length() in 1 until release.size -> JobState.Available(release, part.length())
                else -> JobState.None.also { part.delete() }
            }
        }
        if (current.release != release) {
            // 换版本了: 正在进行的下载也停掉(它下的是另一个版本)
            currentCall?.cancel()
            download?.cancel()
            download = null
        }
        _job.value = next
    }

    private sealed class Fetch {
        object Done : Fetch()
        data class Retry(val message: String) : Fetch()
        data class Stop(val message: String) : Fetch()
    }

    private sealed class Verify {
        object Ok : Verify()
        /** 下完了, 但内容不对 */
        data class BadFile(val message: String) : Verify()
        data class Problem(val message: String) : Verify()
    }

    private suspend fun downloadLoop(context: Context, baseUrl: String, rel: AppRelease) {
        val part = File(updatesDir(context), rel.sha256 + ".part")
        var tries = 0          // 这一轮里已经试了几次
        var breaks = 0         // 这一轮里断了几次
        try {
            while (true) {
                tries++
                var from = withContext(Dispatchers.IO) { if (part.length() > rel.size) { part.delete(); 0L } else part.length() }
                if (from < rel.size) {
                    _job.value = JobState.Downloading(rel, from, breaks, null, null)
                    val outcome = withContext(Dispatchers.IO) { fetchInto(baseUrl, from, rel, part) { got -> progress(rel, got, breaks) } }
                    when (outcome) {
                        is Fetch.Done -> Unit
                        is Fetch.Retry -> {
                            breaks++
                            from = part.length()
                            if (tries >= MAX_TRIES) {
                                _job.value = JobState.GaveUp(rel, from, outcome.message)
                                return
                            }
                            val wait = RETRY_WAIT_SEC[minOf(tries - 1, RETRY_WAIT_SEC.lastIndex)]
                            _job.value = JobState.Downloading(rel, from, breaks, outcome.message, wait)
                            delay(wait * 1000L)
                            continue
                        }
                        is Fetch.Stop -> {
                            _job.value = JobState.Failed(rel, outcome.message)
                            return
                        }
                    }
                }
                _job.value = JobState.Verifying(rel)
                when (val v = withContext(Dispatchers.IO) { verify(context, rel, part) }) {
                    Verify.Ok -> {
                        _job.value = JobState.Ready(rel)
                        return
                    }
                    is Verify.BadFile -> {
                        _job.value = JobState.VerifyFailed(rel)
                        return
                    }
                    is Verify.Problem -> {
                        _job.value = JobState.Failed(rel, v.message)
                        return
                    }
                }
            }
        } catch (e: CancellationException) {
            if (pauseRequested && _job.value.release == rel) {
                pauseRequested = false
                val received = part.length()
                _job.value = if (received in 1 until rel.size) JobState.Paused(rel, received) else JobState.Available(rel, 0)
            }
            throw e
        }
    }

    /** 下载进行中更新"已收到多少" */
    private fun progress(rel: AppRelease, got: Long, breaks: Int) {
        val cur = _job.value
        if (cur is JobState.Downloading && cur.release == rel && cur.waitingSec == null) {
            _job.value = cur.copy(received = got, breaks = breaks)
        }
    }

    /**
     * 向令牌服务要安装包, 从第 from 个字节开始, 写进 part(接着写)。
     * 能重试的失败返回 Retry, 不该重试的返回 Stop。必须放在 IO 线程调用
     */
    private fun fetchInto(baseUrl: String, from: Long, rel: AppRelease, part: File, onProgress: (Long) -> Unit): Fetch {
        val t0 = System.nanoTime()
        val call = Api.apkDownloadCall(baseUrl, from)
        currentCall = call
        val resp = try {
            call.execute()
        } catch (e: IOException) {
            return Fetch.Retry("连接服务器失败（${describe(e)}，用时 ${elapsedSec(t0)} 秒）")
        }
        try {
            resp.use { r ->
                fun reason() = try { JSONObject(r.body?.string() ?: "").optString("msg") } catch (e: Exception) { "" }
                if (r.code == 403 || r.code == 404 || r.code == 416) {
                    return Fetch.Stop(reason().ifEmpty { "服务器返回错误（HTTP ${r.code}）" })
                }
                if (r.code != 200 && r.code != 206) {
                    return Fetch.Retry(reason().ifEmpty { "服务器返回错误（HTTP ${r.code}）" })
                }
                if (from > 0 && r.code != 206) {
                    return Fetch.Stop("试图从第 $from 个字节接着下载，但服务器返回错误（HTTP ${r.code}）")
                }
                if (from == 0L && r.code != 200) {
                    return Fetch.Stop("请求下载完整安装包，但服务器返回错误（HTTP ${r.code}）")
                }
                val body = r.body ?: return Fetch.Stop("服务器没有返回安装包内容（HTTP ${r.code}）")
                val total = if (r.code == 206) r.header("Content-Range")?.substringAfterLast('/')?.toLongOrNull() ?: -1L
                else body.contentLength()
                if (total != rel.size) {
                    return Fetch.Stop("安装包大小和版本信息对不上（服务器给的是 $total 字节，版本信息写的是 ${rel.size} 字节），没有下载")
                }
                var received = from
                // 建目录、打开文件出错是手机存储的问题, 不该重试; 读网络出错才是"连接断了"
                val out = try {
                    part.parentFile?.mkdirs()
                    FileOutputStream(part, from > 0)
                } catch (e: IOException) {
                    return Fetch.Stop("无法保存到手机（${describe(e)}）")
                }
                out.use { o ->
                    val input = body.byteStream()
                    val buf = ByteArray(65536)
                    while (true) {
                        val n = try {
                            input.read(buf)
                        } catch (e: IOException) {
                            return Fetch.Retry("服务器的数据没有传完（${describe(e)}）")
                        }
                        if (n < 0) break
                        try {
                            o.write(buf, 0, n)
                        } catch (e: IOException) {
                            return Fetch.Stop("无法保存到手机（${describe(e)}）")
                        }
                        received += n
                        if (received > rel.size) return Fetch.Stop("下载的文件比版本信息里写的还大，这个文件不能用")
                        onProgress(received)
                    }
                    try {
                        o.fd.sync()
                    } catch (e: IOException) {
                        return Fetch.Stop("无法保存到手机（${describe(e)}）")
                    }
                }
                if (received != rel.size) return Fetch.Retry("连接断了，只下载了 $received / ${rel.size} 字节")
                return Fetch.Done
            }
        } finally {
            currentCall = null
        }
    }

    /** 下完之后核对大小、校验值、签名和版本号。合格返回 Ok; 不合格时文件已经删掉 */
    private fun verify(context: Context, rel: AppRelease, part: File): Verify {
        if (part.length() != rel.size) {
            part.delete()
            return Verify.BadFile("下载的文件不完整（${part.length()} / ${rel.size} 字节），已经删掉。")
        }
        val md = MessageDigest.getInstance("SHA-256")
        part.inputStream().use { input ->
            val buf = ByteArray(1 shl 16)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        val sha = md.digest().joinToString("") { "%02x".format(it) }
        if (sha != rel.sha256) {
            part.delete()
            return Verify.BadFile("")
        }
        val problem = packageProblem(context, part.path, rel)
        if (problem != null) {
            part.delete()
            return Verify.Problem(problem)
        }
        val apk = File(part.parentFile, rel.sha256 + ".apk")
        if (apk.exists()) apk.delete()
        if (!part.renameTo(apk)) return Verify.Problem("安装包无法保存到手机（重命名失败：${part.name}）")
        return Verify.Ok
    }

    /** 读下载下来的安装包: 是不是有效的安装包、版本号和服务器说的一致、签名和现在装的是同一把。合格返回 null, 否则返回原因 */
    private fun packageProblem(context: Context, path: String, rel: AppRelease): String? {
        val pm = context.packageManager
        val flags = if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES
        else @Suppress("DEPRECATION") PackageManager.GET_SIGNATURES
        val info = pm.getPackageArchiveInfo(path, flags)
            ?: return "下载下来的文件不是有效的安装包，已经删掉。请告诉维护这个 App 的同学。"
        val version = if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else @Suppress("DEPRECATION") info.versionCode.toLong()
        if (version != rel.versionCode) {
            return "新版本安装包里的版本号是 $version，和服务器说的 ${rel.versionCode} 不一样，不能安装，已经删掉。"
        }
        val mine = pm.getPackageInfo(context.packageName, flags)
        val signers = if (Build.VERSION.SDK_INT >= 28) info.signingInfo?.apkContentsSigners
        else @Suppress("DEPRECATION") info.signatures
        val mineSigners = if (Build.VERSION.SDK_INT >= 28) mine.signingInfo?.apkContentsSigners
        else @Suppress("DEPRECATION") mine.signatures
        if (signers.isNullOrEmpty() || mineSigners.isNullOrEmpty() ||
            !signers[0].toByteArray().contentEquals(mineSigners[0].toByteArray())
        ) {
            return "新版本的签名和现在装的版本不一致，不能覆盖安装。请告诉维护这个 App 的同学。"
        }
        return null
    }
}

/** 首页顶部那条提示的文字。不该提示时返回 null。[snoozedVersion] 是用户点过"暂不更新"的那个版本号。
 *  还在下载、已经下好、下了一半停着的, 总是提示; 只是"有新版本"、或者失败之后没有东西留着的, 点过"暂不更新"就不再提示 */
internal fun updateBannerText(check: CheckState, job: JobState, snoozedVersion: Long): String? {
    val c = (check as? CheckState.Running)?.previous ?: check
    val rel = job.release ?: (c as? CheckState.Found)?.release ?: return null
    val snoozed = rel.versionCode == snoozedVersion
    fun offer() = if (snoozed) null else "有新版本 ${rel.versionName} · 点这里更新"
    fun failed(text: String) = if (snoozed) null else text
    return when (job) {
        JobState.None -> offer()
        is JobState.Available -> if (job.received > 0) "新版本 ${rel.versionName} 还没有下完 · 点这里继续" else offer()
        is JobState.Downloading -> "正在下载更新 ${rel.versionName}：${(job.received * 100 / rel.size).toInt()}%"
        is JobState.Paused, is JobState.GaveUp -> "新版本 ${rel.versionName} 还没有下完 · 点这里继续"
        is JobState.Verifying -> "正在核对新版本 ${rel.versionName}…"
        is JobState.VerifyFailed -> failed("新版本 ${rel.versionName} 没有下好 · 点这里重试")
        is JobState.Failed -> failed("新版本 ${rel.versionName} 没有装上 · 点这里查看原因")
        is JobState.Ready, is JobState.InstallCancelled -> "新版本 ${rel.versionName} 已下载 · 点这里安装"
        is JobState.Installing -> "正在安装新版本 ${rel.versionName}…"
    }
}

/** 设置页"更新"下面那一行状态 */
internal fun updateStatusText(check: CheckState, job: JobState, hasServer: Boolean): String {
    if (!hasServer) return "还没有填服务器地址，不能检查更新"
    val c = (check as? CheckState.Running)?.previous ?: check
    return when (c) {
        CheckState.None -> if (check is CheckState.Running) "正在检查…" else "还没有检查过"
        is CheckState.Running -> "正在检查…"
        is CheckState.UpToDate -> "已是最新版本"
        is CheckState.Found -> when (job) {
            is JobState.Ready, is JobState.InstallCancelled, is JobState.Installing -> "新版本 ${c.release.versionName} 已下载"
            else -> "有新版本 ${c.release.versionName}（${fmtMB(c.release.size)}）"
        }
        is CheckState.Failed -> (if (c.manual) "检查更新失败：" else "上次自动检查没有成功：") + c.message
    }
}
