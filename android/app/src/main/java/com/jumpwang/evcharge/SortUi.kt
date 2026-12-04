package com.jumpwang.evcharge

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.provider.Settings
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** 列表的排序方式。默认顺序各页自己定(首页是保存时的顺序; 全校页是有空闲的在前) */
enum class SortMode { DEFAULT, BY_DISTANCE }

/**
 * "排序"按钮和它的菜单(图标库自带的图标里没有"排序", 用的是三条线带圆点的"列表"图标)。选"按距离排序"时取一次位置并排一次, 平时不取位置、不排序。
 * [running] 为 true(正在取位置)时按钮位置上显示转圈, 再点也不响应
 */
@Composable
fun SortMenuButton(mode: SortMode, running: Boolean, tint: Color, onPick: (SortMode) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }, enabled = !running) {
            if (running) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = tint)
            else Icon(Icons.AutoMirrored.Filled.List, contentDescription = "排序", tint = tint)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            SortMode.values().forEach { m ->
                DropdownMenuItem(
                    text = { Text(if (m == SortMode.DEFAULT) "默认顺序" else "按距离排序") },
                    trailingIcon = {
                        if (m == mode) Icon(Icons.Filled.Check, contentDescription = "当前排序方式", tint = FreeFg)
                    },
                    onClick = {
                        open = false
                        // 已经是按距离排序时再选一次, 是要用新的位置重新排(比如人换了地方)
                        if (m != mode || m == SortMode.BY_DISTANCE) onPick(m)
                    },
                )
            }
        }
    }
}

/**
 * "按距离排序 · 我的位置精度约 15 米（GPS）· 14:03:22"。精度差(300 米及以上, 或系统没给)时提醒排序可能不准。
 * [waiting] 为 true 表示还在等 GPS 的结果(现在的位置是网络定位给的), 后面会写明
 */
fun locationLine(fix: Fix, waiting: Boolean = false): String {
    val accuracy = if (fix.accuracyM == Float.POSITIVE_INFINITY) "精度未知"
                   else "精度约 ${Math.round(fix.accuracyM)} 米"
    val warn = if (fix.accuracyM >= 300) "，相距不远的桩先后可能不准" else ""
    val time = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(fix.atMs))
    val stillWaiting = if (waiting) " · 还在等 GPS 的结果" else ""
    return "按距离排序 · 我的位置$accuracy（${Locator.label(fix.provider)}）$warn · $time$stillWaiting"
}

/** 正在取位置时首页顶上的一行说明。还没取到时写最多等多久; 已经用网络定位排过一次时写还在等 GPS */
fun locatingLine(fix: Fix?): String =
    if (fix == null) "正在取位置（从点下去算最多等 ${Locator.WAIT_MS / 1000} 秒）…"
    else "已经按${Locator.label(fix.provider)}的位置排好，还在等 GPS 的结果"

/** 取不到位置时显示的一条: 原因, 可以做的事(一到两件, 没有就不显示按钮), 关闭。
 *  只有一件事时按钮和文字在同一行(原来的样子); 有两件事时按钮放在文字下面一行 */
@Composable
fun LocateErrorBar(failure: LocateFailure, onAction: (LocateAction) -> Unit, onDismiss: () -> Unit) {
    val close = @Composable {
        IconButton(onClick = onDismiss) {
            Icon(Icons.Filled.Close, contentDescription = "关闭这条提示", tint = Color.Gray,
                modifier = Modifier.size(18.dp))
        }
    }
    Surface(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
        shape = RoundedCornerShape(10.dp),
        color = Color(0xFFFFE9E9),
    ) {
        if (failure.moreAction == LocateAction.NONE) {
            Row(
                Modifier.padding(start = 12.dp, end = 2.dp, top = 2.dp, bottom = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(failure.reason, color = Color(0xFFCC3322), fontSize = 13.sp, modifier = Modifier.weight(1f))
                if (failure.action != LocateAction.NONE) {
                    TextButton(onClick = { onAction(failure.action) }) {
                        Text(failure.actionLabel, color = FreeFg, fontSize = 13.sp)
                    }
                }
                close()
            }
        } else {
            Column(Modifier.padding(start = 12.dp, end = 2.dp, top = 2.dp, bottom = 2.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(failure.reason, color = Color(0xFFCC3322), fontSize = 13.sp, modifier = Modifier.weight(1f))
                    close()
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = { onAction(failure.action) }) {
                        Text(failure.actionLabel, color = FreeFg, fontSize = 13.sp)
                    }
                    TextButton(onClick = { onAction(failure.moreAction) }) {
                        Text(failure.moreActionLabel, color = FreeFg, fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

/** 打开这个应用在系统设置里的页面(权限在那里开) */
fun openAppSettings(context: Context) {
    try {
        context.startActivity(
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.fromParts("package", context.packageName, null)))
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(context, "这台手机打不开系统设置里的应用页面", Toast.LENGTH_SHORT).show()
    }
}

/** 打开系统的位置设置页面(位置服务的开关在那里) */
fun openLocationSettings(context: Context) {
    try {
        context.startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(context, "这台手机打不开系统的位置设置", Toast.LENGTH_SHORT).show()
    }
}
