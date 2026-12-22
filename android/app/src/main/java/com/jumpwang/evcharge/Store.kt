package com.jumpwang.evcharge

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** 本地持久化：桩列表 + 服务器地址 + 上一次取到的现场记录的桩位置 + 上一次取到的全校名单 */
class Store(context: Context) {
    private val sp = context.getSharedPreferences("evcharge", Context.MODE_PRIVATE)

    // ------- 令牌凭据 -------
    // 1.3.0 起平台令牌只在服务器上, 手机上不存(对平台的查询全部经由服务器)。
    // 1.2.x 及更早的版本在本机存过 openId、authorization、credUpdatedAt 三项, 升级后第一次启动时清掉

    /** 清掉旧版本存在本机的平台令牌。没有可清的时候什么都不写 */
    fun clearCredentials() {
        if (sp.contains("openId") || sp.contains("authorization") || sp.contains("credUpdatedAt")) {
            sp.edit().remove("openId").remove("authorization").remove("credUpdatedAt").apply()
        }
    }

    /** 服务器(令牌服务)的地址，形如 http://主机:端口/?key=密钥。留空表示还没有配置: 这时什么都查不了 */
    var relayUrl: String
        get() = sp.getString("relayUrl", "") ?: ""
        set(v) = sp.edit().putString("relayUrl", v).apply()

    // ------- 现场记录的桩位置(从令牌服务取回来的)。本机存一份上一次取到的, 取不到新的时用它 -------
    /** 本机存的那一份, 以及它是几点取到的。读不出来时返回空表和 0, 并在日志里记下原因(不让 App 起不来) */
    fun loadFixes(): Pair<Map<String, PileFix>, Long> {
        val text = sp.getString("fixes", null) ?: return emptyMap<String, PileFix>() to 0L
        return try {
            parseStoredFixes(text)
        } catch (e: Exception) {
            android.util.Log.w("EvCharge", "手机里存的现场记录读不出来，当作还没有记录", e)
            emptyMap<String, PileFix>() to 0L
        }
    }

    fun saveFixes(fixes: Map<String, PileFix>, fetchedAt: Long) {
        sp.edit().putString("fixes", encodeStoredFixes(fixes, fetchedAt)).apply()
    }

    /** 上次上传现场记录时填的名字, 下次自动填上 */
    var fixName: String
        get() = sp.getString("fixName", "") ?: ""
        set(v) = sp.edit().putString("fixName", v).apply()

    // ------- 全校充电桩的名单(1.3.1 起在服务器上维护)。本机存一份上一次取到的, 每次冷启动向服务器要一次 -------
    /** 本机存着的那一份: 版本和名单。还没有取到过时返回 null; 读不出来时也当作还没有取到过(日志里记下原因),
     *  下一次向服务器要完整的——版本和名单存在一起, 所以不会出现"名单坏了却还拿着旧版本去问、服务器回 304" */
    fun loadSchoolPiles(): Pair<String, List<SchoolPile>>? {
        val text = sp.getString("schoolPiles", null) ?: return null
        return try {
            val o = JSONObject(text)
            val version = o.getString("version")
            version to parseSchoolPileArray(o.getJSONArray("piles").toString())
        } catch (e: Exception) {
            android.util.Log.w("EvCharge", "手机里存的全校名单读不出来，当作还没有取到过", e)
            null
        }
    }

    fun saveSchoolPiles(version: String, piles: List<SchoolPile>) {
        val a = JSONArray()
        piles.forEach { p ->
            a.put(JSONObject().put("gid", p.gid).put("name", p.name).put("lat", p.lat).put("lng", p.lng).put("address", p.address))
        }
        sp.edit().putString("schoolPiles", JSONObject().put("version", version).put("piles", a).toString()).apply()
    }

    /** 本机那份名单是什么时候取到的(之后每次服务器确认没有变时也更新); 0 = 还没有取到过 */
    var schoolPilesAt: Long
        get() = sp.getLong("schoolPilesAt", 0L)
        set(v) = sp.edit().putLong("schoolPilesAt", v).apply()

    // ------- App 更新 -------
    /** 用户点过"暂不更新"的那个版本的版本号(0 = 没有)。这个版本不在首页提示; 出了更新的版本会再提示 */
    var updateSnoozed: Long
        get() = sp.getLong("updateSnoozed", 0L)
        set(v) = sp.edit().putLong("updateSnoozed", v).apply()

    // ------- 桩列表 -------
    fun loadStations(): MutableList<Station> {
        val arr = sp.getString("stations", null) ?: run {
            // 首次启动：预置已验证的4个桩
            val seeds = SEED_DEVICES.mapIndexed { i, q ->
                Station(id = i + 1L, name = "充电桩${q.takeLast(4)}号", qrDevice = q)
            }
            saveStations(seeds)
            return seeds.toMutableList()
        }
        val list = mutableListOf<Station>()
        val a = JSONArray(arr)
        for (i in 0 until a.length()) {
            val o = a.getJSONObject(i)
            list.add(
                Station(
                    id = o.getLong("id"),
                    name = o.getString("name"),
                    qrDevice = o.getString("qrDevice"),
                    qrType = o.optString("qrType").ifEmpty { QrCode.TYPE_DEVICE },   // 1.3.2 之前的记录没有这一项: 都是设备码
                    gid = o.optString("gid").ifEmpty { null },
                    operatorId = o.optString("operatorId").ifEmpty { null },
                    deviceName = o.optString("deviceName").ifEmpty { null },
                    autoNamed = o.optBoolean("autoNamed", true),
                    lat = o.optDouble("lat").takeUnless { it.isNaN() },
                    lng = o.optDouble("lng").takeUnless { it.isNaN() },
                    address = o.optString("address").ifEmpty { null },
                )
            )
        }
        return list
    }

    fun saveStations(list: List<Station>) {
        val a = JSONArray()
        list.forEach { s ->
            a.put(
                JSONObject().apply {
                    put("id", s.id)
                    put("name", s.name)
                    put("qrDevice", s.qrDevice)
                    put("qrType", s.qrType)
                    put("gid", s.gid ?: "")
                    put("operatorId", s.operatorId ?: "")
                    put("deviceName", s.deviceName ?: "")
                    put("autoNamed", s.autoNamed)
                    s.lat?.let { put("lat", it) }
                    s.lng?.let { put("lng", it) }
                    s.address?.let { put("address", it) }
                }
            )
        }
        sp.edit().putString("stations", a.toString()).apply()
    }

    companion object {
        /** 首次启动预置的桩（本校已验证的4个） */
        private val SEED_DEVICES = listOf(
            "0400000000011639", "0400000000013985",
            "0400000000013707", "0400000000013703",
        )

        @Volatile
        private var inst: Store? = null
        fun get(context: Context): Store =
            inst ?: synchronized(this) { inst ?: Store(context.applicationContext).also { inst = it } }
    }
}
