package com.jumpwang.evcharge

import android.app.Activity
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Create
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** 预置名单里的一台学校充电桩(平台登记的设备)。平台接口不提供设备号, 所以只有 GID */
data class SchoolPile(
    val gid: String,
    val name: String,
    val lat: Double,
    val lng: Double,
    val address: String,
)

/** 服务器给的一份全校名单: 版本(名单文件内容的 SHA-256)和名单本身 */
data class SchoolPiles(val version: String, val piles: List<SchoolPile>)

private val GidRe = Regex("[0-9A-F]{16}")

/** 把一份名单(JSON 数组的文字, 每项 {gid, name, lat, lng, address})读成对象。任何一处格式不对都抛异常, 不悄悄跳过 */
internal fun parseSchoolPileArray(text: String): List<SchoolPile> {
    val a = try { JSONArray(text) } catch (e: Exception) { throw IllegalStateException("名单格式异常") }
    val seen = HashSet<String>()
    return List(a.length()) { i ->
        val o = a.optJSONObject(i) ?: throw IllegalStateException("名单格式异常")
        val gid = o.optString("gid")
        if (!GidRe.matches(gid) || !seen.add(gid)) throw IllegalStateException("名单格式异常")
        val lat = o.optDouble("lat")
        val lng = o.optDouble("lng")
        val name = o.optString("name")
        if (name.isEmpty() || !lat.isFinite() || !lng.isFinite()) throw IllegalStateException("名单格式异常")
        SchoolPile(gid = gid, name = name, lat = lat, lng = lng, address = o.optString("address"))
    }
}

/** 把 GET /piles 的回应读成一份名单。服务器说了原因时原样带出来 */
internal fun parseSchoolPiles(text: String): SchoolPiles {
    val o = try { JSONObject(text) } catch (e: Exception) { null } ?: throw IllegalStateException("名单格式异常")
    if (!o.optBoolean("ok")) throw IllegalStateException(o.optString("msg").ifEmpty { "服务器没有说明原因" })
    val version = o.optString("version")
    val arr = o.optJSONArray("piles") ?: throw IllegalStateException("名单格式异常")
    val piles = parseSchoolPileArray(arr.toString())
    if (version.isEmpty() || piles.isEmpty()) throw IllegalStateException("名单格式异常")
    return SchoolPiles(version, piles)
}

private val ErrRed = Color(0xFFCC3322)

/**
 * 全校充电桩页, 作为一层盖在主界面上(做法与内嵌地图相同)。
 * 名单[piles]在服务器上维护(1.3.1 起), App 每次冷启动向服务器要一次, 这里用的是本机存着的那一份; 取名单的状态通过
 * [pilesLoading]、[pilesRetrying]、[pilesError]、[pilesAt] 传进来, 写在标题下面, 取不到时可以点"重试"([onRetryPiles])。
 * 每一行的空闲数由 [loadOverview] 一次请求取得, 不逐台查; 点开一行才用 [loadDetail] 查这一台的插口明细。
 * 两个加载函数都返回 (结果, 失败原因), 两者必有一个为空。网络不好时 Api 按规则重试, 每次重试之前调用传给它的
 * [Api.RetryListener], 页面上写明"正在重试"。
 *
 * 排序: 默认是有空闲的在前。排序菜单里选"按距离排序"时, 用 [locate] 取一次位置、排一次;
 * 平时不取位置。位置、是否正在取、取不到的原因由 App 保存(与首页共用), 通过 [fix]、[locating]、
 * [locateFailure] 传进来。每次打开这一页都从默认顺序开始。
 */
@Composable
fun SchoolScreen(
    piles: List<SchoolPile>,
    pilesLoading: Boolean,                                 // 正在向服务器取名单
    pilesRetrying: String?,                                // 取名单正在重试时写明第几次、原因
    pilesError: String?,                                   // 最近一次取名单失败的原因
    pilesAt: Long,                                         // 手里这份名单是什么时候取到的(0 = 还没有取到过)
    onRetryPiles: () -> Unit,                              // 再取一次名单
    myGids: Set<String>,                                   // 已经在主列表里的桩
    loadOverview: suspend (onRetry: Api.RetryListener) -> Pair<Map<String, NearbyStatus>?, String?>,
    loadDetail: suspend (SchoolPile, onRetry: Api.RetryListener) -> Pair<StationSnapshot?, String?>,
    onAdd: (SchoolPile) -> Unit,
    fix: Fix?,                                             // 最近一次取到的位置
    locating: Boolean,                                     // 正在取位置
    locateFailure: LocateFailure?,                         // 最近一次取不到位置的原因
    locate: suspend (onFix: (Fix) -> Unit) -> Boolean,     // 取一次位置; 取到时先调用 onFix, 再返回 true
    onDismissLocateFailure: () -> Unit,
    onOpenSettings: (LocateAction) -> Unit,                // 提示条上的"打开设置"类按钮
    fixes: Map<String, PileFix>,                          // 现场记录的桩位置(桩编号 -> 结果)
    fixesError: String?,                                  // 最近一次取现场记录失败的原因
    fixesAt: Long,                                        // 这份现场记录是什么时候取到的(0 = 还没有取到过)
    hasServer: Boolean,                                   // 有没有配置令牌服务地址
    refreshFixes: suspend () -> Unit,                     // 向令牌服务取一次现场记录(结果和失败原因由 App 保存)
    onRecord: (RecTarget) -> Unit,                        // "我在桩旁，记录位置"
    onOpenHelp: () -> Unit,                               // 说明页
    onDismiss: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var overview by remember { mutableStateOf<Map<String, NearbyStatus>?>(null) }
    var sortMode by remember { mutableStateOf(SortMode.DEFAULT) }
    var sortedCount by remember { mutableStateOf(0) }           // 每完成一次"按距离排序"加 1
    var overviewError by remember { mutableStateOf<String?>(null) }
    var overviewAt by remember { mutableStateOf<Long?>(null) }
    var loadingOverview by remember { mutableStateOf(false) }
    var overviewRetrying by remember { mutableStateOf<String?>(null) }     // 正在重试时写明第几次、原因; 不在重试时是 null
    var query by remember { mutableStateOf("") }
    var expanded by remember { mutableStateOf<String?>(null) }          // 展开的那一台的 GID
    val details = remember { mutableStateMapOf<String, StationSnapshot>() }
    val detailErrors = remember { mutableStateMapOf<String, String>() }
    val detailRetrying = remember { mutableStateMapOf<String, String>() }
    var loadingDetail by remember { mutableStateOf<String?>(null) }
    var showMap by remember { mutableStateOf(false) }                   // 全校地图
    var mapTarget by remember { mutableStateOf<SchoolPile?>(null) }     // 在地图上定位某一台
    var openInApp by remember { mutableStateOf<Station?>(null) }        // 要改用手机地图 App 打开的桩
    val listState = rememberLazyListState()

    // 有现场记录的桩换成记录的位置。名单(piles)本身不改; 距离、排序、地图都用换过之后的这一份
    val pilesNow = remember(piles, fixes) { piles.map { it.withFix(fixes[it.gid]) } }
    // 地图和"用地图App打开"只认 Station。给名单里的每一台造一个对象, 第 i 台的 id 是 i+1
    val asStations = remember(pilesNow) {
        pilesNow.mapIndexed { i, p ->
            Station(id = i + 1L, name = p.name, qrDevice = "", gid = p.gid,
                    operatorId = SCHOOL_OPERATOR, deviceName = p.name,
                    lat = p.lat, lng = p.lng, address = p.address)
        }
    }

    fun refreshOverview() {
        if (loadingOverview || piles.isEmpty()) return     // 名单还没有: 没有编号可问, 名单到了再问
        loadingOverview = true
        overviewRetrying = null
        scope.launch {
            val (result, err) = loadOverview(Api.RetryListener { n, wait, why -> overviewRetrying = retryLine(n, wait, why) })
            if (result != null) {
                overview = result
                overviewError = null
                overviewAt = System.currentTimeMillis()
            } else {
                overviewError = err ?: "查询失败"     // 失败时保留上一次的概况
            }
            overviewRetrying = null
            loadingOverview = false
        }
    }

    fun loadDetailOf(pile: SchoolPile) {
        if (loadingDetail == pile.gid) return
        loadingDetail = pile.gid
        detailRetrying.remove(pile.gid)
        scope.launch {
            val (result, err) = loadDetail(pile, Api.RetryListener { n, wait, why -> detailRetrying[pile.gid] = retryLine(n, wait, why) })
            if (result != null) {
                details[pile.gid] = result
                detailErrors.remove(pile.gid)
            } else {
                detailErrors[pile.gid] = err ?: "查询失败"
            }
            detailRetrying.remove(pile.gid)
            loadingDetail = null
        }
    }

    // 现场记录: 打开这一页时、点刷新时各向令牌服务取一次(取不到的原因由 App 保存, 写在标题下面)
    fun refreshFixesNow() { scope.launch { refreshFixes() } }

    LaunchedEffect(Unit) { refreshFixesNow(); refreshOverview() }
    // 名单是另外取的: 打开这一页时名单还没有、之后才到的话, 这时再问空闲数
    LaunchedEffect(piles.size) { if (piles.isNotEmpty() && overview == null && !loadingOverview) refreshOverview() }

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

    val q = query.trim()
    // 排序菜单里选"按距离排序": 取一次位置, 取到后改成本页的排序方式。刷新空闲数不会取位置, 也不会改排序方式
    fun sortByDistance() {
        if (locating) return
        scope.launch { locate { sortMode = SortMode.BY_DISTANCE; sortedCount++ } }
    }
    // 默认排序: 有空闲的在前, 其次满员, 再次没有概况的, 离线在最后; 组内空闲数多的在前, 再按名称
    fun rank(p: SchoolPile): Int {
        val s = overview?.get(p.gid) ?: return 2
        if (!s.online) return 3
        return if ((s.free ?: 0) > 0) 0 else 1
    }
    // 按距离排序: 近的在前; 坐标相同的按名称。名单里每台都有坐标, 所以每台都有距离
    fun distanceOf(p: SchoolPile): Double? =
        fix?.let { Geo.distanceMeters(it.pos, LatLon(p.lat, p.lng)) }
    val shown = remember(pilesNow, q, overview, sortMode, fix) {
        val matched = pilesNow.filter { q.isEmpty() || it.name.contains(q, ignoreCase = true) || it.address.contains(q) }
        when (sortMode) {
            SortMode.DEFAULT -> matched.sortedWith(compareBy<SchoolPile> { rank(it) }
                .thenByDescending { overview?.get(it.gid)?.free ?: -1 }
                .thenBy { it.name })
            SortMode.BY_DISTANCE -> matched.sortedWith(compareBy<SchoolPile> { distanceOf(it) ?: Double.MAX_VALUE }
                .thenBy { it.name })
        }
    }
    // 搜索词变了, 列表的内容就变了, 回到顶部。不回的话会停在原来的滚动位置(列表变短时停在最末尾),
    // 看到的是结果的最后几条(2026-11-24 模拟器实测)
    LaunchedEffect(q) { listState.scrollToItem(0) }
    // 每排完一次、以及选回默认顺序时回到顶部(原因见首页 App() 里的同一段)
    LaunchedEffect(sortedCount) { if (sortedCount > 0) listState.scrollToItem(0) }
    LaunchedEffect(sortMode) { if (sortMode == SortMode.DEFAULT) listState.scrollToItem(0) }

    // 展开的行内容变长时(刚展开、明细查回来、出错), 如果它的下边缘超出了列表底部, 把列表往上滚刚够的那一点。
    // 明细在这一行下方展开: 这一行贴着屏幕底边时明细会落到屏幕外; 短列表在展开前根本不能滚动,
    // 展开后超出的部分会被底部导航栏压住(两种情况都是 2026-11-24 模拟器实测)。
    // snapshotFlow 等到布局里确实出现了超出量才滚, 不依赖"布局已经完成"的时机
    LaunchedEffect(expanded, details[expanded], detailErrors[expanded], loadingDetail) {
        val gid = expanded ?: return@LaunchedEffect
        val i = shown.indexOfFirst { it.gid == gid }
        if (i < 0) return@LaunchedEffect
        snapshotFlow {
            val info = listState.layoutInfo
            info.visibleItemsInfo.firstOrNull { it.index == i }
                ?.let { it.offset + it.size - info.viewportEndOffset } ?: 0
        }.filter { it > 0 }.first()?.let { listState.animateScrollBy(it.toFloat()) }
    }

    Box(Modifier.fillMaxSize()) {
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
            Column(Modifier.fillMaxSize().statusBarsPadding().imePadding()) {
                // 标题行
                Row(
                    Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("全校充电桩", Modifier.weight(1f), fontSize = 17.sp, fontWeight = FontWeight.Bold)
                    IconButton(onClick = { refreshFixesNow(); refreshOverview() }, enabled = !loadingOverview) {
                        if (loadingOverview) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        else Icon(Icons.Filled.Refresh, contentDescription = "刷新空闲数", tint = FreeFg)
                    }
                    IconButton(onClick = { showMap = true }) {
                        Icon(Icons.Filled.LocationOn, contentDescription = "全校地图", tint = Color(0xFF5B6B7F))
                    }
                    IconButton(onClick = onDismiss) { Icon(Icons.Filled.Close, contentDescription = "关闭") }
                }
                // 标题下面: 概况(占整行宽度); 选了"按距离排序"时还有位置是几点取的、精度多少
                val ov = overview
                val sub = when {
                    piles.isEmpty() -> ""             // 名单还没有: 原因写在名单的那一行里
                    ov == null && loadingOverview -> overviewRetrying ?: "正在获取 ${piles.size} 台的空闲数…"
                    ov == null -> "没有取到空闲数：${overviewError ?: "未知原因"}"
                    else -> {
                        val free = piles.count { val s = ov[it.gid]; s != null && s.online && (s.free ?: 0) > 0 }
                        val offline = piles.count { ov[it.gid]?.online == false }
                        val missing = piles.count { ov[it.gid] == null }
                        buildString {
                            append("共 ${piles.size} 台，有空闲的 $free 台，离线 $offline 台")
                            if (missing > 0) append("，平台没有返回 $missing 台")
                            append(" · 更新于 ")
                            append(SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(overviewAt ?: 0)))
                        }
                    }
                }
                Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
                    // 名单: 还没有取到过(正在取 / 没取到)、这次没有更新(用的是手里那一份, 写明是几点的)、正常时不显示。
                    // 取不到或没有更新时可以点"重试"
                    val (pileLine, pileLineRed) = when {
                        !hasServer && piles.isNotEmpty() -> "没有配置服务器地址：现在用的是本机存着的名单（${fmtMinute(pilesAt)} 取到的）" to false
                        !hasServer -> "没有配置服务器地址：取不到全校名单" to true
                        piles.isEmpty() && pilesLoading -> "正在取全校名单…" to false
                        piles.isEmpty() -> "全校名单没有取到：${pilesError ?: "未知原因"}" to true
                        pilesError != null -> "全校名单没有更新：$pilesError（显示的是 ${fmtMinute(pilesAt)} 取到的名单）" to true
                        else -> "" to false
                    }
                    if (pileLine.isNotEmpty()) {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(pileLine, Modifier.weight(1f), fontSize = 12.sp,
                                color = if (pileLineRed) ErrRed else BusyFg)
                            if (hasServer && !pilesLoading) {
                                TextButton(onClick = onRetryPiles, contentPadding = PaddingValues(horizontal = 8.dp)) {
                                    Text("重试", fontSize = 12.sp, color = FreeFg)
                                }
                            }
                        }
                    }
                    if (pilesRetrying != null) {
                        Text(pilesRetrying!!, fontSize = 12.sp, color = BusyFg)
                    }
                    if (sub.isNotEmpty()) {
                        Text(sub, fontSize = 12.sp, color = if (ov == null && overviewRetrying != null) BusyFg else Color.Gray)
                    }
                    // 上一次的概况还在, 这一次正在重试: 写明第几次、原因
                    if (ov != null && overviewRetrying != null) {
                        Text(overviewRetrying!!, fontSize = 12.sp, color = BusyFg)
                    }
                    if (ov != null && overviewError != null) {
                        Text("刷新失败：$overviewError（显示的是上一次的结果）", fontSize = 12.sp, color = ErrRed)
                    }
                    if (sortMode == SortMode.BY_DISTANCE) fix?.let {
                        Text(locationLine(it, waiting = locating), fontSize = 12.sp, color = Color.Gray)
                    }
                    // 这一页上的位置来自哪里: 有现场记录的台数、更新时间; 取不到时写明原因和现在用的是哪一份。点它进说明页
                    val withFix = piles.count { fixes.containsKey(it.gid) }
                    val clock = SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(fixesAt))
                    val (fixLine, fixLineRed) = when {
                        // 没有配置地址时没有去取; 本机存着上一次取到的记录时, 用的仍然是那一份
                        !hasServer && withFix > 0 ->
                            "没有配置令牌服务地址：现在用的是本机存着的现场记录（$withFix 台，${fmtMinute(fixesAt)} 取到的）" to false
                        !hasServer ->
                            "没有配置令牌服务地址：取不到现场记录的位置，现在用的都是平台登记的（可能不准）" to false
                        fixesError != null && fixesAt > 0 ->
                            "现场记录的位置没有更新：$fixesError（用的是 ${fmtMinute(fixesAt)} 取到的）" to true
                        fixesError != null ->
                            "现场记录的位置没有取到：$fixesError（现在用的都是平台登记的位置）" to true
                        withFix == 0 -> "位置：还没有现场记录，都是平台登记的（可能不准）· 更新于 $clock ›" to false
                        else -> "位置：$withFix 台有现场记录 · 更新于 $clock ›" to false
                    }
                    Text(
                        fixLine, fontSize = 12.sp,
                        color = if (fixLineRed) ErrRed else Color(0xFF5B6B7F),
                        modifier = Modifier.fillMaxWidth().clickable(onClick = onOpenHelp).padding(vertical = 4.dp),
                    )
                }
                // 选了"按距离排序"但取不到位置时, 原因和能做的事写在这里
                locateFailure?.let {
                    LocateErrorBar(
                        it,
                        onAction = { action ->
                            if (action == LocateAction.ASK_PERMISSION) sortByDistance() else onOpenSettings(action)
                        },
                        onDismiss = onDismissLocateFailure,
                    )
                }
                // 搜索框和排序菜单
                Row(
                    Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        modifier = Modifier.weight(1f).padding(vertical = 4.dp),
                        placeholder = { Text("搜索名称或地址", fontSize = 14.sp) },
                        leadingIcon = { Icon(Icons.Filled.Search, contentDescription = null) },
                        singleLine = true,
                    )
                    SortMenuButton(mode = sortMode, running = locating, tint = Color(0xFF5B6B7F), onPick = { m ->
                        if (m == SortMode.DEFAULT) sortMode = SortMode.DEFAULT else sortByDistance()
                    })
                }
                if (shown.isEmpty()) {
                    if (piles.isNotEmpty()) {          // 名单还没有时上面已经写了原因, 这里不再写"没有匹配"
                        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                            Text("没有匹配的充电桩", color = Color.Gray)
                        }
                    }
                } else {
                    // 避开底部的系统导航栏(3 键导航时它盖在内容上面, 不避开的话最后几行会被挡住, 2026-11-24 模拟器实测)。
                    // 键盘弹出时外层的 imePadding 已经占用了这个空间, 这里不会再重复留白
                    LazyColumn(
                        Modifier.fillMaxSize().navigationBarsPadding(),
                        state = listState,
                        contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 4.dp, bottom = 24.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        // key 用 GID: 排序后每一行仍然是原来那一行
                        items(shown.size, key = { shown[it].gid }) { i ->
                            val p = shown[i]
                            SchoolRow(
                                pile = p,
                                status = overview?.get(p.gid),
                                inMyList = p.gid in myGids,
                                expanded = expanded == p.gid,
                                detail = details[p.gid],
                                detailError = detailErrors[p.gid],
                                detailRetrying = detailRetrying[p.gid],
                                loadingDetail = loadingDetail == p.gid,
                                distance = if (sortMode == SortMode.BY_DISTANCE) {
                                    fix?.let { f -> distanceOf(p)?.let { Geo.formatDistance(it) } }
                                } else null,
                                onToggle = {
                                    if (expanded == p.gid) {
                                        expanded = null
                                    } else {
                                        expanded = p.gid
                                        loadDetailOf(p)     // 每次展开都重新查这一台
                                    }
                                },
                                onLocate = { mapTarget = p },
                                onAdd = { onAdd(p) },
                                fix = fixes[p.gid],
                                onRecord = { onRecord(RecTarget(p.gid, p.name, p.lat, p.lng)) },
                            )
                        }
                    }
                }
            }
        }

        // 两张地图都盖在本页之上。全校地图不指定目标; 定位某一台时以它为中心并弹出名称, 下面有"记录位置"的入口。
        // 传进去的 asStations 坐标已经是"有现场记录就用记录的位置"
        val recordFromMap: (Station) -> Unit = { s -> s.gid?.let { onRecord(RecTarget(it, s.name, s.lat, s.lng)) } }
        if (showMap) {
            StationMapScreen(
                stations = asStations, targetId = null,
                onOpenInApp = {}, onDismiss = { showMap = false },
                fixes = fixes,
            )
        }
        mapTarget?.let { t ->
            val idx = pilesNow.indexOfFirst { it.gid == t.gid }     // 按编号找: 等待期间现场记录可能更新了
            if (idx >= 0) {
                StationMapScreen(
                    stations = asStations, targetId = idx + 1L,
                    onOpenInApp = { openInApp = it }, onDismiss = { mapTarget = null },
                    fixes = fixes, onRecord = recordFromMap,
                )
            }
        }
        openInApp?.let { s ->
            MapPickerDialog(
                s, sourceNote = s.gid?.let { fixes[it] }?.let { "位置来自现场记录：${it.topText}" },
                onDismiss = { openInApp = null })
        }
    }
}

/** 一台桩的概况: 空闲 N/M、满员 M、离线、没有数据 */
@Composable
private fun StatusChip(status: NearbyStatus?) {
    val (text, bg, fg) = when {
        status == null -> Triple("—", IdleBg, IdleFg)
        !status.online -> Triple("离线", IdleBg, IdleFg)
        (status.free ?: 0) > 0 -> Triple("空闲 ${status.free}/${status.total}", FreeBg, FreeFg)
        else -> Triple("满员 ${status.total}", IdleBg, IdleFg)
    }
    Surface(color = bg, shape = RoundedCornerShape(10.dp)) {
        Text(text, color = fg, fontSize = 12.sp, fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp))
    }
}

/**
 * 列表里的一行: 名称、概况、位置按钮。点开后显示位置的来源、插口明细、"加入我的桩"和"我在桩旁，记录位置"。
 * 选了按距离排序时还显示距离; 有现场记录的桩带一个绿色标记
 */
@Composable
private fun SchoolRow(
    pile: SchoolPile,
    status: NearbyStatus?,
    inMyList: Boolean,
    expanded: Boolean,
    detail: StationSnapshot?,
    detailError: String?,
    detailRetrying: String?,      // 正在重试时写明第几次、原因
    loadingDetail: Boolean,
    distance: String? = null,     // 选了"按距离排序"之后才有: 到这台桩的距离
    fix: PileFix? = null,         // 这台桩的现场记录(没有就是 null)
    onToggle: () -> Unit,
    onLocate: () -> Unit,
    onAdd: () -> Unit,
    onRecord: () -> Unit,
) {
    Card(
        Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = Color.White),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
    ) {
        Column(Modifier.padding(start = 14.dp, end = 4.dp, top = 6.dp, bottom = 6.dp)) {
            Row(
                Modifier.fillMaxWidth().clickable(onClick = onToggle),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    pile.name,
                    Modifier.weight(1f).padding(vertical = 4.dp),
                    fontSize = 15.sp, fontWeight = FontWeight.Bold,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
                if (loadingDetail) {
                    CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(6.dp))
                }
                if (distance != null) {
                    Text(distance, fontSize = 13.sp, color = Color(0xFF5B6B7F))
                    Spacer(Modifier.width(8.dp))
                }
                // 有现场记录的桩: 绿色标记, 一眼能看出哪些桩的位置是大家现场记的
                if (fix != null) {
                    Text(
                        "现场记录", fontSize = 11.sp, color = FreeFg, fontWeight = FontWeight.Bold, maxLines = 1,
                        modifier = Modifier.background(FreeBg, RoundedCornerShape(8.dp))
                            .padding(horizontal = 6.dp, vertical = 3.dp),
                    )
                    Spacer(Modifier.width(6.dp))
                }
                StatusChip(status)
                Spacer(Modifier.width(2.dp))
                IconButton(onClick = onLocate, Modifier.size(32.dp)) {
                    Icon(Icons.Filled.LocationOn, contentDescription = "查看位置", tint = Color(0xFF5B6B7F))
                }
                Icon(
                    if (expanded) Icons.Filled.KeyboardArrowUp else Icons.Filled.KeyboardArrowDown,
                    contentDescription = if (expanded) "收起" else "展开",
                    tint = Color.Gray, modifier = Modifier.padding(end = 8.dp).size(28.dp),
                )
            }
            if (expanded) {
                // 位置来自哪里: 有现场记录就写明最多的一组几条、谁提供的、其余几条没有采用
                Column(Modifier.padding(top = 4.dp, end = 12.dp)) {
                    if (fix != null) {
                        Text("位置来自现场记录：${fix.topText}", fontSize = 12.sp, color = FreeFg)
                        fix.restText?.let { Text(it, fontSize = 12.sp, color = Color.Gray) }
                        if (fix.tied) {
                            Text("记录不一致：最多和第二多的两组一样多，需要更多人记录", fontSize = 12.sp, color = ErrRed)
                        }
                    } else {
                        Text("平台登记的位置，可能不准。${pile.address}", fontSize = 12.sp, color = Color.Gray)
                    }
                }
                Spacer(Modifier.height(8.dp))
                val channels = detail?.channels
                if (channels != null) {
                    // 与主界面的桩卡片相同的插口网格
                    channels.chunked(5).forEach { row ->
                        Row(
                            Modifier.fillMaxWidth().padding(vertical = 3.dp),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            row.forEach { ch -> ChannelChip(ch, Modifier.weight(1f)) }
                            repeat(5 - row.size) { Spacer(Modifier.weight(1f)) }
                        }
                    }
                    Spacer(Modifier.height(4.dp))
                }
                when {
                    channels == null && detailError != null ->
                        Text(detailError, fontSize = 13.sp, color = ErrRed,
                            modifier = Modifier.padding(vertical = 4.dp))
                    channels == null && detailRetrying != null ->
                        Text(detailRetrying, fontSize = 13.sp, color = BusyFg,
                            modifier = Modifier.padding(vertical = 4.dp))
                    channels == null ->
                        Text("正在查询这一台的插口…", fontSize = 13.sp, color = Color.Gray,
                            modifier = Modifier.padding(vertical = 4.dp))
                }
                // 已有上一次的明细、这一次正在重试: 在明细下面写明
                if (channels != null && detailRetrying != null) {
                    Text(detailRetrying, fontSize = 12.sp, color = BusyFg, modifier = Modifier.padding(top = 2.dp))
                }
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    if (inMyList) {
                        Text("已在主列表里", fontSize = 13.sp, color = Color.Gray,
                            modifier = Modifier.padding(start = 4.dp))
                    } else {
                        TextButton(onClick = onAdd) { Text("加入我的桩", color = FreeFg) }
                    }
                    Spacer(Modifier.weight(1f))
                    TextButton(onClick = onRecord) {
                        Icon(Icons.Filled.Create, contentDescription = null, tint = FreeFg,
                            modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("我在桩旁，记录位置", color = FreeFg)
                    }
                }
            }
        }
    }
}
