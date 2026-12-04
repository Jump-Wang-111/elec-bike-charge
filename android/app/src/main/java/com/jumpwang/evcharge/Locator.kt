package com.jumpwang.evcharge

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.Looper
import android.os.SystemClock
import androidx.core.content.ContextCompat
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.coroutines.resume

/** 取到的一次定位。pos 已经换算成 GCJ-02 */
data class Fix(
    val pos: LatLon,
    val accuracyM: Float,   // 系统给的精度(米): 真实位置有 68% 的可能在这个半径以内。无穷大表示系统没有给
    val provider: String,   // 来源: gps 或 network
    val atMs: Long,         // 这个定位结果的时间
)

/** 取不到位置时, 用户可以做的一件事 */
enum class LocateAction { NONE, ASK_PERMISSION, OPEN_APP_SETTINGS, OPEN_LOCATION_SETTINGS }

/** 取不到位置的原因, 以及用户可以做的一件事(没有就是 NONE)。个别情况下有两件事可做: moreAction(没有就是 NONE) */
class LocateFailure(
    val reason: String,
    val action: LocateAction = LocateAction.NONE,
    val actionLabel: String = "",
    val moreAction: LocateAction = LocateAction.NONE,
    val moreActionLabel: String = "",
)

/**
 * 取一次当前位置。"按距离排序"时位置只在这台手机上计算, 不发送到任何地方;
 * 只有用户在"记录位置"页面点了"上传", 当时的位置(连同填的名字)才会发给令牌服务
 */
object Locator {
    /** 最多等多久。过了这个时间还没取到就报告失败 */
    const val WAIT_MS = 8000L
    /** 只接受这么长时间以内的定位结果。更早的可能是别的应用之前取的, 手机也许已经移动了 */
    private const val MAX_AGE_MS = 60_000L

    val PERMISSIONS = arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
    private val CANDIDATES = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)

    fun label(provider: String): String = when (provider) {
        LocationManager.GPS_PROVIDER -> "GPS"
        LocationManager.NETWORK_PROVIDER -> "网络定位"
        else -> provider
    }

    /** 有没有定位权限。"大致位置"就够了: 那样系统给出的位置会被放宽到约 2 公里的格子 */
    fun hasPermission(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED

    /**
     * 取一次当前位置。同时向 GPS 和网络定位各登记一次:
     *  - 每收到一个结果, 如果它比之前收到的精度更高(accuracy 更小), 就调用一次 [onFix]。
     *    所以调用方先拿到的可能是网络定位, 几秒后又被 GPS 的结果替换
     *  - GPS 出了结果就结束(GPS 之后不会再有更准的); 否则等满 [WAIT_MS]
     *  - 记录桩的位置时传 [settleMs] 大于 0: 取到第一个卫星定位之后再等这么久, 这期间继续收卫星定位的结果,
     *    精度更高的替换掉之前的(最多一共等 [WAIT_MS] + [settleMs])。按距离排序不传, 行为不变
     * 返回 null 表示拿到过位置; 否则返回原因。调用前必须已有定位权限。
     * ([settleMs] 放在 [onFix] 前面: 这样调用方可以把 onFix 写在括号外面)
     */
    suspend fun locate(context: Context, settleMs: Long = 0L, onFix: (Fix) -> Unit): LocateFailure? {
        val lm = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val existing = CANDIDATES.filter { it in lm.allProviders }
        if (existing.isEmpty()) return LocateFailure("这台设备没有定位功能")
        if (!isLocationEnabled(lm)) {
            return LocateFailure("手机的位置服务没有开启，取不到位置",
                LocateAction.OPEN_LOCATION_SETTINGS, "打开位置设置")
        }
        val waiting = existing.filter { lm.isProviderEnabled(it) }
        if (waiting.isEmpty()) {
            val closed = existing.joinToString("、") { "${label(it)} 已关闭" }
            return LocateFailure("定位来源都被关闭了（$closed）", LocateAction.OPEN_LOCATION_SETTINGS, "打开位置设置")
        }
        return coroutineScope {
            val queue = Channel<Pair<String, Location?>>(Channel.UNLIMITED)
            val pending = waiting.toHashSet()          // 已登记、还没有结果的来源
            // 各来源的情况, 只在失败时用。一开始先记下哪些来源是关着的
            val notes = ArrayList<String>()
            existing.filter { !lm.isProviderEnabled(it) }.forEach { notes += "${label(it)} 已关闭" }
            val jobs = waiting.map { p -> launch { queue.send(p to firstFix(lm, p)) } }
            val deadline = SystemClock.elapsedRealtime() + WAIT_MS
            var best: Fix? = null
            while (pending.isNotEmpty()) {
                val left = deadline - SystemClock.elapsedRealtime()
                if (left <= 0) break
                val (p, loc) = withTimeoutOrNull(left) { queue.receive() } ?: break
                pending.remove(p)
                if (loc == null) {
                    notes += "${label(p)} 没有给出结果"
                    continue
                }
                // 这个结果有多旧, 两个时间都看, 取更旧的: elapsedRealtimeNanos 是单调时钟(系统建议用它算时间差),
                // time 是墙上时间。正常情况下两者一样长
                val ageMs = maxOf(
                    (SystemClock.elapsedRealtimeNanos() - loc.elapsedRealtimeNanos) / 1_000_000,
                    System.currentTimeMillis() - loc.time)
                if (ageMs > MAX_AGE_MS) {
                    notes += "${label(p)} 只给出了 ${ageMs / 1000} 秒前的旧结果"
                    continue
                }
                val fix = Fix(
                    pos = Geo.wgs84ToGcj02(loc.latitude, loc.longitude),
                    accuracyM = if (loc.hasAccuracy()) loc.accuracy else Float.POSITIVE_INFINITY,
                    provider = p, atMs = loc.time,
                )
                if (best == null || fix.accuracyM < best!!.accuracyM) {
                    best = fix
                    onFix(fix)
                }
                if (p == LocationManager.GPS_PROVIDER) break
            }
            jobs.forEach { it.cancel() }                // 没出结果的来源不再等: 取消登记
            // 记录桩的位置时(settleMs > 0): 取到第一个卫星定位之后再等 settleMs, 这期间继续收卫星定位的结果,
            // 精度更高的替换掉之前的。按距离排序不传这个参数, 行为不变
            if (settleMs > 0 && best?.provider == LocationManager.GPS_PROVIDER) {
                settleGps(lm, settleMs) { fix ->
                    if (fix.accuracyM < best!!.accuracyM) {
                        best = fix
                        onFix(fix)
                    }
                }
            }
            if (best != null) null
            else {
                val parts = notes + pending.map { "${label(it)} 没有结果" }
                LocateFailure("${WAIT_MS / 1000} 秒内没有取到位置（${parts.joinToString("；")}）")
            }
        }
    }

    private fun isLocationEnabled(lm: LocationManager): Boolean =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) lm.isLocationEnabled
        else CANDIDATES.any { it in lm.allProviders && lm.isProviderEnabled(it) }

    /** 在 [durationMs] 这么久里持续接收卫星定位, 每个结果(60 秒以内的)都调用一次 [onFix]。时间到了或者协程被取消时取消登记 */
    private suspend fun settleGps(lm: LocationManager, durationMs: Long, onFix: (Fix) -> Unit) =
        coroutineScope {
            val queue = Channel<Location>(Channel.CONFLATED)
            val listener = object : LocationListener {
                override fun onLocationChanged(location: Location) { queue.trySend(location) }
                override fun onProviderEnabled(provider: String) {}
                override fun onProviderDisabled(provider: String) {}
                @Deprecated("被 Android 废弃的回调, 接口里仍然有")
                override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}
            }
            try {
                lm.requestLocationUpdates(LocationManager.GPS_PROVIDER, 0L, 0f, listener, Looper.getMainLooper())
                val deadline = SystemClock.elapsedRealtime() + durationMs
                while (true) {
                    val left = deadline - SystemClock.elapsedRealtime()
                    if (left <= 0) break
                    val loc = withTimeoutOrNull(left) { queue.receive() } ?: break
                    val ageMs = maxOf(
                        (SystemClock.elapsedRealtimeNanos() - loc.elapsedRealtimeNanos) / 1_000_000,
                        System.currentTimeMillis() - loc.time)
                    if (ageMs > MAX_AGE_MS) continue
                    onFix(Fix(
                        pos = Geo.wgs84ToGcj02(loc.latitude, loc.longitude),
                        accuracyM = if (loc.hasAccuracy()) loc.accuracy else Float.POSITIVE_INFINITY,
                        provider = LocationManager.GPS_PROVIDER, atMs = loc.time,
                    ))
                }
            } finally {
                lm.removeUpdates(listener)
            }
        }

    /** 向一个定位来源登记一次, 把收到的第一个结果返回, 然后取消登记。协程被取消时会取消登记 */
    private suspend fun firstFix(lm: LocationManager, provider: String): Location? =
        suspendCancellableCoroutine { cont ->
            val listener = object : LocationListener {
                override fun onLocationChanged(location: Location) {
                    lm.removeUpdates(this)
                    if (cont.isActive) cont.resume(location)
                }
                override fun onProviderEnabled(provider: String) {}
                override fun onProviderDisabled(provider: String) {}
                @Deprecated("被 Android 废弃的回调, 接口里仍然有")
                override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}
            }
            lm.requestLocationUpdates(provider, 0L, 0f, listener, Looper.getMainLooper())
            cont.invokeOnCancellation { lm.removeUpdates(listener) }
        }
}
