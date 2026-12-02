package com.jumpwang.evcharge

/** 一个充电桩（用户添加的监控对象） */
data class Station(
    val id: Long,
    var name: String,          // 显示名（自动取平台场地名，用户可改名）
    val qrDevice: String,      // 二维码里的那串数字：设备码或插口号（见 qrType）
    val qrType: String = QrCode.TYPE_DEVICE,   // 二维码是设备码(device, 链接里 q=)还是插口码(channel, 链接里 c=); 从全校名单加的桩没有码, 用默认值
    var gid: String? = null,   // 平台GID (FFFF开头)
    var operatorId: String? = null,
    var deviceName: String? = null,
    var autoNamed: Boolean = true,  // 名字是否为自动命名（用户改过名则不再自动覆盖）
    var lat: Double? = null,        // 平台登记的位置(GCJ-02)，第一次查看位置时取回并保存
    var lng: Double? = null,
    var address: String? = null,    // 平台登记的地址
)

/** 平台登记的一台设备的位置 */
data class DeviceLocation(
    val lat: Double,
    val lng: Double,
    val address: String,
    val name: String?,
)

/** 平台"附近设备"接口给出的一台设备的概况 */
data class NearbyStatus(
    val free: Int?,        // 空闲插口数
    val total: Int?,       // 插口总数
    val online: Boolean,   // 离线的设备没有上面两个数
)

/** 单个插口的实时状态 */
data class Channel(
    val no: Int,
    val status: String,        // I空闲 C充电中 O已完成 D未启用 E启动 P启动中
    val startChargeTime: Long?,   // ms时间戳
    val chargedQuantity: Double,  // 已充电量
    val userId: Long?,
) {
    val statusCn: String
        get() = when (status) {
            "I" -> "空闲"
            "C" -> "充电中"
            "O" -> "已完成"
            "D" -> "未启用"
            "E", "P" -> "启动中"
            else -> "未知"
        }
}

/** 桩的完整实时快照 */
data class StationSnapshot(
    val channels: List<Channel>,
    val deviceName: String?,
)

/** UI层的桩状态（桩 + 实时数据 + 加载态） */
data class StationUiState(
    val station: Station,
    val snapshot: StationSnapshot? = null,
    val loading: Boolean = false,
    val error: String? = null,
    val updatedAt: Long? = null,
    val retrying: String? = null,      // 刷新过程中正在按规则重试: 写明第几次、原因; 不在重试时是 null
) {
    val freeCount: Int
        get() = snapshot?.channels?.count { it.status == "I" } ?: 0
    val totalCount: Int
        get() = snapshot?.channels?.size ?: 0
}
