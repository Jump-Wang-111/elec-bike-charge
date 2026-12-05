# research/

这些是做这个项目时用的调研脚本。它们不属于 App 或服务器，留着是为了能重做文档里说过的核对。
用到的第三方数据放在 `research/data/`，不入库，包括反编译的小程序包、抓来的网页和响应、OpenStreetMap 和高德的数据、截图。

## miniprogram/ —— 微信小程序包的解密和解包

| 文件 | 作用 |
|---|---|
| `wxapkg_tool.py` | 解密和解包电脑版微信的小程序包（`wxapkg`）：AES-256-CBC，密钥由小程序的 AppID（参数里写作 wxid）用 PBKDF2 派生，其余每个字节与 AppID 的倒数第二个字符异或；解法和 `server/platform_check.py` 相同 |
| `wxapkg_pack.py` | 反过来：把改过的文件树重新打成加密的包 |
| `dump_ctx.py` | 在进程内存里找出某个字符串出现的所有位置并打印上下文（确定真实编码格式时用过；只适用于 Windows） |
| `pc_decrypt.go` | 解密部分的 Go 语言版本（对照用） |
| `debug_index.py` | 调试：核对解包出来的文件索引 |

## qr/ —— 照片里的二维码

`decode_qr.py`：从充电桩面板的照片里解码二维码，尝试整张图和多种裁剪、二值化组合。

## coordinates/ —— 桩的坐标

平台登记的桩坐标很多不准，做“按距离排序”和“离线地图”之前，核对过坐标系和这些坐标。相关的文档在
[`docs/事故复盘与机制契约.md`](../docs/事故复盘与机制契约.md) 第五章（位置）；调研的数据在 [`docs/事故经过摘录.md`](../docs/事故经过摘录.md) 里“桩的坐标不准：调研”那部分。

| 文件 | 作用 |
|---|---|
| `check_gcj.py` | 把准备写进 App 的坐标换算（WGS-84 ↔ GCJ-02，Python 版）和两个独立实现逐点比对；把桩坐标分别按两种坐标系解释，统计落在校园里的台数 |
| `dist_check.py` | 比较 App 用的球面距离公式和精确的椭球面大地线距离 |
| `pairs.py` | 名字里带建筑的桩，到 OpenStreetMap 上同名建筑中心的距离 |
| `osm_campus.py`、`osm_names.py`、`osm_piles.py`、`osm_stats.py` | OpenStreetMap 的学校和周边地物：校园多边形里有名字的地物、指定范围内的地物、每台桩到各建筑的距离、52 台的平台坐标各落在哪个区域 |
| `amap_piles.py` | 用高德自己的数据核对平台给的桩坐标（平台坐标落在高德的哪里、离高德上同名的楼多远） |
| `pos_map.py`、`tiles.py`、`marks.py` | 从离线瓦片包拼出地图图片，标出桩的位置和 OpenStreetMap 的建筑轮廓，用来人工核对（需要本机有瓦片包） |

`check_gcj.py`、`pairs.py`、`dist_check.py` 需要第三方实现（eviltransform、coord_convert、geographiclib），要把它们放在脚本里写明的目录下才能运行；原来下载它们的脚本已经从仓库里删除。
