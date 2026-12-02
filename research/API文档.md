# 车充安充电桩平台 API 逆向文档

> 2026-11-19 通过解密微信小程序包(wxapkg) + 进程内存分析获得，已实测验证。

## 基础信息

- API基地址: 小程序 58 号版本(2026-11-28)起是 `https://cdamini.99cda.com/cda-mini-program/`；此前是 `https://mini.99cda.com/cda-mini-program/`
  - 两个域名背后是同一套接口、同一套令牌(2026-11-30 实测: 在新域名换到的令牌经旧域名查询返回 `code=00`)。旧域名什么时候停掉不知道
  - 地址会变。服务器端把它写在 `/opt/evcharge/platform.json` 一处，所有脚本运行时读它；续期截不到令牌时会自动读最新小程序包里的地址并更新它(见契约文档第二十二节)
  - 小程序包里的位置: `globalData.serverUrl`，形如 `serverUrl:"https://…/cda-mini-program/"`，整个包里只出现一次
- 运营商: 车充安（北京充电安科技）99cda.com，客服 400-679-7099
- 本校运营商ID: `100664`（车充安自营平台）
- 二维码格式: `http://wx.99cda.com/cda-wx/wb.do?w=gh_9221e49e6f4a&q=<16位设备号>`
  - `w` = 公众号原始ID（wxecf1092ada6e3515）
  - `q` = 设备号（如 0400000000013703）
  - **`c=<16位插口号>`** = 单个插口的码，桩上每个插口贴一个（2026-12-02 实测）。小程序包里 `parseWbDoParams`：`q` → `qrCodeType=device`，
    `c` → `qrCodeType=channel`，都调 `getChargingBikeByQrCode.do`，回答里都有 `GID`、`operatorId`（插口码还带 `channelNo`）。
    按 `device` 去查插口码，平台回 400"设备未注册"。App 和令牌服务的代理接口 2026-12-02 时只认 `q=`。
  - 扫码流程: wb.do → 微信OAuth静默授权 → H5(chargingBike.do) → 拉起小程序

## 鉴权

所有请求:
- Header: `authorization: <令牌>`, `Content-Type: application/x-www-form-urlencoded`
- Body公共参数: `openId=<用户openid>` (+`operatorId`、`timestamp`视接口)

令牌来源（无法绕过微信）:
1. 小程序启动时 `wx.login()` → code → `userAuthorization.do` → 返回 `{openId, authorization}`
2. **openId 与 authorization 成对校验**，必须一起使用
3. **服务器端令牌硬性有效期 = 30分钟**（2026-11-19实测: 持续轮询下+28分钟存活、+30分钟死亡；
   客户端的"15天缓存"只是乐观缓存，到期小程序自己静默重登）
4. 令牌形如 16字节base64（22 位加结尾的两个等号），登录响应JSON中`=`会被转义为
   `\u003d`，且authorization关键字可能被二进制字节切断——提取时按
   "base64+\u003d指纹"和"authorization+近距base64"两种特征抓取（见token_server.py）
5. 提取方法: 电脑微信打开小程序后，扫描 WeChatAppEx.exe 进程内存（research/token_server.py，
   已实现全自动: 杀旧实例→generateScheme.do生成启动链接→拉起小程序→前台保活→内存扫描→验证）
   → **2026-11-23 起已弃用**。令牌改由服务器拦截小程序的换令牌响应(userAuthorization.do)获得，
   见《事故复盘与机制契约.md》第十节。PC 推送器已停用。
6. `generateScheme.do`（wx.99cda.com/cda-wx）免会话可用，是自动拉起小程序的关键

令牌对的形状(2026-11-19 实测的样例早已过期, 这里不写真实值):
- openId: `o` 开头共 28 位
- authorization: 16 字节的 base64, 22 位加结尾的两个等号

## 已验证接口

### 1. 设备号 → GID
```
POST getChargingBikeByQrCode.do
openId=...&qrCodeType=device&qrCode=0400000000013703
→ {"code":"00","data":{"GID":"FFFF000102078890","deviceModel":"dpc","operatorId":"100664",...}}
```

### 2. 全部插口实时状态 ★核心接口
```
POST chargingBike.do
openId=...&operatorId=100664&timestamp=<ms>&GID=FFFF000102078890
→ {"code":"00","data":{
    "siteName":"默认场地","deviceName":"...",
    "channelMap":{"1":{"channelStatus":"C","chargedTime":33.6,"startChargeTime":1795061094175,...},...},
    "rateList":[...],"balance":...}}
```
channelStatus: I=空闲 C=充电中 O=已完成 D=未启用 E/P=启动(中)

### 3. 单通道状态
```
POST getChannelStatus.do
openId=...&GID=...&channelNo=1
→ {"code":"00","data":{"channelStatus":"C","chargedTime":...,"startChargeTime":...,...}}
```

### 4. 设备位置 ★（2026-11-23 实测）
```
POST getNearDevice.do
openId=...&operatorId=100664&timestamp=<ms>&latitudeAndLongitude=<经度>,<纬度>&distance=<米>&offSet=0&pageSize=500
→ {"code":"00","data":{"deviceList":[{"GID":"FFFF...","deviceName":"...","address":"...",
     "lat":39.955513,"lng":116.318756,"distance":128.0,"allChannel":10,"freeChannel":9,
     "deviceStatus":"...","operatorId":100664,"defaultFlag":1}, ...]}}
```
- **`latitudeAndLongitude` 实际是 `"经度,纬度"`**，与参数名、以及小程序代码里的写法(纬度在前)都相反。
  按"纬度,经度"传，接口对北京返回空(2026-11-23 对照实验确认)。
- 只能按"中心点+半径"查，不能按 GID 单查；跨运营商返回，operatorId 不起过滤作用。
- **很慢**，处理时间与返回条数成正比(服务器直连平台测)：100 条 3.5s、500 条 18s、
  1867 条 52s、5000 条网关 504。所以不要从手机端直接拉全表。
- 坐标是 GCJ-02。2026-11-24 补充核实(做"按距离排序"时): 小程序用 `wx.getLocation({type:"gcj02"})` 取位置并和设备坐标画在同一张地图上, 用 `wx.openLocation` 打开设备坐标; 8 台名称带建筑的设备与 OpenStreetMap 上的同名建筑比较, 按 GCJ-02 理解近(195~536 米), 按 WGS-84 理解远(462~1030 米)。安卓系统给的位置是 WGS-84, 在北京与 GCJ-02 相差约 140 米(南北)、520 米(东西), App 先换算再算距离。
- **坐标本身不准**(2026-11-25 用户到现场查看后核实): 学校的 52 台里, 23 台的坐标在魏公村路以南(不在理工校园里),
  其中 18 台落在北京外国语大学内; 名称能对上 OpenStreetMap 建筑的 14 台, 坐标离那栋楼 84~485 米。
  **平台只有这一套坐标**: `getNearDevice.do` 每台只有 lat、lng 两个位置字段, 其它接口
  (`getNearbySite.do`、`getDeviceAndChannelsBySite.do`、`getChargingBikeByQrCode.do`) 都没有设备的第二套坐标。
  OpenStreetMap、百度地图、高德地图、腾讯地图的地点库里都没有这些桩(高德以学校为中心 1 公里内的 20 处充电地点全在校外;
  百度、高德只有校园外的电动汽车充电站; 百度全北京名字带"车充安"的地点只有 2 处, 都不在理工)。车充安官网也没有公开的站点地图。
  `address` 是按这个坐标反查出来的高德格式地址, 坐标错了它跟着错。
  2026-11-26 把这些坐标原样输进高德核对过: 52 台里只有 3 台离高德上同名的楼不到 100 米, 18 台的坐标落在北京外国语大学里,
  27 台明显不对(做法和数据见《事故复盘与机制契约.md》第十七节"直接用高德核对平台的坐标")。
  `distance` 字段和 App 的"按距离排序"都是按这个登记坐标算的。详见《事故复盘与机制契约.md》第十七节。
- 以学校中心 10km 计共 1867 台，全部有坐标。
- 场地级坐标：`getNearbySite.do`(参数相同) → `data.sites[]`：
  siteNo / siteName / siteCoordinate("经度,纬度") / siteLocation / distance / acChargeNum / dcChargeNum / idleNum / sitePhoto1~3 等。
  场地是汽车充电站: 学校周边 1.5 公里 7 处, 学校的 52 台不在任何场地下(名字叫"北京理工大学"的那处充电桩数量为 0,
  用它的 siteNo 查设备返回 400"场地信息不存在")。
- `getDeviceAndChannelsBySite.do`(siteNo) → `data.xfDeviceList[]`: 场地内设备的资料(deviceNo、registerTime、
  firmwareVersion、operatorName、lastHeartTime 等), 没有经纬度。
- App 点位置按钮时用服务器上的整表：令牌服务提供 `GET /devices?key=&gids=G1,G2`，只返回指定 GID 的
  lat/lng/address/name（约 1KB）。不带 gids 时返回整张表（388KB）。服务器 `evcharge-devices.timer`
  每 2 小时拉一次全表，存 `/opt/mitm/data/devices.json`。App 把列表里所有还缺坐标的桩的 GID 放进一次请求，
  取到后存进桩记录，之后不再联网。
  位置表拉取脚本每一页请求前会重新读令牌：平台发出新令牌时上一个令牌立即作废（2026-11-24 复盘确认）。
- App 内的离线地图用的是高德瓦片，也是 GCJ-02，所以这些坐标在地图上直接标注、不做坐标转换
  （地图的机制和验证记录见 `事故复盘与机制契约.md` 第十一节）。

**2026-11-24 补充（做"全校充电桩"页时实测）**
- 小范围查询很快，App 的全校页直接用这个接口取概况：中心 `116.316,39.960`、半径 1500 米 → 83 台、28KB、
  2.7~3.8 秒（服务器上和普通网络各测过多次），返回里包含其他运营商和周边小区的设备，由 App 按自己的名单筛选。
- 学校的桩共 52 台（名称含"理工"、坐标在校园范围内、运营商 100664），分布在 31 个不同的坐标点上。
  52 台全部属于运营商 100664。
- **接口不返回所有设备**：例如 FFFF000102075629（光电院教学楼北侧）不在返回里。原因未知。
- **没有设备号字段**。附近设备、单台状态两个接口都只有 GID，设备号只存在于桩上的二维码里。
- `operatorId` 是数字（如 `100664`），不是字符串；按文本比较前要先转成文本。
- `deviceName` 可能带首尾空格，可能含运营商的备注（"（烧了）""（注：设备以拆）""脱机"）。
- **离线的设备没有 `allChannel`、`freeChannel`**（`deviceStatus` 为"离线"）。
- **`freeChannel` 是实时的**：下午对学校的 52 台连续查询，相隔约 7 秒的两次查询之间有 0~4 台的空闲数发生变化，
  也有设备在两次查询之间变成离线。所以两次查询的空闲数对不上，先看两次查询隔了多久。
- `deviceStatus` 为"离线"的设备，用 `chargingBike.do` 查会返回 400 "设备处于离线状态!"。
  另有一台 `deviceStatus` 为"在线"的设备返回 400 "该设备不支持计量模式"（`data` 里带着 `channelMap`）。
- `chargingBike.do` 成功时 `data` 的字段：GID、balance、channelMap、chargeOption、chargeType、companyName、
  deviceModel、deviceName、payType、rateList、serviceTelphone、siteName（值都是"默认场地"）、unitAmount 等。

### 5. 其他可用
- `getOperatorInfo.do` (operatorId=100664) → 运营商信息
- `getDeviceAndChannelsBySite.do` (siteNo=...) → 场地设备+通道
- `userMainPage.do` (openId) → 当前用户信息与登录的运营商；带 wechatNo 时对已注册用户也返回 400 "用户未注册"
- 完整接口清单见 `mp/wx4585a754e4a51df5/` 反编译源码（约70个.do）

## 自己搭的令牌服务给 App 的接口（不是充电平台的）
地址在 App 的设置里填，形如 `http://主机:端口/?key=密钥`。每个来源地址每分钟最多 60 个请求，所有接口共用。
从 2026-11-30 起服务支持保持连接（HTTP/1.1，空闲 65 秒后由服务器关掉），同一个服务器的几个请求可以走同一条连接。

| 接口 | 作用 |
|---|---|
| `GET /token?key=` | 返回服务器上最新的平台令牌 `{ok, openId, authorization, time}`。给 1.2.x 及更早的 App 用；1.3.0 起 App 不再取令牌 |
| `GET /devices?key=&gids=G1,G2` | 返回这几台桩在平台登记的位置（来自服务器每 2 小时拉一次的位置表） |
| `POST /fix?key=` | 上传一条现场记录：请求体 `{gid, lat, lng, acc, name}`（桩编号、纬度、经度、精度米、名字可以不填，坐标是 GCJ-02）。返回这台桩分组后的结果 |
| `GET /fixes?key=` | 返回每台桩分组后的位置 `{ok, fixes: {桩编号: {n, lat, lng, names, second, others, farM, updated}}}` |
| `GET /app/latest?key=` | 返回 App 最新发布的版本 `{ok, release: {versionCode, versionName, size, sha256, notes, published, signer, file}}`；还没发布过时 `release` 为 null |
| `GET /app/apk?key=` | 返回最新发布的安装包(约 18 MB)，支持 `Range` 断点续传(206；起点超出文件回 416) |
| `POST /platform/chargingBike.do?key=` | App 查单桩实时状态：请求体 `operatorId=…&GID=…`。服务器用自己的令牌去问平台，把平台的回答转回来 |
| `POST /platform/getChargingBikeByQrCode.do?key=` | App 扫码查设备：请求体 `qrCodeType=device&qrCode=<16 位设备号>`，或者 `qrCodeType=channel&qrCode=<16 位插口号>`（2026-12-02 起；桩上每个插口贴的二维码是后一种）。两种都回它所属的设备 |
| `POST /platform/getNearDevice.do?key=` | App 取全校页概况：请求体 `gids=<设备编号,逗号分开>`（最多 300 个）。只返回这些设备；名单上有而平台的"附近设备"没有返回的，由服务器按编号补查并进来（2026-12-02 起，带 `byId: true`） |
| `GET /platform/stats?key=` | 代理接口的计数 `{ok, stats: {接口名: 次数, platform_calls, errors, byid_calls, byid_failed}}`，不含来源地址 |
| `GET /piles?key=` | 返回全校充电桩的名单 `{ok, version, count, piles: [{gid, name, lat, lng, address}]}`（1.3.1 起的 App 用，名单在服务器上维护） |

全校名单接口（2026-12-02 起部署，1.3.1 的 App 用）的规则：
- 名单文件是 `/opt/evcharge/school_piles.json`，仓库里的正本是 `research/school_piles.json`，用 `mitm/publish_piles.py` 发布（替换文件，不用重启服务）。
- `version` 是名单文件内容的 SHA-256。请求带 `If-None-Match: "<version>"` 而名单没有变时回 304（没有正文）。
- 文件不存在、读不出来或核对不过时回 503，`msg` 里写明原因，不拿旧名单顶替。403 密钥不对；计入限速；不逐条记日志。
- 名单的规则（`mitm/piles_rules.py`，服务、发布工具、自检共用这一份）：UTF-8 的 JSON 数组，1–300 项，按名称排序；
  每项恰好五个字段 `gid`（16 位大写十六进制，不重复）、`name`（非空、无首尾空格、最多 60 字）、`lat`、`lng`（数字，且在校园范围内：
  纬度 39.9535–39.9668、经度 116.3080–116.3240）、`address`（可为空，最多 200 字）。
- 平台的"附近设备"查询不返回学校所有的桩，名单不能靠它自动生成（契约文档第二十六节）。

代理接口（2026-11-30 起部署，1.3.0 的 App 用）的规则：
- 只开放上面三个只读接口。App 只带业务字段；`openId`、`timestamp` 由服务器填，令牌不经过 App。
- 应答 `{ok: true, tokenAge, cached, platform}`。只要平台给了回答就是 HTTP 200，平台的 `code` 原样放在 `platform` 里。
  `cached` 只在概况接口上有值：这次用的平台回答是几秒前取的（刚取的是 0.0）。
- 错误：400 字段不合格（`msg` 里写哪一个）；403 密钥不对；404 没有这个接口；413 请求体超过 4 KB；
  503 服务器读不到平台的接口地址，或者还没有令牌；502 没问成平台（原因在 `msg` 里，服务器已经立刻重试过一次）。
- 服务器向平台问的时候：没问成立刻用同一个令牌再问一次；平台回 `02` 而这期间令牌换了，用新令牌再问一次。各最多一次。
- 全校页概况：服务器向平台查"学校中心 1.5 公里内"，再只留下 `gids` 里的设备。平台的原样回答最多留 10 秒，期间所有人共用。
  实测从外面问：第一次 3.5–3.9 秒（平台那个接口慢），10 秒内再问 45 毫秒；单桩实时状态 0.45–0.65 秒。
- **概况补查**（2026-12-02 起，`mitm/patch_token_store_byid.py`）：平台的"附近设备"按设备登记的坐标筛选，坐标登记错了或没登记的设备不在回答里。
  每次概况向平台重新问的时候，服务器对"名单上有、回答里没有"的编号逐台调单桩状态接口（同时问），换算成和附近设备一样的几项并进回答：
  `GID`、`deviceName`、`allChannel`、`freeChannel`、`deviceStatus`，另带 `byId: true`。空闲数只数状态是 `I`（空闲）的插口
  （2026-12-02 用 47 台在线的设备和平台自己的 `freeChannel` 逐台对过）；平台说"设备处于离线状态"的记为离线、没有插口数；
  别的回答和没问成的这一次不并进去（只计数 `byid_failed`），不拿旧的数字顶替。只返回汇总数，平台回答里的插口明细和用户编号不转给 App。
  单桩状态接口要带运营商编号，固定用 100664；一次最多补查 20 台；名单读不出来时不补查。补查的结果和附近的回答一起缓存 10 秒。
  实测从外面问：56 台（其中补查 4 台）第一次 3.4–4.3 秒，10 秒内再问 51–135 毫秒。
- 扫码查设备的 `qrCodeType` 只认小写的 `device`、`channel`，别的回 400。
- 日志脱敏（2026-12-02 起，`mitm/patch_token_store_logmask.py`）：逐条记日志的接口，请求行里任何位置的 `key=` 后面的值都换成 `***`；
  之前只处理密钥在第一个参数位置的请求。
- 代理接口不逐条记日志，只计数。平台的接口地址从 `/opt/evcharge/platform.json` 现读（见契约文档第二十二节）。

`/fix` 的检查和分组规则、存储、维护工具见《事故复盘与机制契约.md》第十八节。
`/app` 两个接口的内容、发布和撤掉的命令见第十九节。
平台自己的接口里设备的坐标只有 `getNearDevice.do` 返回的那一套（见上面"设备位置"一节），这些接口不改变它：
有现场记录的桩由 App 改用记录的位置。

## 本校已验证设备

| 设备号 | GID | 位置 (纬度, 经度, GCJ-02) |
|---|---|---|
| 0400000000011639 | FFFF000102108484 | 39.955753, 116.309910 理工大学研究生2号公寓楼北侧西部设备二 |
| 0400000000013985 | FFFF000102079310 | 39.959774, 116.319280 理工大学求是楼南侧 |
| 0400000000013707 | FFFF000102075629 | 不在平台的位置表里 |
| 0400000000013703 | FFFF000102078890 | 39.955513, 116.318756 理工大学信息科学实验楼南侧 |

## 错误码

- `00` = 成功
- `02` = 用户令牌校验失败（令牌过期/不配对）
- `400` = 业务拒绝，原因看 msg。实测见过：缺参数；"用户不存在或已注销"（账号未在平台注册）；
  "用户未注册，请用微信扫一扫扫码注册"（userMainPage.do 带 wechatNo）；"附近没有充电设备"
- `500` = 系统异常（如code换openid失败）

## 相关文件

- `decode_qr.py` - 充电桩照片二维码解码
- `wxapkg_tool.py` - PC小程序包解密解密工具（AES-256-CBC + wxid[-2]单字节XOR）
- `verify_core.py` - API验证脚本
- `mp/wx4585a754e4a51df5/` - 小程序反编译产物（appid: wx4585a754e4a51df5）
- `mitm/diag_user.py` - 查某个微信在平台的注册/登录状态（在服务器上运行，用最近捕获的令牌）
- `mitm/diag_location.py` - 拉取学校周边设备位置表并核对指定 GID（在服务器上运行）
- `mitm/fetch_devices.py` - 服务器定时任务用的位置表拉取脚本（每页请求前重读令牌）
- `mitm/selftest_fetch_devices.py` - 拉取脚本的本地回归（模拟平台，不联网）
- `mitm/patch_token_store.py`、`mitm/patch_token_store_gids.py`、`mitm/patch_token_store_fixes.py` - 给服务器上的令牌服务就地加接口（/devices、按编号过滤、/fix 与 /fixes）
- `mitm/selftest_token_store.py` - 令牌服务的本地回归（十个补丁 + 接口行为，324 项；`--without-proxy` 是不打、不测代理接口、名单接口和补查的模式，205 项）
- `mitm/fixes_tool.py` - 在服务器上列出、删除现场记录的桩位置
- `mitm/deploy_fixes.sh` - 部署 /fix 与 /fixes（不带参数只核对，--run 执行）
- `mitm/patch_token_store_app.py` - 给令牌服务就地加 /app/latest 与 /app/apk（App 更新）
- `mitm/app_release.py` - 在服务器上发布、查看、回退、撤掉 App 的版本（装在 /opt/mitm）
- `mitm/publish_apk.py` - 在本机发布 App 的新版本（读版本号、核对签名指纹、上传、让服务器核对）
- `mitm/deploy_app.sh` - 部署 /app 两个接口和发布工具（不带参数只核对，--run 执行）
- `mitm/vps.py` - 从本机连服务器执行命令、脚本、上传下载
- `mitm/push_token.py` - 服务器上推送令牌的程序：把新令牌发给令牌服务，再读回来核对（2026-11-25 起"推送成功"以这个核对为准）
- `mitm/selftest_push.py` - 推送、确认、重试的本地回归（74 项，模拟的令牌服务）
- `mitm/watch_next.sh` - 等下一次换令牌并看结果
- `mitm/patch_token_store_keepalive.py`、`mitm/patch_token_store_nodelay.py`、`mitm/patch_token_store_proxy.py` - 给令牌服务就地打开保持连接、关掉 Nagle、加代理接口
- `mitm/deploy_proxy.sh` - 分步部署上面三个补丁和下面的名单接口、补查、日志打码三个补丁（`keepalive|nodelay|proxy|piles|byid|logmask`；不带参数只核对，`--run` 执行，`--verify` 只验证）
- `mitm/patch_token_store_piles.py`、`mitm/piles_rules.py` - 给令牌服务就地加全校名单接口 `GET /piles`；名单的规则（服务、发布工具、自检共用，装在 /opt/mitm）
- `mitm/publish_piles.py` - 把 `research/school_piles.json` 发布到服务器（本机核对、和服务器上现在的名单比较、上传后服务器再核对、原子替换、验证；不带 `--run` 只核对）
- `mitm/patch_token_store_byid.py` - 给令牌服务加概况补查（名单上有、附近查询没有返回的设备按编号逐台查并进概况）和扫码接口接受插口码；要在名单补丁之后装
- `mitm/patch_token_store_logmask.py` - 修日志脱敏的缺陷：密钥不在第一个参数位置时也打码（只加两行；不改变记什么）
- `mitm/measure_keepalive.py`、`mitm/measure_proxy.py` - 从本机经公网实测保持连接和代理接口（只读）
- `_fix/test_server.py` - 本机的测试用令牌服务：打全部十个补丁，同一个进程里带一个模拟的充电桩平台（`mock_platform.py`）
- `_fix/mock_platform.py` - 模拟的充电桩平台：只实现 App 用到的三个接口，可以按控制文件制造故障，记录收到的每个请求
- `_fix/fault_proxy.py` - 夹在模拟器和测试服务之间的转发器，按控制文件让请求失败（502/503/504/429、断开、挂着不回、截断、拒绝连接）
- `_fix/retry_test.py` - 在模拟器上验证 App 的查询经由服务器、重试规则和全校名单（15 个场景）
- `_fix/qr_test.py`、`_fix/qr_images.py` - 在模拟器上走一遍"从相册选二维码照片添加充电桩"：设备码、插口码、重复添加、平台不认识、不是充电桩的二维码、启动时解析、旧格式的记录（8 个用例）；测试图片由 `qr_images.py` 生成；`_fix/real_scan_test.py` 对真实服务器用真实照片走一遍添加
- `_fix/real_server_test.py` - 在模拟器上对真实服务器做端到端测试（只读）
- `_fix/real_update_test.py` - 在模拟器上走一遍 App 内更新（装旧版，经真实服务器下载安装包装成新版）
- `mitm/iptables.sh` - 服务器上的防火墙规则脚本（线上叫 `/usr/local/sbin/evcharge-iptables.sh`）：重定向发往平台的连接，并禁止代理程序去连 8080 端口
- `mitm/deploy_harden.sh`、`mitm/verify_harden.sh`、`mitm/inspect_harden.sh` - 代理程序加固（只监听本机、不许连自己的 8080）的部署、验证、部署前检查
- `mitm/dump_nearby.sh` - 在服务器上向平台查一次学校周边 1.5 公里内的设备（输出给下一个脚本用）
- `gen_school_piles.py` - 把上面查询结果里的候选和仓库里的名单 `research/school_piles.json` 比较，报告哪些可以加、哪些名单里有而平台没返回
- `school_piles.json` - 全校充电桩的名单，服务器上维护的那一份的正本（1.3.1 起不再打包进安装包）
- `maptiles/build_campus_tiles.py` - 生成 App 内嵌离线地图的瓦片包（campus_v2.mbtiles），仅限自用
- `_sort/expect.py`、`_sort/compare.py`、`_sort/collect_school.py` - 独立计算"按距离排序"应有的结果, 并与模拟器上 App 显示的逐行比对
  (`expect.py`、`check_gcj.py`、`pairs.py`、`dist_check.py` 需要第三方实现, 放在本目录的 `pylib` 里, 下载方法写在脚本开头)
- `_sort/mock.py`、`_sort/scenario.py`、`_sort/home.py`、`_sort/school.py`、`_sort/ui.py` - 在模拟器上控制定位来源、测试首页和全校页的排序
- `_sort/tiles.py`、`_sort/marks.py` - 从离线瓦片包拼出地图并标出桩的位置, 用来核对坐标系
- `_sort/osm/campus.osm.json` - 学校周边的 OpenStreetMap 地物(2026-11-25 下载; 没有充电桩, 校园主体里只有 44 个有名字的地物)
- `_sort/osm_campus.py`、`_sort/osm_piles.py`、`_sort/osm_stats.py` - 列出校内有名字的地物; 每台桩到各建筑的距离; 52 台的平台坐标各落在哪个区域
- `_sort/pos_map.py` - 把离线瓦片拼成地图, 标出桩的平台坐标和 OpenStreetMap 的建筑轮廓(图片在 `_sort/shots_pos/`)
- `_upd/` - 测试 App 更新用的工具: 构建两个只差版本号的安装包、断线代理、操作模拟器、经公网下载的测试(见《事故复盘与机制契约.md》第十九节)
- `_sort/amap_piles.py` - 用高德自己的数据核对平台给的桩坐标(平台坐标落在高德的哪里、离高德上同名的楼多远)
- `mitm/probe_location.sh` - 在服务器上只读查询平台另外几个可能带位置的接口(输出保存在 `_sort/probe_platform.txt`)
