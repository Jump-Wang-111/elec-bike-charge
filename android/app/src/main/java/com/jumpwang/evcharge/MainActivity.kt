package com.jumpwang.evcharge

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Create
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Place
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.app.ActivityCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.coroutines.resume

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { App() }
    }
}

/** 等系统对"申请定位权限"的答复。App 里同一个时刻只会申请一次 */
private class PendingPermissionReply {
    private var cont: kotlin.coroutines.Continuation<Map<String, Boolean>>? = null

    /** 发起申请并等答复。返回每一项权限是否被允许 */
    suspend fun ask(launcher: ActivityResultLauncher<Array<String>>): Map<String, Boolean> {
        val grants = suspendCancellableCoroutine { cont ->
            this.cont = cont
            launcher.launch(Locator.PERMISSIONS)
        }
        cont = null
        return grants
    }

    fun resume(grants: Map<String, Boolean>) { cont?.resume(grants) }
}

// ---------- 颜色 ----------(全校页 SchoolScreen.kt 也用这几个颜色)
val FreeBg = Color(0xFFE6F7EF)
val FreeFg = Color(0xFF00A870)
val BusyBg = Color(0xFFFFF1E0)
val BusyFg = Color(0xFFE8720C)
val IdleBg = Color(0xFFF2F3F5)
val IdleFg = Color(0xFF8A919F)
val StartBg = Color(0xFFE8F1FF)
val StartFg = Color(0xFF1667DB)

/** App 注册的运营商; 全校页里预置的学校桩都属于它 */
const val SCHOOL_OPERATOR = "100664"

/** 没有位置权限时, 说明位置会不会被发送的一句话(与 RecordScreen、说明页里写的一致) */
internal const val LOCATION_PRIVACY_NOTE =
    "按距离排序只在手机上算距离，不会把位置传出去。只有在“现场记录”页面点“上传”，当时的位置才会发到服务器"

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun App() {
    val context = LocalContext.current
    val store = remember { Store.get(context) }
    val scope = rememberCoroutineScope()

    val stations = remember { mutableStateListOf<StationUiState>() }
    var tokenExpired by remember { mutableStateOf(false) }
    var showSettings by remember { mutableStateOf(false) }
    var showAdd by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf<Station?>(null) }
    var deleting by remember { mutableStateOf<Station?>(null) }
    var globalLoading by remember { mutableStateOf(false) }
    var locatingStation by remember { mutableStateOf<Long?>(null) }   // 正在取位置的场地 id
    var mapTarget by remember { mutableStateOf<Station?>(null) }  // 要在内嵌地图里显示的场地
    var openInApp by remember { mutableStateOf<Station?>(null) }  // 要改用手机地图 App 打开的场地
    var showSchool by remember { mutableStateOf(false) }          // 是否打开全校充电桩页
    // "按距离排序": 首页和全校页共用同一份位置、是否正在取、取不到的原因; 排序方式各页自己记。
    // 平时不取位置、不排序, 只在用户选"按距离排序"时取一次、排一次
    var fix by remember { mutableStateOf<Fix?>(null) }
    var locating by remember { mutableStateOf(false) }
    var locateFailure by remember { mutableStateOf<LocateFailure?>(null) }
    var homeSort by remember { mutableStateOf(SortMode.DEFAULT) }
    var homeSortedCount by remember { mutableStateOf(0) }       // 首页每完成一次"按距离排序"加 1
    var coordError by remember { mutableStateOf<String?>(null) }  // 最近一次"按距离排序"前取桩的位置的失败原因
    // 现场记录的桩位置(服务器按记录分组后的结果)。有记录的桩, 地图、按距离排序、"用地图App打开"都用记录的位置;
    // 本机原来存的桩记录(stations)不改。这份结果存在本机, 取不到新的时用上一次取到的, 并在界面上写明
    val savedFixes = remember { store.loadFixes() }
    var fixes by remember { mutableStateOf(savedFixes.first) }
    var fixesAt by remember { mutableStateOf(savedFixes.second) }      // 这份记录是什么时候取到的(0 = 还没有取到过)
    var fixesError by remember { mutableStateOf<String?>(null) }       // 最近一次取现场记录失败的原因
    var recording by remember { mutableStateOf<RecTarget?>(null) }     // 要现场记录位置的桩(不为 null 时盖着记录页面)
    var showFixHelp by remember { mutableStateOf(false) }              // 说明页
    // 更新页面(有新版本时从首页的提示或设置页进来)。转屏时系统会重建页面, 用 rememberSaveable 让它不会自己关掉
    var showUpdate by rememberSaveable { mutableStateOf(false) }
    val homeListState = rememberLazyListState()
    val permissionReply = remember { PendingPermissionReply() }
    val locationLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { grants ->
        permissionReply.resume(grants)
    }
    // 全校充电桩的名单(1.3.1 起在服务器上维护): 这里是本机存着的上一次取到的那一份, 每次冷启动向服务器要一次
    // (loadSchoolPiles)。还没有取到过时是空的, 全校页上写明原因并给"重试"
    val storedPiles = remember { store.loadSchoolPiles() }
    var schoolPiles by remember { mutableStateOf(storedPiles?.second ?: emptyList()) }
    var schoolPilesVersion by remember { mutableStateOf(storedPiles?.first ?: "") }
    var schoolPilesAt by remember { mutableStateOf(store.schoolPilesAt) }        // 手里这份名单是什么时候取到的(0 = 还没有取到过)
    var schoolPilesError by remember { mutableStateOf<String?>(null) }
    var schoolPilesRetrying by remember { mutableStateOf<String?>(null) }
    var loadingPiles by remember { mutableStateOf(false) }

    fun reload() {
        stations.clear()
        stations.addAll(store.loadStations().map { StationUiState(it) })
    }

    fun persist() = store.saveStations(stations.map { it.station })

    // 每台场地刷新各自的任务。同一台又刷新一次时先把上一次的停掉: 正在进行的请求和重试前的等待都立刻停
    val refreshJobs = remember { HashMap<Long, kotlinx.coroutines.Job>() }

    /** 把一台场地的状态写回列表。等待网络期间这台场地可能已经被删除, 所以按 id 找, 找不到就不写 */
    fun putState(id: Long, state: StationUiState) {
        val i = stations.indexOfFirst { it.station.id == id }
        if (i >= 0) stations[i] = state
    }

    fun refreshOne(id: Long): kotlinx.coroutines.Job? {
        val cur = stations.firstOrNull { it.station.id == id } ?: return null
        refreshJobs.remove(id)?.cancel()
        val job = scope.launch {
            var st = cur.copy(loading = true, error = null, retrying = null)
            putState(id, st)
            try {
                if (store.relayUrl.isEmpty()) {
                    throw NetworkException("还没有填服务器地址，请先点右上角的“设置”填写")
                }
                // 按规则重试时, 在卡片上写明第几次、原因
                val listener = Api.RetryListener { n, wait, why ->
                    val i = stations.indexOfFirst { it.station.id == id }
                    if (i >= 0) stations[i] = stations[i].copy(retrying = retryLine(n, wait, why))
                }
                var gid = st.station.gid
                var op = st.station.operatorId
                if (gid == null || op == null) {
                    val (g, o) = Api.deviceByQr(store.relayUrl, st.station.qrDevice, st.station.qrType, listener)
                    gid = g; op = o
                    st.station.gid = g
                    st.station.operatorId = o
                }
                val snap = Api.stationStatus(store.relayUrl, gid!!, op ?: "100664", listener)
                st.station.deviceName = snap.deviceName
                // 自动命名: 平台返回了场地名且用户没改过名 → 用场地名做标题
                if (st.station.autoNamed && !snap.deviceName.isNullOrEmpty()
                    && st.station.name != snap.deviceName) {
                    st.station.name = snap.deviceName!!
                }
                tokenExpired = false
                putState(id, st.copy(
                    loading = false, snapshot = snap,
                    updatedAt = System.currentTimeMillis(), error = null, retrying = null,
                ))
                persist()
            } catch (e: CancellationException) {
                throw e             // 又刷新了一次, 或者页面关了: 这一次的结果不写
            } catch (e: TokenExpiredException) {
                // 平台(经由服务器)明确回 02: 服务器上的令牌不能用。令牌不在手机上, App 做不了什么, 服务器会定期换新的
                tokenExpired = true
                putState(id, st.copy(loading = false, retrying = null, error = "${e.message}，稍后再刷新"))
            } catch (e: NetworkException) {
                // 连不上、超时、应答没传完、服务器回错误码: Api 已经按规则重试过(重试过程写在卡片上), 原因由 Api 写详细
                tokenExpired = false
                putState(id, st.copy(loading = false, retrying = null, error = e.message ?: "网络连接失败"))
            } catch (e: Exception) {
                tokenExpired = false
                putState(id, st.copy(loading = false, retrying = null, error = e.message ?: "查询失败"))
            }
        }
        refreshJobs[id] = job
        return job
    }

    fun refreshAll() {
        if (globalLoading) return
        globalLoading = true
        scope.launch {
            stations.map { it.station.id }.map { refreshOne(it) }.forEach { it?.join() }
            globalLoading = false
        }
    }

    /**
     * 全校页向服务器发请求时用这个: 返回 (结果, 失败原因), 两者必有一个为空。
     * 网络不好时 Api 按规则重试, 每次重试之前调用 [onRetry](第几次、等几秒、原因), 页面上用来写"正在重试"
     */
    suspend fun <T> schoolRequest(
        onRetry: Api.RetryListener = Api.NO_RETRY_LISTENER,
        request: suspend (Api.RetryListener) -> T,
    ): Pair<T?, String?> {
        return try {
            request(onRetry) to null
        } catch (e: CancellationException) {
            throw e
        } catch (e: TokenExpiredException) {
            tokenExpired = true
            null to "${e.message}，稍后再刷新"
        } catch (e: Exception) {
            null to (e.message ?: "查询失败")
        }
    }

    /** 系统有没有记着"用户拒绝过定位权限"(shouldShowRequestPermissionRationale)。页面不是 Activity 时按"没有记"算 */
    fun systemRecordedDenial(): Boolean {
        val activity = context as? Activity ?: return false
        return ActivityCompat.shouldShowRequestPermissionRationale(activity, Manifest.permission.ACCESS_COARSE_LOCATION)
    }

    /** 没有位置权限就向系统申请一次。返回 null 表示有权限; 否则返回原因(带用户能做的一件事) */
    suspend fun askLocationPermission(purpose: String, withNote: Boolean): LocateFailure? {
        if (Locator.hasPermission(context)) return null
        val deniedBefore = systemRecordedDenial()
        val grants = permissionReply.ask(locationLauncher)
        if (grants[Manifest.permission.ACCESS_COARSE_LOCATION] == true) return null
        // 没有被允许时, App 能确定的只有系统当场回答的一个事实: 有没有记着"用户拒绝过"(申请前、申请后各问一次)。
        // 单看一次申请分不清"询问被关掉了"和"系统不再弹询问": 两种情况下这个页面都会被系统暂停一次、收到的答复都是"拒绝"
        // (2026-12-04 抓系统的事件日志实测; 1.3.3 及以前把前一种错当成后一种, 提示"系统不会再弹出询问", 实际上会再问)。
        // 也不能够靠 App 自己记住"见过拒绝"来补: 系统设置里的"重置应用偏好设置"会清掉系统的记录而 App 的数据还在,
        // 那一位就错了(同日实测)。按能确定的事实分:
        //   申请前没有记录、申请后有        用户刚才点了"不允许"(第一次)             还会再问   "再次申请"
        //   申请前有、申请后也有            记录没有变: 这次的询问被关掉了            还会再问   "再次申请"
        //   申请前有、申请后没有            用户第二次点了"不允许"                   不再问     "打开设置"
        //   前后都没有记录                  说不准, 下面几种都符合, 所以说都成立的话、两个按钮都给:
        //                                  Android 11 起刚装好就关掉了询问(还会再问); 拒绝过两次之后 App 重启了(不再问);
        //                                  在系统设置里做过"重置应用偏好设置"之后关掉了询问(还会再问);
        //                                  Android 10 及更早: 拒绝时勾了"不再询问"(不再问)
        // 依据(2026-12-04, 模拟器 Android 15 实测): "不再询问"只由询问里的第二次拒绝造成; 在系统设置里把权限改成"不允许"
        // (不论之前是没记录、拒绝过一次、还是允许过)之后, 系统照样会再问
        val deniedNow = systemRecordedDenial()
        val note = if (withNote) LOCATION_PRIVACY_NOTE else ""
        return when {
            !deniedBefore && deniedNow ->
                LocateFailure("需要位置权限才能$purpose，你刚才选了不允许。$note", LocateAction.ASK_PERMISSION, "再次申请")
            deniedBefore && deniedNow ->
                LocateFailure(
                    (if (Build.VERSION.SDK_INT >= 30) "需要位置权限才能$purpose，你刚才关掉了弹窗、还没有选择。"
                     else "需要位置权限才能$purpose，这次也没有允许。") + note,
                    LocateAction.ASK_PERMISSION, "再次申请")
            deniedBefore ->
                LocateFailure(
                    "没有位置权限，系统也不会再弹窗了，没法$purpose。" +
                        "请到系统设置里，打开这个应用的“位置”权限",
                    LocateAction.OPEN_APP_SETTINGS, "打开设置")
            else ->
                LocateFailure(
                    "没有位置权限，没法$purpose。你可以点“再次申请”；" +
                        "如果系统不再弹窗，请到系统设置里打开这个应用的“位置”权限。$note",
                    LocateAction.ASK_PERMISSION, "再次申请", LocateAction.OPEN_APP_SETTINGS, "打开设置")
        }
    }

    /**
     * 取一次位置(首页和全校页的"按距离排序"都用它)。没有权限就先向系统申请。
     * 每取到一个位置, 先记到 fix, 再调用 [onFix]。返回是否取到过位置; 取不到的原因记在 locateFailure。
     */
    suspend fun locateOnce(onFix: (Fix) -> Unit): Boolean {
        val denied = askLocationPermission("按距离排序", withNote = true)
        if (denied != null) {
            locateFailure = denied
            return false
        }
        locateFailure = null
        locating = true
        try {
            val failure = Locator.locate(context) { f -> fix = f; onFix(f) }
            if (failure != null) locateFailure = failure
            return failure == null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            locateFailure = LocateFailure("定位时出错：${describe(e)}")
            return false
        } finally {
            locating = false
        }
    }

    /**
     * 记录位置用: 取到第一个卫星定位后再等 6 秒, 这期间精度更高的替换掉之前的。
     * 结果只交给调用方, 不动首页和全校页共用的提示条(记录页面自己显示原因和能做的事)
     */
    suspend fun locateForRecording(onFix: (Fix) -> Unit): LocateFailure? {
        val denied = askLocationPermission("记录位置", withNote = false)
        if (denied != null) return denied
        return try {
            Locator.locate(context, REC_SETTLE_MS) { f -> fix = f; onFix(f) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            LocateFailure("定位时出错：${describe(e)}")
        }
    }

    /**
     * 把列表里还没有坐标的桩的坐标从令牌服务取回来(一次请求带上所有缺坐标的桩), 存进各自的场地记录。
     * 平台登记的位置是静态数据, 取到一次就够。返回 null 表示都取到了(或者没有要取的), 否则是失败原因。
     * "查看位置"和"按距离排序"都先调用它
     */
    suspend fun ensureCoordinates(): String? {
        val gids = stations.map { it.station }
            .filter { (it.lat == null || it.lng == null) && it.gid != null }
            .mapNotNull { it.gid }
            .distinct()
        if (gids.isEmpty()) return null
        if (store.relayUrl.isEmpty()) return "还没有填服务器地址"
        return try {
            val table = Api.fetchDeviceLocations(store.relayUrl, gids)
            // 等待期间列表可能变化, 所以按 GID 逐个补全, 再按 id 写回。坐标放进新的 Station 对象再写回列表,
            // 原因见"重命名"那里
            stations.toList().forEach { state ->
                val cur = state.station
                if (cur.lat != null && cur.lng != null) return@forEach
                val loc = cur.gid?.let { table[it] } ?: return@forEach
                putState(cur.id, state.copy(station = cur.copy(lat = loc.lat, lng = loc.lng, address = loc.address)))
            }
            persist()
            null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            e.message ?: "获取位置失败"
        }
    }

    /**
     * 向服务器取一次现场记录的桩位置。取到了就换掉手里的这一份并存到本机;
     * 取不到时保留原来的这一份, 并记下原因(界面上写明"用的是某时取到的")。
     * 网络不好时 Api 按规则重试, 重试完了还不行才算取不到
     */
    suspend fun loadFixes() {
        if (store.relayUrl.isEmpty()) {
            fixesError = null          // 没有配置地址, 所以没有去取; 全校页上另外写明"还没有填服务器地址"
            return
        }
        try {
            val table = Api.fetchFixes(store.relayUrl)
            fixes = table
            fixesAt = System.currentTimeMillis()
            store.saveFixes(table, fixesAt)
            fixesError = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            fixesError = e.message ?: "获取现场记录失败"
        }
    }

    /** 向服务器取一次全校名单。带着本机存着的版本去问: 没有变(304)只更新时间; 变了就换成本机的新名单。
     *  没有配置服务器地址时不取(全校页上另外写明)。失败的原因留在 schoolPilesError, 全校页上写明并可以重试 */
    fun loadSchoolPiles() {
        if (loadingPiles) return
        if (store.relayUrl.isEmpty()) {
            schoolPilesError = null
            return
        }
        loadingPiles = true
        schoolPilesError = null
        schoolPilesRetrying = null
        scope.launch {
            try {
                val got = Api.fetchSchoolPiles(store.relayUrl, schoolPilesVersion,
                    Api.RetryListener { n, wait, why -> schoolPilesRetrying = retryLine(n, wait, why) })
                if (got != null) {                 // null = 没有变(304)
                    schoolPiles = got.piles
                    schoolPilesVersion = got.version
                    store.saveSchoolPiles(got.version, got.piles)
                }
                schoolPilesAt = System.currentTimeMillis()
                store.schoolPilesAt = schoolPilesAt
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                schoolPilesError = e.message ?: "获取全校名单失败"
            }
            schoolPilesRetrying = null
            loadingPiles = false
        }
    }

    /** 打开记录页面: 用户站在这台桩旁边, 用手机当时的位置记为它的位置 */
    fun startRecording(t: RecTarget) { recording = t }

    /** 首页卡片菜单里"记录这台桩的位置"的入口; 没有编号的桩返回 null(上传用的是桩编号)。
     *  记录页面上要显示"离这台桩目前显示的位置多远", 所以传的是换过之后的位置 */
    fun recordAction(s: Station): (() -> Unit)? {
        val g = s.gid ?: return null
        val shown = s.withFix(fixes[g])
        return { startRecording(RecTarget(g, shown.name, shown.lat, shown.lng)) }
    }

    /**
     * 首页的"按距离排序"。桩要有坐标才排得了: 首页的桩只有点过"查看位置"才存有坐标, 所以先取一次坐标。
     * 一台有坐标的都没有时不申请位置权限、不取位置(排不了), 只提示原因
     */
    fun sortHomeByDistance() {
        scope.launch {
            coordError = ensureCoordinates()
            val located = { st: StationUiState -> st.station.lat != null && st.station.lng != null }
            if (stations.none(located)) {
                // 还没取回过信息的桩(没有 GID)查不了位置, 要先刷新一次
                val hint = if (stations.any { it.station.gid == null }) {
                    "。先点右上角的刷新，App 取回每台桩的信息之后才能查到它们的位置"
                } else ""
                locateFailure = LocateFailure(if (coordError != null) {
                    "获取桩的位置失败（$coordError），列表里都没有位置信息，没法按距离排序$hint"
                } else {
                    "列表里的桩都没有位置信息，没法按距离排序$hint"
                })
                return@launch
            }
            val missing = stations.count { !located(it) }
            val sorted = locateOnce { homeSort = SortMode.BY_DISTANCE; homeSortedCount++ }
            // 取位置表这一步失败时提示一声(卡片上只写了"没有取到位置")。取成功了但平台本来就没有登记某台的位置时
            // 不提示: 卡片上已经写明
            if (sorted) coordError?.let { err ->
                locateFailure = LocateFailure("有 $missing 台没有取到位置（$err），排在最后")
            }
        }
    }

    /** 按距离排序时, 没有坐标的桩在卡片上写的一句话 */
    fun noPositionText(st: StationUiState): String = when {
        st.station.gid == null -> "还没有这台桩的信息（先点右上角的刷新）"
        coordError != null -> "没有取到位置"
        else -> "平台没有登记这台桩的位置"
    }

    fun doLocateAction(action: LocateAction) {
        when (action) {
            LocateAction.ASK_PERMISSION -> sortHomeByDistance()
            LocateAction.OPEN_APP_SETTINGS -> openAppSettings(context)
            LocateAction.OPEN_LOCATION_SETTINGS -> openLocationSettings(context)
            LocateAction.NONE -> {}
        }
    }

    // 把全校页里的一台桩加进主列表。它的 GID、运营商、名称、坐标都已齐全, 不需要设备号
    fun addSchoolPile(pile: SchoolPile) {
        if (stations.any { it.station.gid == pile.gid }) return
        val list = store.loadStations()
        val s = Station(
            id = System.currentTimeMillis(),
            name = pile.name,
            qrDevice = "",
            gid = pile.gid,
            operatorId = SCHOOL_OPERATOR,
            deviceName = pile.name,
            lat = pile.lat,
            lng = pile.lng,
            address = pile.address,
        )
        list.add(s)
        store.saveStations(list)
        // 只把新卡片加到列表末尾, 不重建整个列表(2026-12-03; 之前这里调 reload(), 其他卡片的状态会被清空, 要再点一次刷新)
        stations.add(StationUiState(s))
        refreshOne(s.id)
    }

    // 查看位置: 已有坐标直接弹地图; 没有则向令牌服务取位置——一次请求带上本机列表里所有还缺坐标的桩,
    // 取到后存进各自的场地记录，之后不再联网。坐标是静态数据。
    fun locate(id: Long) {
        val st = stations.firstOrNull { it.station.id == id } ?: return
        // 有现场记录就用记录的位置
        val s = st.station.withFix(st.station.gid?.let { fixes[it] })
        if (s.lat != null && s.lng != null) { mapTarget = s; return }
        if (s.gid == null) {
            Toast.makeText(context, "还没有这台桩的信息，请先点右侧刷新按钮", Toast.LENGTH_SHORT).show()
            return
        }
        if (store.relayUrl.isEmpty()) {
            Toast.makeText(context, "查看位置需要服务器地址，请先去设置里填写", Toast.LENGTH_SHORT).show()
            return
        }
        if (locatingStation != null) return
        locatingStation = s.id
        scope.launch {
            try {
                // 一次请求带上本机列表里所有还缺坐标的桩(目标桩一定在其中)
                val err = ensureCoordinates()
                if (err != null) Toast.makeText(context, "获取位置失败：$err", Toast.LENGTH_LONG).show()
                val now = stations.firstOrNull { it.station.id == s.id }?.station?.withFix(fixes[s.gid])
                if (now?.lat != null && now.lng != null) mapTarget = now
                else if (err == null) {
                    // 取到了位置表, 但里面没有这一台: 每点一次都会重新查一次, 平台以后登记了它就能查到
                    Toast.makeText(context, "平台没有登记这台桩的位置", Toast.LENGTH_SHORT).show()
                }
            } finally {
                locatingStation = null
            }
        }
    }

    // 初始化: 读出保存的场地, 取现场记录, 自动查一次 App 更新, 然后刷新全部状态。
    // 对平台的查询全部经由服务器, 手机上不再存令牌(1.3.0 起), 所以启动时没有"取令牌"这一步
    LaunchedEffect(Unit) {
        reload()
        store.clearCredentials()      // 1.2.x 及更早的版本在本机存过平台令牌: 升级后清掉
        // 现场记录另外去取, 不耽误状态刷新(服务器连不上时要等重试结束才报失败)
        launch { loadFixes() }
        // 全校名单也是另外去取: 没有变时服务器只回 304
        loadSchoolPiles()
        // App 更新: 清掉已经装上的旧版本留下的安装包, 并自动查一次有没有新版本
        // (每个进程只查一次; 没有配置服务器地址时不查; 查不成的原因记在设置页里)
        Updater.init(context)
        Updater.autoCheck(context, store.relayUrl)
        refreshAll()
    }

    // 首页列表的显示顺序, 元素是场地的 id: 默认是保存时的顺序; 按距离排序时近的在前。
    // 顺序里只放 id, 不放 stations 里的下标: 删除一台之后列表变短, 界面刷新之前 Compose 会先按旧的下标取一次,
    // 取到已经不存在的那一台就会崩溃(2026-11-24 模拟器实测, IndexOutOfBoundsException)
    // 有现场记录的桩换成记录的位置。只用来显示和计算; stations 里存的还是平台登记的位置
    val effStations = stations.map { it.station.withFix(it.station.gid?.let { g -> fixes[g] }) }
    val homeOrder = remember(stations.toList(), homeSort, fix, fixes) { homeOrderOf(effStations, homeSort, fix) }
    // 每排完一次就回到列表顶部, 最先看到的是最近的那台。不回的话列表会停在原来那一台上: 再点一次"按距离排序"
    // 换了位置重排后, 最近的那台不在屏幕里; 选回"默认顺序"后第一台会被顶到屏幕外面(2026-11-24 模拟器实测)。
    // 已经是"按距离排序"时再点一次, 排序方式没变、变的是位置, 所以另外用 homeSortedCount 计数。
    // 一次排序里如果先收到网络定位、几秒后又被 GPS 的结果替换, 列表会再排一次, 但不再回到顶部
    LaunchedEffect(homeSortedCount) { if (homeSortedCount > 0) homeListState.scrollToItem(0) }
    LaunchedEffect(homeSort) { if (homeSort == SortMode.DEFAULT) homeListState.scrollToItem(0) }

    // 最外层容器: 地图界面作为一层直接盖在主界面上, 不用弹窗
    Box(Modifier.fillMaxSize()) {
        Scaffold(
            topBar = {
                TopAppBar(
                    title = { Text("充电桩速查", fontWeight = FontWeight.Bold) },
                    actions = {
                        SortMenuButton(mode = homeSort, running = locating, tint = Color.White, onPick = { m ->
                            if (m == SortMode.DEFAULT) homeSort = SortMode.DEFAULT else sortHomeByDistance()
                        })
                        IconButton(onClick = { refreshAll() }) {
                            Icon(Icons.Filled.Refresh, contentDescription = "全部刷新")
                        }
                        IconButton(onClick = { showSettings = true }) {
                            Icon(Icons.Filled.Settings, contentDescription = "设置")
                        }
                    },
                    colors = TopAppBarDefaults.topAppBarColors(
                        containerColor = Color(0xFF00A870),
                        titleContentColor = Color.White,
                        actionIconContentColor = Color.White,
                    ),
                )
            },
            floatingActionButton = {
                ExtendedFloatingActionButton(
                    onClick = { showAdd = true },
                    containerColor = Color(0xFF00A870),
                    contentColor = Color.White,
                ) {
                    Icon(Icons.Filled.Add, contentDescription = null)
                    Spacer(Modifier.width(4.dp))
                    Text("添加充电桩")
                }
            },
        ) { pad ->
            Column(Modifier.padding(pad).fillMaxSize()) {
                // 有新版本时在最上面提示(点它进更新页面)。下载中、下好了、没有下完时也在这里显示
                val updateCheck by Updater.check.collectAsState()
                val updateJob by Updater.job.collectAsState()
                updateBannerText(updateCheck, updateJob, store.updateSnoozed)?.let { text ->
                    Surface(
                        Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)
                            .clickable { showUpdate = true },
                        shape = RoundedCornerShape(12.dp),
                        color = Color(0xFFFFF3DF),
                    ) {
                        Text(
                            text, color = Color(0xFF9A5B00), fontWeight = FontWeight.Bold, fontSize = 14.sp,
                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                        )
                    }
                }
                // 选了"按距离排序"但取不到位置时, 原因和能做的事写在这里。
                // 取不到位置的原因首页和全校页共用一份, 打开或关闭全校页时清掉, 免得一个页面上做的事另一个页面跟着提示
                locateFailure?.let {
                    LocateErrorBar(it, onAction = ::doLocateAction, onDismiss = { locateFailure = null })
                }
                // 正在取位置时说明在等什么: 排序按钮上只有转圈, 列表可能已经用网络定位排过一次了
                if (locating) {
                    Text(
                        locatingLine(fix),
                        fontSize = 12.sp, color = Color.Gray,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 2.dp),
                    )
                }
                // 现场记录的位置没有取到时写明原因, 以及现在用的是哪一份; 点它进说明页
                fixesError?.let { err ->
                    Text(
                        "现场记录的位置没有" + (if (fixesAt > 0) "更新：$err（用的是 ${fmtMinute(fixesAt)} 取到的）"
                            else "取到：$err（现在用的都是平台登记的位置）"),
                        color = Color(0xFFCC3322), fontSize = 12.sp,
                        modifier = Modifier.fillMaxWidth().clickable { showFixHelp = true }
                            .padding(horizontal = 16.dp, vertical = 4.dp),
                    )
                }
                if (tokenExpired) {
                    Surface(
                        Modifier.fillMaxWidth().clickable { tokenExpired = false; refreshAll() },
                        color = Color(0xFFFFE9E9),
                    ) {
                        Text(
                            "服务器上的令牌已过期，暂时查不了状态。服务器会定期更新令牌，请稍后点这里或右上角刷新",
                            color = Color(0xFFCC3322),
                            modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                            fontSize = 14.sp,
                        )
                    }
                }
                // 全校充电桩入口: 名单在服务器上维护(1.3.1 起), 点开查看每一台的空闲数; 名单还没有取到时页面上写明原因
                Surface(
                    Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)
                        .clickable { locateFailure = null; showSchool = true },
                    shape = RoundedCornerShape(12.dp),
                    color = FreeBg,
                ) {
                    Row(
                        Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Filled.Place, contentDescription = null, tint = FreeFg)
                        Spacer(Modifier.width(8.dp))
                        Text("全校充电桩", color = FreeFg, fontWeight = FontWeight.Bold,
                            modifier = Modifier.weight(1f))
                        if (schoolPiles.isNotEmpty()) Text("${schoolPiles.size} 台", color = FreeFg, fontSize = 13.sp)
                    }
                }
                if (stations.isEmpty()) {
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text("还没有充电桩\n点右下角按钮添加", textAlign = TextAlign.Center,
                            color = Color.Gray, fontSize = 15.sp)
                    }
                } else {
                    LazyColumn(
                        Modifier.fillMaxSize(),
                        state = homeListState,
                        contentPadding = androidx.compose.foundation.layout.PaddingValues(
                            start = 12.dp, end = 12.dp, top = 10.dp, bottom = 130.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        // key 和顺序都用场地的 id: 顺序变了以后, 每张卡片仍然是原来那一张(卡片上菜单的开合状态不会串)
                        items(homeOrder, key = { it }) { id ->
                            // 这一台刚被删除、列表还没更新时会走到这里: 不画它
                            val st = stations.firstOrNull { it.station.id == id } ?: return@items
                            val stFix = st.station.gid?.let { fixes[it] }
                            StationCard(
                                st = st, refresh = { refreshOne(id) },
                                onRename = { renaming = st.station },
                                onDelete = { deleting = st.station },
                                onLocate = { locate(id) },
                                locating = locatingStation == id,
                                // 选了"按距离排序"时写上到这台桩的距离(有现场记录的按记录的位置算); 没有坐标的写明原因
                                distance = if (homeSort != SortMode.BY_DISTANCE || fix == null) null
                                else fix?.let { f -> stationDistance(st.station.withFix(stFix), f) }
                                    ?.let { "距离 ${Geo.formatDistance(it)}" } ?: noPositionText(st),
                                // 有现场记录时写明是谁提供的
                                fixNote = stFix?.let { "位置来自现场记录（${it.namesText ?: "${it.n} 条没留名"}）" },
                                // 有编号的桩才能记录位置(上传用的是桩编号)
                                onRecord = recordAction(st.station),
                            )
                        }
                    }
                }
            }
        }

        // 全校充电桩页(盖在主界面上, 做法与内嵌地图相同)
        if (showSchool) {
            SchoolScreen(
                piles = schoolPiles,
                pilesLoading = loadingPiles,
                pilesRetrying = schoolPilesRetrying,
                pilesError = schoolPilesError,
                pilesAt = schoolPilesAt,
                onRetryPiles = { loadSchoolPiles() },
                myGids = stations.mapNotNull { it.station.gid }.toSet(),
                loadOverview = { onRetry ->
                    schoolRequest(onRetry) { Api.nearbyOverview(store.relayUrl, schoolPiles.map { it.gid }, it) }
                },
                loadDetail = { pile, onRetry ->
                    schoolRequest(onRetry) { Api.stationStatus(store.relayUrl, pile.gid, SCHOOL_OPERATOR, it) }
                },
                onAdd = { addSchoolPile(it) },
                fix = fix,
                locating = locating,
                locateFailure = locateFailure,
                locate = { onFix -> locateOnce(onFix) },
                onDismissLocateFailure = { locateFailure = null },
                onOpenSettings = ::doLocateAction,
                fixes = fixes,
                fixesError = fixesError,
                fixesAt = fixesAt,
                hasServer = store.relayUrl.isNotEmpty(),
                refreshFixes = { loadFixes() },
                onRecord = ::startRecording,
                onOpenHelp = { showFixHelp = true },
                onDismiss = { locateFailure = null; showSchool = false },
            )
        }

        // 位置按钮打开 App 内的离线地图。有现场记录的桩, 传进去的坐标已经是记录的位置
        mapTarget?.let { t ->
            StationMapScreen(
                stations = effStations, targetId = t.id,
                onOpenInApp = { openInApp = it }, onDismiss = { mapTarget = null },
                fixes = fixes,
                onRecord = { s -> s.gid?.let { startRecording(RecTarget(it, s.name, s.lat, s.lng)) } },
            )
        }

        // 现场记录位置(盖在全校页和地图之上), 说明页再盖在它上面
        recording?.let { t ->
            RecordScreen(
                target = t,
                current = fixes[t.gid],
                hasServer = store.relayUrl.isNotEmpty(),
                initialName = store.fixName,
                locate = { onFix -> locateForRecording(onFix) },
                upload = { lat, lng, acc, name -> Api.uploadFix(store.relayUrl, t.gid, lat, lng, acc, name) },
                onUploaded = { result ->
                    // 上传成功: 服务器给的结果就是这台桩现在的位置, 直接用上(别的桩下次取记录时再更新)
                    fixes = fixes + (t.gid to result)
                    store.saveFixes(fixes, fixesAt)
                },
                onNameSaved = { store.fixName = it },
                onOpenHelp = { showFixHelp = true },
                onOpenSettings = ::doLocateAction,
                onDismiss = { recording = null },
            )
        }
        if (showFixHelp) FixHelpScreen(onDismiss = { showFixHelp = false })

        // 更新页面(盖在最上面): 从首页顶部的提示或设置页进来。关掉它不会中断下载
        if (showUpdate) {
            UpdateScreen(store = store, baseUrl = store.relayUrl, onDismiss = { showUpdate = false })
        }
    }

    // ---------- 弹窗 ----------
    if (showSettings) SettingsDialog(store, onOpenUpdate = { showSettings = false; showUpdate = true }) {
        tokenExpired = false
        showSettings = false
        refreshAll()
        loadSchoolPiles()          // 换了服务器地址: 名单也按新地址取一次
    }

    if (showAdd) AddStationDialog(store, onDone = { qr: QrCode ->
        val list = store.loadStations()
        val s = Station(
            id = System.currentTimeMillis(),
            name = "充电桩${qr.code.takeLast(4)}号",
            qrDevice = qr.code,
            qrType = qr.type,
        )
        list.add(s)
        store.saveStations(list)
        stations.add(StationUiState(s))     // 同 addSchoolPile: 不重建列表(原来这里 reload() 之后全部卡片重新查一遍), 只刷新新加的这一张
        showAdd = false
        refreshOne(s.id)
    }, onDismiss = { showAdd = false })

    renaming?.let { s ->
        var name by remember(s.id) { mutableStateOf(s.name) }
        AlertDialog(
            onDismissRequest = { renaming = null },
            title = { Text("重命名") },
            text = {
                OutlinedTextField(value = name, onValueChange = { name = it }, singleLine = true)
            },
            confirmButton = {
                TextButton(onClick = {
                    val i = stations.indexOfFirst { it.station.id == s.id }
                    if (i >= 0) {
                        // 换一个新的 Station 对象写回列表。直接改旧对象上的名字时, 列表里的这一项前后完全相同,
                        // Compose 会认为列表没有变化, 卡片上还是旧名字, 要到下一次刷新才变(2026-11-24 模拟器实测)
                        val cur = stations[i]
                        stations[i] = cur.copy(station = cur.station.copy(
                            name = name.trim().ifEmpty { s.name },
                            autoNamed = false,   // 用户改名后不再自动覆盖
                        ))
                        persist()
                    }
                    renaming = null
                }) { Text("保存") }
            },
            dismissButton = { TextButton(onClick = { renaming = null }) { Text("取消") } },
        )
    }

    deleting?.let { s ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text("删除充电桩") },
            text = { Text("确定删除「${s.name}」吗？") },
            confirmButton = {
                TextButton(onClick = {
                    val i = stations.indexOfFirst { it.station.id == s.id }
                    if (i >= 0) {
                        stations.removeAt(i)
                        persist()
                    }
                    deleting = null
                }) { Text("删除", color = Color(0xFFCC3322)) }
            },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text("取消") } },
        )
    }

    // 地图界面上的"用地图App打开"才会弹出选择手机地图 App 的弹窗
    openInApp?.let { s ->
        MapPickerDialog(
            s, sourceNote = s.gid?.let { fixes[it] }?.let { "位置来自现场记录：${it.topText}" },
            onDismiss = { openInApp = null })
    }
}

// ---------- 桩卡片 ----------
/** 这台桩到 [fix] 的直线距离(米)。平台没有登记它的位置时返回 null */
internal fun stationDistance(s: Station, fix: Fix): Double? {
    val lat = s.lat ?: return null
    val lng = s.lng ?: return null
    return Geo.distanceMeters(fix.pos, LatLon(lat, lng))
}

/**
 * 首页列表的显示顺序, 元素是场地的 id。默认是保存时的顺序; 按距离排序时近的在前,
 * 没有登记位置的桩排在最后(它们之间保持原来的先后: sortedWith 不交换比较结果相同的两项)。
 * [list] 里每台桩的坐标应当已经是"有现场记录就用记录的位置"
 */
private fun homeOrderOf(list: List<Station>, sort: SortMode, fix: Fix?): List<Long> {
    if (sort != SortMode.BY_DISTANCE || fix == null) return list.map { it.id }
    return list.map { it.id to stationDistance(it, fix) }
        .sortedWith(compareBy<Pair<Long, Double?>> { it.second ?: Double.MAX_VALUE })
        .map { it.first }
}

@Composable
fun StationCard(
    st: StationUiState,
    refresh: () -> Unit,
    onRename: () -> Unit,
    onDelete: () -> Unit,
    onLocate: () -> Unit,
    locating: Boolean,
    distance: String? = null,     // 选了"按距离排序"之后才有: "距离 320 米", 或者没有坐标的原因
    fixNote: String? = null,      // 有现场记录时: "位置来自现场记录（张三、李四）"
    onRecord: (() -> Unit)? = null,   // 菜单里"记录这台桩的位置"; 没有编号的桩传 null, 不显示这一项
) {
    var menu by remember { mutableStateOf(false) }
    Card(
        Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = Color.White),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
    ) {
        Column(Modifier.padding(14.dp)) {
            // 标题行：场地名占用按钮之外的全部宽度，名称最多两行，三个按钮贴在卡片最右边。
            // (原来写的是 weight(1f, fill = false): 名称只占文字那么宽, 按钮紧跟着文字, 名称短时挤在左边。2026-11-26 用户指出后改掉)
            // "空闲 N/M"原来与名称同行，名称只能分到半行宽，两行仅显示约 9 个字，
            // 多个场地名前缀相同时无法区分(2026-11-23 用户截图)，所以空闲概况移到名称下方单独一行。
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    st.station.name,
                    Modifier.weight(1f),
                    fontSize = 16.sp, fontWeight = FontWeight.Bold,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
                if (st.loading) {
                    CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(6.dp))
                }
                // 位置按钮: 取位置期间原位显示转圈
                if (locating) {
                    CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(6.dp))
                } else {
                    IconButton(onClick = onLocate, Modifier.size(28.dp)) {
                        Icon(Icons.Filled.LocationOn, contentDescription = "查看位置",
                            tint = Color(0xFF5B6B7F))
                    }
                }
                Box {
                    IconButton(onClick = { menu = true }, Modifier.size(28.dp)) {
                        Icon(Icons.Filled.MoreVert, contentDescription = "更多",
                            tint = Color.Gray)
                    }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        DropdownMenuItem(text = { Text("重命名") }, leadingIcon = {
                            Icon(Icons.Filled.Edit, null) }, onClick = { menu = false; onRename() })
                        if (onRecord != null) {
                            DropdownMenuItem(text = { Text("记录这台桩的位置") }, leadingIcon = {
                                Icon(Icons.Filled.Create, null) }, onClick = { menu = false; onRecord() })
                        }
                        DropdownMenuItem(text = { Text("删除", color = Color(0xFFCC3322)) },
                            leadingIcon = { Icon(Icons.Filled.Delete, null, tint = Color(0xFFCC3322)) },
                            onClick = { menu = false; onDelete() })
                    }
                }
                IconButton(onClick = refresh, Modifier.size(32.dp)) {
                    Icon(Icons.Filled.Refresh, contentDescription = "刷新", tint = Color(0xFF00A870))
                }
            }
            // 空闲概况：名称下方单独一行。选了"按距离排序"时, 同一行右边写上到这台桩的距离
            val snap = st.snapshot
            if (snap != null || distance != null) {
                Spacer(Modifier.height(8.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (snap != null) {
                        Surface(color = if (st.freeCount > 0) FreeBg else IdleBg,
                            shape = RoundedCornerShape(10.dp)) {
                            Text(
                                if (st.freeCount > 0) "空闲 ${st.freeCount}/${st.totalCount}"
                                else "已满 ${st.totalCount}",
                                color = if (st.freeCount > 0) FreeFg else IdleFg,
                                fontSize = 12.sp, fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                            )
                        }
                    }
                    if (distance != null) {
                        Spacer(Modifier.width(10.dp))
                        Text(distance, fontSize = 13.sp, color = Color(0xFF5B6B7F))
                    }
                }
            }
            // 有现场记录时写明是谁提供的
            fixNote?.let {
                Spacer(Modifier.height(6.dp))
                Text(it, fontSize = 12.sp, color = FreeFg)
            }
            Spacer(Modifier.height(10.dp))
            // 插口网格
            val channels = st.snapshot?.channels
            if (channels == null) {
                Text(
                    st.error ?: st.retrying ?: "点右上角刷新查看当前状态…",
                    fontSize = 13.sp,
                    color = when {
                        st.error != null -> Color(0xFFCC3322)
                        st.retrying != null -> BusyFg
                        else -> Color.Gray
                    },
                    modifier = Modifier.padding(vertical = 16.dp),
                )
            } else {
                channels.chunked(5).forEach { row ->
                    Row(
                        Modifier.fillMaxWidth().padding(vertical = 3.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        row.forEach { ch -> ChannelChip(ch, Modifier.weight(1f)) }
                        repeat(5 - row.size) { Spacer(Modifier.weight(1f)) }
                    }
                }
                // 这一台以前查到过数据、这一次刷新正在按规则重试: 上面显示的是上一次的结果, 这里写明第几次、原因
                st.retrying?.let {
                    Text(it, fontSize = 12.sp, color = BusyFg, modifier = Modifier.padding(top = 6.dp))
                }
                // 这一台以前查到过数据、最近一次刷新失败了: 上面显示的是上一次的结果, 这里写明原因。
                // 不写的话卡片看上去和正常时一样, 只有"更新于"的时间是旧的(2026-11-24 模拟器实测)
                st.error?.let {
                    Text(
                        "刷新失败：$it（显示的是上一次的结果）",
                        fontSize = 12.sp, color = Color(0xFFCC3322),
                        modifier = Modifier.padding(top = 6.dp),
                    )
                }
            }
            // 底部：更新时间
            st.updatedAt?.let {
                Text(
                    "更新于 ${SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(it))}",
                    fontSize = 11.sp, color = Color(0xFFB0B6BF),
                    modifier = Modifier.padding(top = 8.dp),
                )
            }
        }
    }
}

// ---------- 在地图中查看位置 ----------
/** 平台登记的坐标是 GCJ-02, 三家地图都按 GCJ-02 接收(高德 dev=0, 百度 coord_type=gcj02, 腾讯默认) */
@Composable
/** [sourceNote] 是"位置来自现场记录：…"这一句; 有它时显示它, 否则显示平台登记的地址 */
fun MapPickerDialog(station: Station, sourceNote: String? = null, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val lat = station.lat ?: return
    val lng = station.lng ?: return
    val title = station.name
    val address = sourceNote ?: station.address ?: ""
    val e = { s: String -> Uri.encode(s) }
    // 只列出手机上已安装的地图 App; 能否查到安装情况取决于 Manifest 里 <queries> 的声明
    val apps = listOf(
        Triple(
            "高德地图", "com.autonavi.minimap",
            "androidamap://viewMap?sourceApplication=${e("充电桩速查")}&poiname=${e(title)}&lat=$lat&lon=$lng&dev=0",
        ),
        Triple(
            "百度地图", "com.baidu.BaiduMap",
            "baidumap://map/marker?location=$lat,$lng&title=${e(title)}&content=${e(address)}" +
                "&coord_type=gcj02&src=com.jumpwang.evcharge",
        ),
        Triple(
            "腾讯地图", "com.tencent.map",
            "qqmap://mapMarker?marker=coord:$lat,$lng;title=${e(title)}&referer=${e("充电桩速查")}",
        ),
    ).filter { context.packageManager.getLaunchIntentForPackage(it.second) != null }
    val geo = "geo:$lat,$lng?q=$lat,$lng(${e(title)})"

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("在地图中查看") },
        text = {
            Column {
                Text(title, fontWeight = FontWeight.Bold)
                if (address.isNotEmpty()) {
                    Text(address, fontSize = 13.sp, color = Color.Gray)
                }
                Spacer(Modifier.height(6.dp))
                apps.forEach { (label, pkg, uri) ->
                    TextButton(onClick = { openMap(context, pkg, uri); onDismiss() }) { Text(label) }
                }
                TextButton(onClick = { openMap(context, null, geo); onDismiss() }) { Text("其他地图应用") }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } },
    )
}

/** 用指定的地图 App 打开; pkg 为 null 时交给系统选择能处理该链接的应用 */
private fun openMap(context: Context, pkg: String?, uri: String) {
    try {
        val i = Intent(Intent.ACTION_VIEW, Uri.parse(uri))
        if (pkg != null) i.setPackage(pkg)
        context.startActivity(i)
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(context, "没有能打开地图的应用", Toast.LENGTH_SHORT).show()
    }
}

// ---------- 插口格子 ----------
@Composable
fun ChannelChip(ch: Channel, modifier: Modifier = Modifier) {
    val (bg, fg) = when (ch.status) {
        "I" -> FreeBg to FreeFg
        "C" -> BusyBg to BusyFg
        "E", "P" -> StartBg to StartFg
        "O", "D" -> IdleBg to IdleFg
        else -> IdleBg to IdleFg
    }
    Column(
        modifier
            .background(bg, RoundedCornerShape(8.dp))
            .padding(vertical = 8.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text("${ch.no}号", fontSize = 13.sp, fontWeight = FontWeight.Bold, color = fg)
        Text(ch.statusCn, fontSize = 11.sp, color = fg)
        Text(
            if (ch.status == "C" && ch.startChargeTime != null) {
                val mins = (System.currentTimeMillis() - ch.startChargeTime) / 60000
                if (mins >= 60) "${mins / 60}时${mins % 60}分" else "${mins}分"
            } else "",
            fontSize = 10.sp, color = fg.copy(alpha = 0.8f),
        )
    }
}

// ---------- 设置弹窗 ----------
/** 安装的这个 App 的版本号; 读不出来时返回空串 */
private fun versionName(context: Context): String =
    try { context.packageManager.getPackageInfo(context.packageName, 0).versionName ?: "" }
    catch (e: Exception) { "" }

/** 设置弹窗。[onOpenUpdate] 用户点了"更新到某个版本"时调用(关掉这个弹窗, 打开更新页面); [onSave] 保存或关闭时调用 */
@Composable
fun SettingsDialog(store: Store, onOpenUpdate: () -> Unit, onSave: () -> Unit) {
    val context = LocalContext.current
    var relay by remember { mutableStateOf(store.relayUrl) }
    var qrMsg by remember { mutableStateOf<String?>(null) }
    // App 更新: 检查的结果和下载的进度都在 Updater 里(启动时自动查过一次)
    val updateCheck by Updater.check.collectAsState()
    val updateJob by Updater.job.collectAsState()

    val qrLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.PickVisualMedia()
    ) { uri: Uri? ->
        if (uri != null) {
            Thread {
                val raw = try {
                    QrDecode.decodeRaw(uri) { u ->
                        runCatching { context.contentResolver.openInputStream(u) }.getOrNull()
                    }
                } catch (e: Exception) { null }
                // 二维码里是一行服务器地址(含密钥): 填进地址栏, 点"保存"才生效。给朋友配置时不用手敲那一长串。
                // 1.3.0 起手机上不再有令牌, 旧格式的"令牌二维码"不再识别
                val url = raw?.trim()?.takeIf { it.startsWith("http://") || it.startsWith("https://") }
                if (url != null) {
                    relay = url
                    qrMsg = "✓ 已识别服务器地址，点“保存”生效"
                } else {
                    qrMsg = "没有识别到服务器地址"
                }
            }.start()
        }
    }

    AlertDialog(
        onDismissRequest = {},
        title = { Text("设置") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                OutlinedTextField(
                    value = relay, onValueChange = { relay = it },
                    label = { Text("服务器地址") },
                    singleLine = true,
                )
                Text(
                    "查桩的状态、取位置和现场记录都要经过这台服务器",
                    fontSize = 12.sp, color = Color(0xFF8A919F),
                )
                TextButton(onClick = {
                    qrLauncher.launch(PickVisualMediaRequest(
                        ActivityResultContracts.PickVisualMedia.ImageOnly))
                }) { Text("从二维码图片填写", fontSize = 13.sp) }
                qrMsg?.let {
                    Text(it, fontSize = 13.sp,
                        color = if (it.startsWith("✓")) FreeFg else Color(0xFFCC3322))
                }
                Spacer(Modifier.height(14.dp))
                // App 更新: 这里可以手动检查; 每次打开 App 时也会自动查一次(用的是已经保存的地址)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("更新", Modifier.weight(1f), fontSize = 15.sp, fontWeight = FontWeight.Bold)
                    TextButton(
                        onClick = { Updater.check(context, store.relayUrl, manual = true) },
                        enabled = store.relayUrl.isNotEmpty() && updateCheck !is CheckState.Running,
                    ) { Text("检查更新", fontSize = 13.sp) }
                }
                Text(
                    updateStatusText(updateCheck, updateJob, store.relayUrl.isNotEmpty()),
                    fontSize = 13.sp,
                    color = if (updateCheck is CheckState.Failed) Color(0xFFCC3322) else Color(0xFF5B6B7F),
                )
                val newRelease = updateJob.release ?: (updateCheck as? CheckState.Found)?.release
                if (newRelease != null) {
                    TextButton(onClick = onOpenUpdate) { Text("更新到 ${newRelease.versionName}", fontSize = 13.sp) }
                }
                Text(
                    "每次打开 App 时会自动向服务器查询一次有没有新版本。查询只取版本号，不发送手机上的信息。",
                    fontSize = 12.sp, color = Color(0xFF8A919F),
                )
                Spacer(Modifier.height(10.dp))
                val version = versionName(context)
                if (version.isNotEmpty()) {
                    Text("充电桩速查 版本 $version", fontSize = 12.sp, color = Color(0xFF8A919F))
                }
            }
        },
        confirmButton = { TextButton(onClick = {
            store.relayUrl = relay.trim()
            onSave()
        }) { Text("保存") } },
        dismissButton = { TextButton(onClick = onSave) { Text("关闭") } },
    )
}

// ---------- 添加桩弹窗 ----------
@Composable
fun AddStationDialog(store: Store, onDone: (QrCode) -> Unit, onDismiss: () -> Unit) {
    val context = LocalContext.current
    var qr by remember { mutableStateOf<QrCode?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var info by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }

    fun afterDecode(q: QrCode?) {
        qr = q
        error = null
        info = null
        if (q == null) {
            error = "不是充电桩二维码（或没识别出来），请选择充电桩面板二维码的照片"
            return
        }
        val dup = store.loadStations().find { it.qrDevice == q.code && it.qrType == q.type }
        if (dup != null) {
            info = "这台充电桩已经加过了：「${dup.name}」"
        }
    }

    val launcher = rememberLauncherForActivityResult(
        ActivityResultContracts.PickVisualMedia()
    ) { uri: Uri? ->
        if (uri != null) {
            busy = true
            Thread {
                val q = try {
                    QrDecode.decodeQr(uri) { u ->
                        runCatching { context.contentResolver.openInputStream(u) }.getOrNull()
                    }
                } catch (e: Exception) { null }
                afterDecode(q)
                busy = false
            }.start()
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("添加充电桩") },
        text = {
            Column {
                TextButton(onClick = {
                    launcher.launch(PickVisualMediaRequest(
                        ActivityResultContracts.PickVisualMedia.ImageOnly))
                }) { Text("📷 从相册选择二维码照片") }
                if (busy) { Spacer(Modifier.height(6.dp)); CircularProgressIndicator(Modifier.size(20.dp)) }
                qr?.let {
                    Spacer(Modifier.height(6.dp))
                    Text(if (it.type == QrCode.TYPE_CHANNEL) "识别成功：插口码 ${it.code}（对应一台充电桩）" else "识别成功：设备码 ${it.code}",
                         color = FreeFg, fontWeight = FontWeight.Bold)
                }
                info?.let {
                    Spacer(Modifier.height(6.dp))
                    Text(it, color = Color(0xFFE8720C), fontSize = 13.sp)
                }
                error?.let {
                    Spacer(Modifier.height(6.dp))
                    Text(it, color = Color(0xFFCC3322), fontSize = 13.sp)
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = {
                    val q = qr ?: return@TextButton
                    if (store.relayUrl.isEmpty()) {            // 没填地址: 单独提示, 不混进下面"没能通过平台核实"那句里
                        error = "还没有填服务器地址，请先点右上角的“设置”填写"
                        return@TextButton
                    }
                    busy = true
                    error = null
                    Thread {
                        try {
                            kotlinx.coroutines.runBlocking {
                                Api.deviceByQr(store.relayUrl, q.code, q.type)  // 经服务器向平台核实: 这个码对应的充电桩真实存在
                            }
                            onDone(q)
                        } catch (e: Exception) {
                            error = if (e is TokenExpiredException) "服务器上的令牌已过期，请稍后再添加"
                            else "没能通过平台核实这个码（${e.message}）"
                            busy = false
                        }
                    }.start()
                },
                enabled = qr != null && info == null && !busy,
            ) { Text("添加") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } },
    )
}
