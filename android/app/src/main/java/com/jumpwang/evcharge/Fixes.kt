package com.jumpwang.evcharge

import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** 名字最多几个字(与服务器上的检查一致) */
const val FIX_NAME_MAX = 12

/** 精度超过这么多米的定位不能用来记录桩的位置(与服务器上的检查一致) */
const val FIX_MAX_ACC_M = 50.0

/**
 * 一台桩的现场记录经服务器分组后的结果: 记录最多的一组的位置。坐标是 GCJ-02。
 * 服务器每收到一条上传, 就对这台桩的全部记录重新分组, 所以结果只和记录本身有关, 与上传先后无关
 */
data class PileFix(
    val n: Int,                // 采用的这一组有几条
    val names: List<String>,   // 这一组里的名字, 按第一次记录的先后, 重名只列一次(没填名字的不列)
    val second: Int,           // 第二多的一组有几条(没有第二组是 0)
    val others: Int,           // 其余各组一共几条, 不采用
    val farM: Double,          // 其余各组里离采用位置最远的一条有多远(米)
    val lat: Double,
    val lng: Double,
    val updated: Long,         // 这台桩最近一条记录的时间(服务器的时间)
) {
    /** 最多和第二多的两组一样多: 两组意见相持, 位置不确定 */
    val tied: Boolean get() = second > 0 && second >= n

    /** "张三、李四"; 一个都没有署名时是 null */
    val namesText: String? get() = names.joinToString("、").ifEmpty { null }

    /** "由 张三、李四 提供"; 都没署名时写明是几条未署名的记录 */
    val byText: String get() = namesText?.let { "由 $it 提供" } ?: "由 $n 条未署名的记录提供"

    /** "最多的一组 3 条（张三、李四）": 都没署名时括号里写几条未署名 */
    val topText: String
        get() = "最多的一组 $n 条" + (namesText?.let { "（$it）" } ?: "（都未署名）")

    /** 其余没有采用的记录, 没有时是 null */
    val restText: String? get() = if (others == 0) null else "另有 $others 条在约 ${Geo.formatDistance(farM)}外，没有采用"

    fun toJson(): JSONObject = JSONObject()
        .put("n", n).put("names", JSONArray(names)).put("second", second).put("others", others)
        .put("farM", farM).put("lat", lat).put("lng", lng).put("updated", updated)

    companion object {
        /** 从服务器给的或本机存的一个 JSON 对象里读。缺字段或类型不对时抛异常 */
        fun fromJson(gid: String, o: JSONObject?): PileFix {
            if (o == null) throw IllegalStateException("位置记录格式异常（$gid）")
            try {
                val arr = o.getJSONArray("names")
                return PileFix(
                    n = o.getInt("n"),
                    names = (0 until arr.length()).map { arr.getString(it) },
                    second = o.getInt("second"),
                    others = o.getInt("others"),
                    farM = o.getDouble("farM"),
                    lat = o.getDouble("lat"),
                    lng = o.getDouble("lng"),
                    updated = o.getLong("updated"),
                )
            } catch (e: Exception) {
                throw IllegalStateException("位置记录格式异常（$gid）")
            }
        }
    }
}

/** 有现场记录就用记录的位置, 没有就原样返回 */
internal fun Station.withFix(f: PileFix?): Station = if (f == null) this else copy(lat = f.lat, lng = f.lng)

internal fun SchoolPile.withFix(f: PileFix?): SchoolPile = if (f == null) this else copy(lat = f.lat, lng = f.lng)

/** 把令牌服务对 GET /fixes 的回应读成一张表(桩编号 -> 结果)。任何一处格式不对都抛异常, 不悄悄跳过 */
internal fun parseFixes(text: String): Map<String, PileFix> {
    val o = try { JSONObject(text) } catch (e: Exception) { null }
        ?: throw IllegalStateException("位置记录格式异常")
    if (!o.optBoolean("ok")) throw IllegalStateException(o.optString("msg").ifEmpty { "令牌服务没有说明原因" })
    val all = o.optJSONObject("fixes") ?: throw IllegalStateException("位置记录格式异常")
    val out = HashMap<String, PileFix>()
    for (gid in all.keys()) out[gid] = PileFix.fromJson(gid, all.optJSONObject(gid))
    return out
}

/** 把上传一条记录之后服务器的回应(这一台桩的结果)读出来 */
internal fun parseUploadedFix(gid: String, text: String): PileFix {
    val o = try { JSONObject(text) } catch (e: Exception) { null }
        ?: throw IllegalStateException("位置记录格式异常")
    if (!o.optBoolean("ok") || o.optString("gid") != gid) throw IllegalStateException("位置记录格式异常")
    return PileFix.fromJson(gid, o)
}

/** 存在本机的一份: {"fetchedAt": 时间, "fixes": {桩编号: {...}}} */
internal fun encodeStoredFixes(fixes: Map<String, PileFix>, fetchedAt: Long): String = JSONObject()
    .put("fetchedAt", fetchedAt)
    .put("fixes", JSONObject().also { all -> fixes.forEach { (gid, f) -> all.put(gid, f.toJson()) } })
    .toString()

/** 读本机存的那一份。返回 (表, 取到的时间) */
internal fun parseStoredFixes(text: String): Pair<Map<String, PileFix>, Long> {
    val o = JSONObject(text)
    val at = o.getLong("fetchedAt")
    val all = o.getJSONObject("fixes")
    val out = HashMap<String, PileFix>()
    for (gid in all.keys()) out[gid] = PileFix.fromJson(gid, all.optJSONObject(gid))
    return out to at
}

/** "MM-dd HH:mm" */
internal fun fmtMinute(ms: Long): String = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(Date(ms))
