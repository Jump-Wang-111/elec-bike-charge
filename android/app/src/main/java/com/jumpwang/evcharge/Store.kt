package com.jumpwang.evcharge

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** 本地持久化：桩列表 + 访问令牌 + 上一次取到的现场记录的桩位置 */
class Store(context: Context) {
    private val sp = context.getSharedPreferences("evcharge", Context.MODE_PRIVATE)

    // ------- 令牌凭据（由令牌服务自动获取更新，无需手动填写） -------
    var openId: String
        get() = sp.getString("openId", "") ?: ""
        set(v) = sp.edit().putString("openId", v).apply()

    var authorization: String
        get() = sp.getString("authorization", "") ?: ""
        set(v) = sp.edit().putString("authorization", v).apply()

    /** 上次成功获取凭据的时间(ms)，用于设置页显示状态 */
    var credUpdatedAt: Long
        get() = sp.getLong("credUpdatedAt", 0L)
        set(v) = sp.edit().putLong("credUpdatedAt", v).apply()

    /** PC端令牌中继服务地址（如 http://192.168.x.x:8734），留空禁用 */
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
            android.util.Log.w("EvCharge", "本机存的现场记录读不出来, 当作还没有记录", e)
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
