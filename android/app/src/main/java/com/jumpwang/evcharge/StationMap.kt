package com.jumpwang.evcharge

import android.app.Activity
import android.content.Context
import android.view.ViewGroup
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import org.osmdroid.config.Configuration
import org.osmdroid.tileprovider.modules.OfflineTileProvider
import org.osmdroid.tileprovider.util.SimpleRegisterReceiver
import org.osmdroid.util.BoundingBox
import org.osmdroid.util.GeoPoint
import org.osmdroid.views.CustomZoomButtonsController
import org.osmdroid.views.MapView
import org.osmdroid.views.overlay.Marker
import java.io.File

// App 内嵌的离线地图。底图是打包在 assets 里的高德瓦片包(由 research/maptiles/build_campus_tiles.py 生成),
// 坐标是 GCJ-02, 与平台登记的桩坐标是同一套, 所以桩坐标可以直接当地图坐标用。不联网。

private const val TILES_ASSET = "campus_v2.mbtiles"
private val TILES_PATTERN = Regex("campus_v\\d+\\.mbtiles")
private const val ZOOM_MIN = 15.0    // 瓦片包覆盖的缩放级别; 最小一级时地图区域约 1.5km x 2.7km
private const val ZOOM_MAX = 18.0
// 可拖动范围 = 离线包最外一档(15-16 级)的范围, 与 build_campus_tiles.py 里的 AREA_WIDE 一致。
// 不限制的话, 缩小后一屏或拖动会超出数据范围, 露出"没有地图数据"的空白(2026-11-23 模拟器实测)。
// 17/18 级自己的瓦片只覆盖更小的范围; 超出部分库会自动用低级别的瓦片放大来近似,
// 画面偏模糊但不会空白(同日实测), 所以四个级别共用这一个范围。
// 2026-11-23 模拟器实测: 四个方向都精确停在下面设定的边界上(慢拖和快速甩动都测过)。
private const val LIMIT_WEST = 116.294
private const val LIMIT_EAST = 116.332
private const val LIMIT_SOUTH = 39.935
private const val LIMIT_NORTH = 39.978

// 全校视图(不指定某一台桩时): 居中学校中心, 用最小缩放级别。15 级时地图区域约 1.5km 宽 x 2.7km 高,
// 整个校园(约 1.4km x 1.5km)都在画面里; 再放大一级东西方向就放不下了
private const val SCHOOL_LAT = 39.960
private const val SCHOOL_LNG = 116.316
private const val SCHOOL_ZOOM = ZOOM_MIN

/** 把 assets 里的瓦片包复制到 App 私有目录(地图控件从文件读取), 顺带清掉旧版本的包 */
private fun installOfflineTiles(context: Context): File {
    val out = File(context.filesDir, TILES_ASSET)
    if (out.length() == 0L) {
        context.filesDir.listFiles()?.forEach {
            if (it.name.matches(TILES_PATTERN) && it.name != out.name) it.delete()
        }
        val tmp = File(context.filesDir, "$TILES_ASSET.tmp")
        context.assets.open(TILES_ASSET).use { input -> tmp.outputStream().use { input.copyTo(it) } }
        check(tmp.renameTo(out)) { "无法写入离线地图" }
    }
    return out
}

private fun buildMap(context: Context, stations: List<Station>, target: Station?): MapView {
    Configuration.getInstance().apply {
        userAgentValue = context.packageName
        // 完全离线使用。把控件的工作目录指到 App 自己的缓存里, 它不会去写外部存储
        osmdroidBasePath = File(context.cacheDir, "osmdroid")
        osmdroidTileCache = File(context.cacheDir, "osmdroid/tiles")
    }
    val map = MapView(context)
    // 明确要求填满父容器。不设的话, 父容器给不出确定高度时控件会按屏幕高度自己定一个尺寸
    map.layoutParams = ViewGroup.LayoutParams(
        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
    map.setTileProvider(OfflineTileProvider(SimpleRegisterReceiver(context), arrayOf(installOfflineTiles(context))))
    map.setUseDataConnection(false)
    map.setTilesScaledToDpi(true)     // 高分屏上按屏幕密度放大瓦片, 否则字太小
    map.minZoomLevel = ZOOM_MIN
    map.maxZoomLevel = ZOOM_MAX
    map.setScrollableAreaLimitDouble(BoundingBox(LIMIT_NORTH, LIMIT_EAST, LIMIT_SOUTH, LIMIT_WEST))
    // 没有瓦片的地方(以及瓦片加载的一瞬间)默认画深灰网格, 看上去像地图坏了; 改成与地图底色一致的浅色
    val blank = 0xFFFAF8F4.toInt()
    map.overlayManager.tilesOverlay.setLoadingBackgroundColor(blank)
    map.overlayManager.tilesOverlay.setLoadingLineColor(blank)
    map.setMultiTouchControls(true)
    // 已知的库行为(osmdroid 6.1.20, 读源码并在模拟器上实测): 单指拖动的位移被它按整数截断,
    // 每个触摸事件最多丢掉不到 1 像素的零头, 所以拖得越慢占比越大(实测慢拖地图比手指少走 17%~27%;
    // 快速拖动没有单独量过, 按这个规则占比会更小)。边界位置不受影响, 这里没有做补偿。
    // 缩放按钮, 默认位置在地图底部中间(左 - 右 +)。不要调用 setShowFadeOutDelays:
    // 2026-11-23 实测传 (0, 2500) 之后按钮就不再显示了, 保持库的默认延时
    map.setBuiltInZoomControls(true)
    map.zoomController.setVisibility(CustomZoomButtonsController.Visibility.SHOW_AND_FADEOUT)

    var targetMarker: Marker? = null
    stations.forEach { s ->
        val lat = s.lat ?: return@forEach
        val lng = s.lng ?: return@forEach
        Marker(map).apply {
            position = GeoPoint(lat, lng)
            setAnchor(Marker.ANCHOR_CENTER, Marker.ANCHOR_BOTTOM)   // 针尖对准坐标
            title = s.name
            snippet = s.address ?: ""
            map.overlays.add(this)
            if (target != null && s.id == target.id) targetMarker = this
        }
    }
    map.controller.setZoom(if (target == null) SCHOOL_ZOOM else 17.5)
    val tm = targetMarker
    if (tm != null) {
        map.controller.setCenter(tm.position)
        // 等地图完成第一次布局再弹出信息窗: 过早弹出会在布局时被收起
        map.addOnFirstLayoutListener { _, _, _, _, _ -> tm.showInfoWindow() }
    } else if (target == null) {
        map.controller.setCenter(GeoPoint(SCHOOL_LAT, SCHOOL_LNG))
    }
    // 让缩放按钮在刚打开时显示一次(否则要等手指碰到地图才出现)。
    // 画不画 + / - 由"允许放大/允许缩小"两个开关决定, 控件平时在缩放变化时才更新它们,
    // 所以先按当前缩放级别手动设一次, 再触发显示。
    map.post {
        map.zoomController.setZoomInEnabled(map.canZoomIn())
        map.zoomController.setZoomOutEnabled(map.canZoomOut())
        map.zoomController.activate()
    }
    return map
}

/**
 * 全屏离线地图, 作为一层盖在主界面上。有两种用法:
 *  - 指定目标桩(targetId): 以它为中心, 弹出它的名称和地址, 可以改用手机上的地图 App 打开
 *  - 不指定(targetId 为 null): 全校视图, 居中学校中心, 只用来总览所有桩的位置
 * 两种用法都会标出所有已知位置的桩, 点标记可看名称和地址。
 * 不用弹窗(Dialog)承载: 实测在弹窗里, 嵌入的地图控件拿不到确定的高度(2026-11-23 模拟器)。
 */
@Composable
fun StationMapScreen(
    stations: List<Station>,
    targetId: Long?,
    onOpenInApp: (Station) -> Unit,   // 改用手机上的地图 App 打开
    onDismiss: () -> Unit,
) {
    val target = targetId?.let { id -> stations.firstOrNull { it.id == id } }
    if (targetId != null && target == null) return
    val view = LocalView.current
    var map by remember { mutableStateOf<MapView?>(null) }
    DisposableEffect(Unit) {
        // 这一层是白底。主界面是绿底配白色状态栏图标, 换到白底上图标就看不见了, 所以显示期间切成深色图标
        val bars = (view.context as? Activity)?.window?.let { WindowCompat.getInsetsController(it, view) }
        val wasDarkIcons = bars?.isAppearanceLightStatusBars
        bars?.isAppearanceLightStatusBars = true
        onDispose {
            map?.onDetach(); map = null   // 释放地图控件持有的线程和文件句柄
            if (bars != null && wasDarkIcons != null) bars.isAppearanceLightStatusBars = wasDarkIcons
        }
    }
    BackHandler(onBack = onDismiss)

    Surface(Modifier.fillMaxSize(), color = Color.White) {
        Column(Modifier.fillMaxSize().statusBarsPadding()) {
            Row(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    target?.name ?: "全校充电桩",
                    Modifier.weight(1f),
                    fontSize = 17.sp, fontWeight = FontWeight.Bold,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
                if (target != null) {
                    TextButton(onClick = { onOpenInApp(target) }) { Text("用地图App打开") }
                }
                IconButton(onClick = onDismiss) { Icon(Icons.Filled.Close, contentDescription = "关闭") }
            }
            Box(Modifier.fillMaxWidth().weight(1f)) {
                AndroidView(
                    factory = { ctx -> buildMap(ctx, stations, target).also { map = it } },
                    // 这个控件会把内容画到自身边界之外(实测向上溢出约 28 像素, 盖住标题), 必须裁剪
                    modifier = Modifier.fillMaxSize().clipToBounds(),
                )
                Text(
                    "© 高德地图",     // 放左下角, 右下角留给缩放按钮
                    Modifier.align(Alignment.BottomStart).padding(start = 8.dp, bottom = 4.dp),
                    fontSize = 10.sp, color = Color(0xFF8A919F),
                )
            }
            target?.address?.let {
                Text(
                    it,
                    Modifier.fillMaxWidth().navigationBarsPadding()
                        .padding(horizontal = 16.dp, vertical = 8.dp),
                    fontSize = 13.sp, color = Color.Gray,
                )
            }
        }
    }
}
