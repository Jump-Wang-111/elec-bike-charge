package com.jumpwang.evcharge

import android.app.Activity
import android.content.ActivityNotFoundException
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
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
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat

private val UpdRed = Color(0xFFCC3322)
private val UpdGray = Color(0xFF5B6B7F)
private val UpdPanel = Color(0xFFF7F8FA)

private const val UPDATE_NOTE =
    "安装包来自你配置的令牌服务，传输不加密。下载完成后 App 会先核对文件的校验值和签名，再交给 Android 系统安装。"
private const val INSTALL_PERMISSION_NOTE =
    "安装新版本需要你允许“充电桩速查”安装应用。这是 Android 系统的权限，只对这一个 App 生效。\n" +
        "点“去允许”会打开系统的设置页，打开“允许来自此来源的应用”后再回到这里。"

/**
 * 更新页面: 作为一层盖在主界面上(做法与全校页、记录页相同), 从首页顶部的提示或设置页进来。
 * 下载、核对在 [Updater] 里进行, 这个页面只显示它的状态、转达用户的操作; 状态和规则见 Updater。
 * 关掉这个页面不会中断下载。
 *
 * @param baseUrl 令牌服务地址(带密钥), 下载安装包用
 */
@Composable
fun UpdateScreen(store: Store, baseUrl: String, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val check by Updater.check.collectAsState()
    val job by Updater.job.collectAsState()
    val rel = job.release ?: (check as? CheckState.Found)?.release
    if (rel == null) {
        // 没有可更新的版本了(比如换了令牌服务地址): 这个页面没有内容, 关掉
        LaunchedEffect(Unit) { onDismiss() }
        return
    }
    // 这次的下载是在这个页面上点的: 下完并核对通过之后直接进入安装
    var justDownloaded by remember { mutableStateOf(false) }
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

    val installer = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        // 装成了的话这个进程已经被换掉, 走不到这里; 走到这里说明没有装成
        if (result.resultCode != Activity.RESULT_OK) Updater.onInstallReturned()
    }
    fun launchInstall() {
        val intent = Updater.installIntent(context) ?: return
        try {
            installer.launch(intent)
            Updater.markInstallLaunched()
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, "这台手机打不开系统的安装界面", Toast.LENGTH_SHORT).show()
        }
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        // 从系统的设置页回来了: 已经允许的话直接进入安装, 没有允许的话说明还留在页面上
        if (Updater.canInstall(context)) launchInstall()
    }
    fun startInstall() {
        if (Updater.canInstall(context)) launchInstall()
        else try {
            permission.launch(Updater.installPermissionIntent(context))
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, "这台手机打不开系统设置里的“安装未知应用”页面", Toast.LENGTH_SHORT).show()
        }
    }
    fun startDownload() {
        justDownloaded = true
        Updater.startDownload(context, baseUrl)
    }
    fun cancelUpdate() {
        Updater.cancel(context)
        onDismiss()
    }
    // 在这个页面上点的下载: 下完并核对通过之后, 已经有安装权限时直接进入安装;
    // 没有权限时不自动跳去设置, 把说明留在页面上, 等用户点"去允许"
    LaunchedEffect(job) {
        if (justDownloaded && job is JobState.Ready) {
            justDownloaded = false
            if (Updater.canInstall(context)) launchInstall()
        }
    }

    val accent = ButtonDefaults.buttonColors(containerColor = FreeFg, contentColor = Color.White)
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxSize().statusBarsPadding().imePadding()) {
            Row(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("更新", Modifier.weight(1f), fontSize = 17.sp, fontWeight = FontWeight.Bold)
                IconButton(onClick = onDismiss) { Icon(Icons.Filled.Close, contentDescription = "关闭") }
            }
            Column(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState())
                    .padding(horizontal = 16.dp).navigationBarsPadding(),
            ) {
                Text("当前版本 ${versionNameText(context)} → 新版本 ${rel.versionName}", fontSize = 16.sp, fontWeight = FontWeight.Bold)
                Text("大小 ${fmtMB(rel.size)}", fontSize = 13.sp, color = UpdGray)
                if (rel.notes.isNotBlank()) {
                    Spacer(Modifier.height(8.dp))
                    Text("更新内容：", fontSize = 14.sp, fontWeight = FontWeight.Bold)
                    Text(rel.notes.trim(), fontSize = 14.sp)
                }
                Spacer(Modifier.height(12.dp))
                // 说明: 常驻, 就在按钮上方
                Surface(color = UpdPanel, shape = RoundedCornerShape(12.dp)) {
                    Text(UPDATE_NOTE, Modifier.padding(12.dp), fontSize = 13.sp)
                }
                Spacer(Modifier.height(14.dp))
                when (val j = job) {
                    JobState.None, is JobState.Available -> {
                        if (j is JobState.Available && j.received > 0) {
                            Text("上次下到 ${fmtMB(j.received)}，点“继续下载”从断点接着下。", fontSize = 13.sp, color = UpdGray)
                            Spacer(Modifier.height(8.dp))
                            Button(onClick = ::startDownload, colors = accent) { Text("继续下载") }
                            TextButton(onClick = ::cancelUpdate) { Text("取消这次更新") }
                        } else {
                            Button(onClick = ::startDownload, colors = accent) { Text("下载并安装") }
                            TextButton(onClick = { Updater.snooze(context, rel); onDismiss() }) { Text("暂不更新") }
                        }
                    }

                    is JobState.Downloading -> {
                        Text("正在下载", fontSize = 15.sp, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.height(8.dp))
                        LinearProgressIndicator(
                            progress = { (j.received.toFloat() / rel.size).coerceIn(0f, 1f) },
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Spacer(Modifier.height(8.dp))
                        Text(
                            "${fmtMB(j.received)} / ${fmtMB(rel.size)}（${(j.received * 100 / rel.size).toInt()}%）",
                            fontSize = 14.sp, fontWeight = FontWeight.Bold,
                        )
                        j.lastError?.let { err ->
                            Spacer(Modifier.height(6.dp))
                            Text(
                                if (j.waitingSec != null)
                                    "中途断开 ${j.breaks} 次，${j.waitingSec} 秒后再接着下。最近一次的原因：$err"
                                else "中途断开 ${j.breaks} 次，正在从已收到的部分接着下。最近一次的原因：$err",
                                fontSize = 13.sp, color = UpdRed,
                            )
                        }
                        Spacer(Modifier.height(10.dp))
                        Button(onClick = { Updater.pause() }) { Text("暂停") }
                    }

                    is JobState.Paused -> {
                        Text("已暂停，收到 ${fmtMB(j.received)} / ${fmtMB(rel.size)}", fontSize = 14.sp, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.height(10.dp))
                        Button(onClick = ::startDownload, colors = accent) { Text("继续下载") }
                        TextButton(onClick = ::cancelUpdate) { Text("取消这次更新") }
                    }

                    is JobState.GaveUp -> {
                        Text("连续 ${Updater.MAX_TRIES} 次没有下完，先停下了。最后一次的原因：${j.message}", fontSize = 13.sp, color = UpdRed)
                        Spacer(Modifier.height(4.dp))
                        Text("已收到 ${fmtMB(j.received)} / ${fmtMB(rel.size)}，点“继续下载”从断点接着下。", fontSize = 13.sp)
                        Spacer(Modifier.height(10.dp))
                        Button(onClick = ::startDownload, colors = accent) { Text("继续下载") }
                        TextButton(onClick = ::cancelUpdate) { Text("取消这次更新") }
                    }

                    is JobState.Verifying -> Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(10.dp))
                        Text("正在核对安装包…", fontSize = 13.sp, color = UpdGray)
                    }

                    is JobState.VerifyFailed -> {
                        Text("下载的文件和服务器说的对不上（校验值不同），这个文件不能用，已经删掉。", fontSize = 13.sp, color = UpdRed)
                        Spacer(Modifier.height(10.dp))
                        Button(onClick = ::startDownload, colors = accent) { Text("重新下载") }
                        // 这一轮失败了, 手里没有留着的东西: 让用户可以选"暂不更新", 否则首页的提示关不掉
                        TextButton(onClick = { Updater.snooze(context, rel); onDismiss() }) { Text("暂不更新") }
                    }

                    is JobState.Failed -> {
                        Text(j.message, fontSize = 13.sp, color = UpdRed)
                        Spacer(Modifier.height(6.dp))
                        TextButton(onClick = { Updater.snooze(context, rel); onDismiss() }) { Text("暂不更新") }
                    }

                    is JobState.Ready -> {
                        Text("安装包已下载并核对通过。", fontSize = 14.sp, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.height(6.dp))
                        if (Updater.canInstall(context)) {
                            Text("接下来 Android 系统会问你是否安装，点“更新”。", fontSize = 14.sp, fontWeight = FontWeight.Bold)
                            Spacer(Modifier.height(10.dp))
                            Button(onClick = ::startInstall, colors = accent) { Text("安装") }
                        } else {
                            Text(INSTALL_PERMISSION_NOTE, fontSize = 13.sp)
                            Spacer(Modifier.height(10.dp))
                            Button(onClick = ::startInstall, colors = accent) { Text("去允许") }
                        }
                        TextButton(onClick = ::cancelUpdate) { Text("取消这次更新") }
                    }

                    is JobState.Installing -> Text(
                        "已经交给 Android 系统的安装器。请在那个窗口里点“更新”；点了取消会回到这里。",
                        fontSize = 13.sp, color = UpdGray,
                    )

                    is JobState.InstallCancelled -> {
                        Text("安装没有完成，安装包还在。", fontSize = 14.sp, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.height(10.dp))
                        Button(onClick = ::startInstall, colors = accent) { Text("再装一次") }
                        TextButton(onClick = ::cancelUpdate) { Text("取消这次更新") }
                    }
                }
            }
        }
    }
}

/** 安装的这个 App 的版本名; 读不出来时显示问号 */
private fun versionNameText(context: android.content.Context): String =
    try { context.packageManager.getPackageInfo(context.packageName, 0).versionName ?: "?" } catch (e: Exception) { "?" }
