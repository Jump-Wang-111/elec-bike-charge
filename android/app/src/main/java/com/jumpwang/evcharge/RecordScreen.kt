package com.jumpwang.evcharge

import android.app.Activity
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/** 要现场记录位置的桩: 编号、名称, 以及它现在显示的位置(有现场记录就是记录的位置, 否则是平台登记的) */
data class RecTarget(val gid: String, val name: String, val lat: Double?, val lng: Double?)

/** 记录位置时, 取到第一个卫星定位之后再等多久(这段时间里继续收结果, 精度更高的替换掉之前的) */
const val REC_SETTLE_MS = 6000L

private val RecRed = Color(0xFFCC3322)
private val RecGray = Color(0xFF5B6B7F)
private val RecPanel = Color(0xFFF7F8FA)

/** 记录页面的状态。每一步只做一件事; 失败时把原因留在页面上, 由用户决定下一步 */
private sealed class RecState {
    object Idle : RecState()                                      // 还没有开始定位
    data class Locating(val best: Fix?) : RecState()              // 正在定位(可能已经取到一个, 还在等更准的)
    data class Rejected(val failure: LocateFailure) : RecState()  // 取不到位置
    data class Located(val fix: Fix) : RecState()                 // 定位完成, 还没有上传
    object Uploading : RecState()                                 // 正在上传
    data class Done(val result: PileFix) : RecState()             // 上传成功
    data class UploadFailed(val message: String, val fix: Fix) : RecState()
}

/** 这次定位能不能用来上传; 不能时返回原因 */
private fun uploadBlocker(fix: Fix, hasServer: Boolean): String? = when {
    !hasServer -> "还没有填服务器地址，不能上传。请回到首页，点右上角的“设置”填上地址"
    fix.accuracyM == Float.POSITIVE_INFINITY -> "这次定位没有精度信息，不能上传。请到露天处再试一次"
    fix.accuracyM > FIX_MAX_ACC_M -> "精度约 ${fix.accuracyM.toInt()} 米，超过 ${FIX_MAX_ACC_M.toInt()} 米，不能上传。请到露天处、离开车棚顶再试一次"
    else -> null
}

/**
 * 现场记录位置: 作为一层盖在主界面上(做法与内嵌地图、全校页相同)。
 * 用户站在这台桩旁边, 点"开始定位"取一次位置, 再点"上传"才发送。说明常驻在按钮上方, 另有说明页 [FixHelpScreen]。
 *
 * @param current 这台桩现在的现场记录(还没有就是 null)
 * @param locate 取一次位置; 每取到一个更准的就调用一次它的参数, 返回 null 表示取到过, 否则是取不到的原因
 * @param upload 上传一条记录, 返回服务器分组之后这台桩的结果; 失败时抛异常, message 是原因
 * @param onUploaded 上传成功之后调用一次, 参数是服务器给的这台桩现在的结果
 */
@Composable
fun RecordScreen(
    target: RecTarget,
    current: PileFix?,
    hasServer: Boolean,
    initialName: String,
    locate: suspend (onFix: (Fix) -> Unit) -> LocateFailure?,
    upload: suspend (lat: Double, lng: Double, acc: Float, name: String) -> PileFix,
    onUploaded: (PileFix) -> Unit,
    onNameSaved: (String) -> Unit,
    onOpenHelp: () -> Unit,
    onOpenSettings: (LocateAction) -> Unit,
    onDismiss: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var state by remember { mutableStateOf<RecState>(RecState.Idle) }
    var name by remember { mutableStateOf(initialName) }
    val view = LocalView.current
    DisposableEffect(Unit) {
        // 这一层是浅色底。主界面是绿底配白色状态栏图标, 换到浅色底上图标就看不见了, 所以显示期间切成深色图标
        val bars = (view.context as? Activity)?.window?.let { WindowCompat.getInsetsController(it, view) }
        val wasDarkIcons = bars?.isAppearanceLightStatusBars
        bars?.isAppearanceLightStatusBars = true
        onDispose {
            if (bars != null && wasDarkIcons != null) bars.isAppearanceLightStatusBars = wasDarkIcons
        }
    }
    BackHandler(onBack = onDismiss)

    fun startLocate() {
        state = RecState.Locating(null)
        scope.launch {
            var got: Fix? = null
            val failure = locate { f -> got = f; state = RecState.Locating(f) }
            val best = got
            state = when {
                failure != null -> RecState.Rejected(failure)
                best != null -> RecState.Located(best)
                else -> RecState.Rejected(LocateFailure("没有取到位置"))
            }
        }
    }

    fun doUpload(fix: Fix) {
        if (uploadBlocker(fix, hasServer) != null) return       // 按钮这时本来就不可点
        state = RecState.Uploading
        scope.launch {
            try {
                val result = upload(fix.pos.lat, fix.pos.lng, fix.accuracyM, name.trim())
                onNameSaved(name.trim())
                onUploaded(result)
                state = RecState.Done(result)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                state = RecState.UploadFailed(e.message ?: "没有说明原因", fix)
            }
        }
    }

    val accent = ButtonDefaults.buttonColors(containerColor = FreeFg, contentColor = Color.White)
    val currentDistance = target.lat?.let { tLat ->
        target.lng?.let { tLng ->
            (state as? RecState.Located)?.fix?.pos?.let { Geo.distanceMeters(it, LatLon(tLat, tLng)) }
        }
    }

    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxSize().statusBarsPadding().imePadding()) {
            Row(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("现场记录", Modifier.weight(1f), fontSize = 17.sp, fontWeight = FontWeight.Bold)
                IconButton(onClick = onDismiss) { Icon(Icons.Filled.Close, contentDescription = "关闭") }
            }
            Column(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState())
                    .padding(horizontal = 16.dp).navigationBarsPadding(),
            ) {
                Text(target.name, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.height(10.dp))
                // 说明: 常驻, 就在按钮上方
                Surface(color = RecPanel, shape = RoundedCornerShape(12.dp)) {
                    Column(Modifier.fillMaxWidth().padding(12.dp)) {
                        Text("请先走到这台桩旁边，最好在露天处（楼房和车棚顶会挡住卫星信号）。", fontSize = 13.sp)
                        Spacer(Modifier.height(6.dp))
                        Text("点“开始定位”：手机会先记下你现在的位置作为这台桩的位置，这一步不会上传任何数据。", fontSize = 13.sp)
                        Spacer(Modifier.height(6.dp))
                        Text(
                            "点“上传”：才会把这个位置发到服务器。之后大家的 App 里这台桩都会显示在这个位置，并显示你填的名字（选填）。",
                            fontSize = 13.sp)
                        Spacer(Modifier.height(6.dp))
                        Text(
                            "上传的只有四项：桩的编号、位置坐标、定位精度、你填的名字。没有手机号、微信，也没有充电平台的账号。",
                            fontSize = 13.sp)
                    }
                }
                Spacer(Modifier.height(12.dp))
                Text(
                    if (current != null) "这台桩现在的位置来自现场记录：${current.topText}"
                    else "这台桩现在的位置是平台登记的，可能不准",
                    fontSize = 12.sp, color = RecGray)
                if (!hasServer) {
                    Spacer(Modifier.height(6.dp))
                    Text("还没有填服务器地址：现在可以先定位，但不能上传。请回到首页，点右上角的“设置”填上地址",
                        fontSize = 13.sp, color = RecRed)
                }
                OutlinedTextField(
                    value = name,
                    onValueChange = { if (it.codePointCount(0, it.length) <= FIX_NAME_MAX) name = it },
                    modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
                    label = { Text("名字（选填）") },
                    supportingText = { Text("会显示给所有用这个 App 的人") },
                    singleLine = true,
                )
                Spacer(Modifier.height(16.dp))
                when (val s = state) {
                    RecState.Idle -> Button(onClick = ::startLocate, colors = accent) { Text("开始定位") }

                    is RecState.Locating -> Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(10.dp))
                        Text(
                            "正在定位，最多等 ${(Locator.WAIT_MS + REC_SETTLE_MS) / 1000} 秒…" +
                                (s.best?.let { " 已取到，精度约 ${it.accuracyM.toInt()} 米，继续等更准的" } ?: ""),
                            fontSize = 13.sp, color = RecGray)
                    }

                    is RecState.Rejected -> {
                        Text(s.failure.reason, fontSize = 13.sp, color = RecRed)
                        Row {
                            if (s.failure.action != LocateAction.NONE) {
                                TextButton(onClick = {
                                    if (s.failure.action == LocateAction.ASK_PERMISSION) startLocate() else onOpenSettings(s.failure.action)
                                }) { Text(s.failure.actionLabel) }
                            }
                            if (s.failure.moreAction != LocateAction.NONE) {
                                TextButton(onClick = {
                                    if (s.failure.moreAction == LocateAction.ASK_PERMISSION) startLocate() else onOpenSettings(s.failure.moreAction)
                                }) { Text(s.failure.moreActionLabel) }
                            }
                        }
                        Button(onClick = ::startLocate, colors = accent) { Text("重新定位") }
                    }

                    is RecState.Located -> {
                        val f = s.fix
                        val accText = if (f.accuracyM == Float.POSITIVE_INFINITY) "系统没有给出精度"
                        else "精度约 ${f.accuracyM.toInt()} 米（${Locator.label(f.provider)}）"
                        Text("这次的位置：$accText" + (currentDistance?.let { "，离这台桩目前显示的位置 ${Geo.formatDistance(it)}" } ?: ""),
                            fontSize = 14.sp, fontWeight = FontWeight.Bold)
                        uploadBlocker(f, hasServer)?.let {
                            Spacer(Modifier.height(6.dp))
                            Text(it, fontSize = 13.sp, color = RecRed)
                        }
                        Spacer(Modifier.height(8.dp))
                        Button(onClick = { doUpload(f) }, enabled = uploadBlocker(f, hasServer) == null, colors = accent) {
                            Text("上传：把这里记为这台桩的位置")
                        }
                        TextButton(onClick = ::startLocate) { Text("重新定位") }
                    }

                    RecState.Uploading -> Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(10.dp))
                        Text("正在上传…", fontSize = 13.sp, color = RecGray)
                    }

                    is RecState.Done -> {
                        val r = s.result
                        Text("✓ 已上传。目前最多的一组有 ${r.n} 条（含这条），取这组的平均位置，${r.byText}。",
                            fontSize = 14.sp, color = FreeFg, fontWeight = FontWeight.Bold)
                        r.restText?.let {
                            Spacer(Modifier.height(4.dp))
                            Text(it, fontSize = 13.sp, color = RecGray)
                        }
                        if (r.tied) {
                            Spacer(Modifier.height(4.dp))
                            Text("记录不一致：前两组记录数一样多，目前采用先记的那一组，需要更多人记录。",
                                fontSize = 13.sp, color = RecRed)
                        }
                        Spacer(Modifier.height(10.dp))
                        Button(onClick = onDismiss, colors = accent) { Text("完成") }
                    }

                    is RecState.UploadFailed -> {
                        Text("上传没有成功：${s.message}。这次的位置还留着，可以再点一次上传。", fontSize = 13.sp, color = RecRed)
                        Spacer(Modifier.height(8.dp))
                        Button(onClick = { doUpload(s.fix) }, colors = accent) { Text("重新上传") }
                        TextButton(onClick = ::startLocate) { Text("重新定位") }
                    }
                }
                TextButton(onClick = onOpenHelp) { Text("上传的内容和规则 ›", fontSize = 13.sp) }
            }
        }
    }
}

/** 说明页: "关于现场记录的位置"。作为一层盖在当前页面上 */
@Composable
fun FixHelpScreen(onDismiss: () -> Unit) {
    val view = LocalView.current
    DisposableEffect(Unit) {
        val bars = (view.context as? Activity)?.window?.let { WindowCompat.getInsetsController(it, view) }
        val wasDarkIcons = bars?.isAppearanceLightStatusBars
        bars?.isAppearanceLightStatusBars = true
        onDispose {
            if (bars != null && wasDarkIcons != null) bars.isAppearanceLightStatusBars = wasDarkIcons
        }
    }
    BackHandler(onBack = onDismiss)
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxSize().statusBarsPadding().imePadding()) {
            Row(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("关于现场记录的位置", Modifier.weight(1f), fontSize = 17.sp, fontWeight = FontWeight.Bold)
                IconButton(onClick = onDismiss) { Icon(Icons.Filled.Close, contentDescription = "关闭") }
            }
            Column(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState())
                    .padding(horizontal = 16.dp).navigationBarsPadding(),
            ) {
                FIX_HELP_SECTIONS.forEach { (title, lines) ->
                    Text(title, fontSize = 15.sp, fontWeight = FontWeight.Bold,
                        modifier = Modifier.padding(top = 14.dp, bottom = 4.dp))
                    lines.forEach {
                        Text(it, fontSize = 13.sp, modifier = Modifier.padding(bottom = 4.dp))
                    }
                }
                Spacer(Modifier.height(12.dp))
            }
        }
    }
}

/** 说明页的文字(标题, 段落)。改这里的文字时, 上面记录页面按钮旁边的说明也要对应 */
private val FIX_HELP_SECTIONS = listOf(
    "为什么要有这个功能" to listOf(
        "充电平台登记的桩位置很多不准。2026-11-25 核对时，全校 52 台里有 23 台登记在学校外面，其余的也常常差几十米。",
        "“现场记录”让你站在桩旁边，用手机的定位把这台桩的真实位置记下来。",
    ),
    "怎么记" to listOf(
        "1. 走到桩旁边，最好在露天处。",
        "2. 在这台桩的页面点“记录这台桩的位置”，再点“开始定位”。最多等 14 秒。",
        "3. 精度不超过 50 米时“上传”才可以点，页面上会显示这次的精度。",
        "4. 想留名就填上名字（选填），再点“上传”。每个人记的都保留。",
    ),
    "上传了什么" to listOf(
        "只有四项：桩的编号、你当时的位置坐标、定位精度、你填的名字（选填）。服务器另外记下收到的时间。",
        "不上传：手机号、微信、手机型号、充电平台的账号。",
        "名字会显示给所有使用这个 App 的人。名字是自己填的，不验证身份。不想留名就留空，这条记录显示为“没留名”。",
        "名字记在这台手机上，下次上传时自动填上，可以随时改。",
        "服务器能看到你的网络地址和请求时间，任何服务器都能看到这两样。传输不加密（HTTP）。",
        "平时“按距离排序”只在你的手机上算距离，不会把位置发出去；只有你在“现场记录”页面点了“上传”才会发送位置。",
    ),
    "多条记录怎么定位置" to listOf(
        "每台桩的记录按位置分组：相距不超过 30 米的记录算一组。记录最多的一组就是这台桩的位置，取这一组的平均位置；其他组里的记录不采用，名字也不列出。",
        "界面上写明最多的一组有几条、谁提供的，另外还有几条没有采用、离得有多远。",
        "两组一样多时取先记录的那一组，并标出“记录不一致”，需要更多人再记。",
    ),
    "记错了怎么办" to listOf(
        "记录不会自动删除。如果记错了、名字填错了，或者桩挪走了，请告诉维护这个 App 的同学，让他在服务器上删掉那一条。",
    ),
    "服务器是谁的" to listOf(
        "由维护这个 App 的同学自己搭建，不是充电平台或学校的官方服务器。",
    ),
    "地图" to listOf(
        "地图底图来自高德地图，打包在 App 里，仅供个人使用。",
    ),
)
