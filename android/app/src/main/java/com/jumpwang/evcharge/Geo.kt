package com.jumpwang.evcharge

import kotlin.math.PI
import kotlin.math.asin
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/** 一个位置: 纬度、经度。App 里的位置一律是 GCJ-02(见 Geo 的说明) */
data class LatLon(val lat: Double, val lng: Double)

/**
 * 坐标换算和距离。
 * 平台登记的桩坐标是 GCJ-02(国内地图用的坐标系); 安卓系统给出的是 WGS-84(GPS 用的坐标系)。
 * 两套坐标在北京相差约 140 米(南北)和 520 米(东西), 所以算距离之前要先把手机的位置换算成 GCJ-02。
 */
object Geo {
    // 换算公式里用到的两个常数(克拉索夫斯基椭球的长半轴和第一偏心率的平方)
    private const val A = 6378245.0
    private const val EE = 0.00669342162296594323
    // 地球平均半径(米), 算球面距离用
    private const val EARTH_R = 6371008.8

    /** WGS-84 换算成 GCJ-02。输入 (纬度, 经度) */
    fun wgs84ToGcj02(lat: Double, lng: Double): LatLon {
        // 这个公式只适用于中国境内。境外的 GCJ-02 与 WGS-84 相同, 不用换算
        if (lng < 72.004 || lng > 137.8347 || lat < 0.8293 || lat > 55.8271) return LatLon(lat, lng)
        val x = lng - 105.0
        val y = lat - 35.0
        var dLat = transformLat(x, y)
        var dLng = transformLng(x, y)
        val radLat = lat / 180.0 * PI
        val magic = 1 - EE * sin(radLat) * sin(radLat)
        val sqrtMagic = sqrt(magic)
        dLat = (dLat * 180.0) / ((A * (1 - EE)) / (magic * sqrtMagic) * PI)
        dLng = (dLng * 180.0) / (A / sqrtMagic * cos(radLat) * PI)
        return LatLon(lat + dLat, lng + dLng)
    }

    private fun transformLat(x: Double, y: Double): Double {
        var ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * sqrt(kotlin.math.abs(x))
        ret += (20.0 * sin(6.0 * x * PI) + 20.0 * sin(2.0 * x * PI)) * 2.0 / 3.0
        ret += (20.0 * sin(y * PI) + 40.0 * sin(y / 3.0 * PI)) * 2.0 / 3.0
        ret += (160.0 * sin(y / 12.0 * PI) + 320.0 * sin(y * PI / 30.0)) * 2.0 / 3.0
        return ret
    }

    private fun transformLng(x: Double, y: Double): Double {
        var ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * sqrt(kotlin.math.abs(x))
        ret += (20.0 * sin(6.0 * x * PI) + 20.0 * sin(2.0 * x * PI)) * 2.0 / 3.0
        ret += (20.0 * sin(x * PI) + 40.0 * sin(x / 3.0 * PI)) * 2.0 / 3.0
        ret += (150.0 * sin(x / 12.0 * PI) + 300.0 * sin(x / 30.0 * PI)) * 2.0 / 3.0
        return ret
    }

    /**
     * 两个位置(都是 GCJ-02)之间的直线距离, 单位米。是球面上的最短距离, 不是走路或骑车的路线长度。
     * 学校范围(3 公里内)与椭球面上的精确值相比, 最大相差约 6 米。
     */
    fun distanceMeters(a: LatLon, b: LatLon): Double {
        val lat1 = a.lat / 180.0 * PI
        val lat2 = b.lat / 180.0 * PI
        val dLat = lat2 - lat1
        val dLng = (b.lng - a.lng) / 180.0 * PI
        val h = sin(dLat / 2) * sin(dLat / 2) + cos(lat1) * cos(lat2) * sin(dLng / 2) * sin(dLng / 2)
        return 2 * EARTH_R * asin(sqrt(h.coerceIn(0.0, 1.0)))
    }

    /** 距离写成给人看的文字: 1 公里以内是"320 米", 以上是"1.2 公里" */
    fun formatDistance(meters: Double): String =
        if (meters < 1000) "${Math.round(meters)} 米"
        else String.format(java.util.Locale.getDefault(), "%.1f 公里", meters / 1000)
}
