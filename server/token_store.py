"""公网服务器端：令牌仓库（接收PC推送 + 对手机App提供最新令牌）。

端口: 8734
  POST /update?key=...   PC推送 {openId, authorization}
  GET  /token?key=...    手机App取最新令牌（必须带正确密钥）
  GET  /devices?key=...  手机App取设备位置表（GID→经纬度/地址，必须带正确密钥）
  GET  /devices?key=...&gids=G1,G2  同上，但只返回这些设备（响应约1KB）；不带gids返回整张表（388KB）
  POST /fix?key=...     手机App上传一条现场记录的桩位置 {gid, lat, lng, acc, name}（必须带正确密钥）
  GET  /fixes?key=...   手机App取每台桩的位置(记录最多的一组)、条数和名字（必须带正确密钥）
  GET  /app/latest?key=...   手机App取最新版本的信息(版本号、大小、校验值、更新内容)；还没发布过时 release 为 null
  GET  /app/apk?key=...      手机App取最新版本的安装包，支持 Range 断点续传（必须带正确密钥）
  GET  /piles?key=...   手机App取全校充电桩的名单（在服务器上维护：同目录下的 school_piles.json，用 tools/publish_piles.py 发布；请求带 If-None-Match 而名单没有变时回 304）
  POST /platform/chargingBike.do?key=...             手机App查单桩实时状态（字段 operatorId、GID）；服务器用自己的令牌去问平台
  POST /platform/getChargingBikeByQrCode.do?key=...  手机App扫码查设备（字段 qrCodeType=device、qrCode）
  POST /platform/getChargingBikeByQrCode.do?key=...  同上, qrCodeType 也可以是 channel: 二维码链接里 c= 后面的是插口号, 平台回它所属的设备(2026-12-02 起)
  POST /platform/getNearDevice.do?key=...            同上, 名单上有而附近查询没有返回的设备, 服务器按编号逐台补查并进来(2026-12-02 起)
  POST /platform/getNearDevice.do?key=...            手机App取全校页概况（字段 gids=自己名单里的设备编号）；只返回这些设备，10 秒内共用一份
  GET  /platform/stats?key=...                       代理接口的计数（不含来源地址）
  GET  /ping             健康检查（不含敏感信息）

安全设计:
  - ACCESS_KEY 必须设置；未设置时只允许本机(127.0.0.1)访问，公网请求全部拒绝
  - 密钥比较用恒时函数防时序侧信道；请求日志自动抹掉key参数
  - 单IP限速60次/分钟，防暴力穷举（请使用≥16位随机密钥）

部署: 这个文件所在的目录就是服务器上的 /opt/evcharge/，用 tools/sync_server.py 同步；systemd 单元在同目录的 systemd/ 里。
密钥不写在源码里：从同目录的 secrets.json 读（access_key.py）。数据文件、配置文件、其余脚本都在同一个目录里，
所以同一份文件在服务器上和本机测试的临时目录里都能原样运行（契约文档第一章“仓库和服务器的对应关系”）。
"""
import hmac
import json
import math
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))     # 这个文件所在的目录: 服务器上是 /opt/evcharge, 本机测试时是临时的目录。
                                                     # 数据文件、配置文件、其余脚本都在这个目录里
sys.path.insert(0, HERE)                              # 同目录的 access_key.py、piles_rules.py、platform_addr.py
import access_key  # noqa: E402

PORT = 8734
ACCESS_KEY = access_key.load()                        # 同目录 secrets.json 里的 token_key(见 access_key.py); 没有时是空串: 只允许本机访问
STATE = os.path.join(HERE, "token.json")
DEVICES_FILE = os.path.join(HERE, "data", "devices.json")  # 设备位置表, 由 evcharge-devices.timer 生成

_state = {"openId": "", "authorization": "", "time": 0}
_rate = {}  # ip -> deque[ts]


def load():
    global _state
    try:
        with open(STATE, encoding="utf-8") as f:
            _state = json.load(f)
    except Exception:
        pass


def save():
    """把令牌写进状态文件。里面是平台当前的令牌, 只有运行本服务的用户(root)该读得到: 权限固定为 0600
    (2026-12-04 起; 之前新建出来的文件是 0644, 服务器上的其他用户也读得到。别的脚本不读这个文件, 它们读 data/last_token.json)"""
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        # 新建时就按 0600 建(不受进程 umask 的影响); 文件已经存在时 os.open 不改它的权限, 所以每次都再设一遍
        # (线上那份原来是 0644, 下一次写入之后就变成 0600)。Windows 上没有 fchmod(本机跑自检), 那里也不看权限
        fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_state, f)
    except Exception:
        pass


# ---------- 现场记录的桩位置(2026-11-25, 契约文档第五章"现场记录桩的位置") ----------
# 文件: {"version": 1, "records": {桩编号: [[收到的时间ms, 纬度, 经度, 精度米, 名字], ...]}}
# 每次上传: 加锁 -> 读文件 -> 追加 -> 写临时文件、落盘、替换 -> 成功后才应答。写盘失败应答 500, 这条记录不保留
try:
    import fcntl
except ImportError:      # Windows 上没有 fcntl: 只影响本地演练(这时只在进程内加锁), 服务器是 Linux
    fcntl = None

FIXES_FILE = os.path.join(HERE, "fixes.json")
FIXES_LOCK = os.path.join(HERE, "fixes.lock")
APP_DIR = os.path.join(HERE, "app")          # App 的安装包和版本信息 release.json 都在这里, 由 app_release.py 发布
APP_RELEASE = os.path.join(APP_DIR, "release.json")
APP_NOTES_MAX = 4000      # 更新内容最多多少个字
FIX_AREA = (39.950, 39.970, 116.300, 116.332)   # 允许的范围: 纬度下限、纬度上限、经度下限、经度上限(GCJ-02)
FIX_MAX_ACC = 50.0        # 精度(米)超过它的记录不收
FIX_NEAR_M = 30.0         # 相距不超过这么多米的记录算一组
FIX_MAX_NAME = 12         # 名字最多几个字
FIX_MAX_BODY = 4096       # 请求体最多多少字节
FIX_MAX_RECORDS = 100     # 每台桩最多留几条, 超出丢掉最旧的
_fix_mutex = threading.Lock()


# ---------- App 经由令牌服务查询平台(2026-11-30, 契约文档第三章"查询全部经由服务器") ----------
# App 把查询发给 POST /platform/<接口名>, 这里用令牌服务里现在的令牌去问平台, 把平台的回答转回去。
# 平台只看到这台服务器的地址, 令牌不进手机。只开放 PROXY_FIELDS 里的三个接口, 都是只读查询。
# 平台的接口地址每次使用时从同目录的 platform.json 现读(platform_addr.py), 平台换域名不用改这里。

PROXY_DIR = HERE                       # platform_addr.py、piles_rules.py 在这个目录里
PROXY_TIMEOUT = 10.0                   # 服务器向平台问一次最多等多少秒
PROXY_MAX_BODY = 4096                  # App 发来的请求体最多多少字节
PROXY_MAX_GIDS = 300                   # 概况接口一次最多问多少台设备
PROXY_CACHE_SEC = 10.0                 # "学校中心 1.5 公里内"这个平台回答最多保留多少秒, 期间所有人共用
# 全校页概况向平台查的参数(App 原来直连时用的就是这一组: 中心点、半径 1500 米、第一页、每页 500)
PROXY_OVERVIEW = {"operatorId": "100664", "latitudeAndLongitude": "116.316,39.960",
                  "distance": "1500", "offSet": "0", "pageSize": "500"}
# 每个接口允许 App 传的字段和检查办法; 不认识的字段不转发。openId、timestamp 由服务器自己填, 令牌不经过 App
PROXY_FIELDS = {"chargingBike.do": {"operatorId": "operator", "GID": "gid"},
                "getChargingBikeByQrCode.do": {"qrCodeType": "device", "qrCode": "code"},
                "getNearDevice.do": {"gids": "gids"}}
# 字段的格式(整个字段必须匹配)和不合格时的说明。gids 单独检查
PROXY_CHECKS = {"operator": (r"[0-9]{1,10}", "应当是数字"), "code": (r"[0-9]{16}", "应当是 16 位数字"),
                "gid": (r"[0-9A-F]{16}", "应当是 16 位的设备编号"), "device": (r"device", "只能是 device")}
PROXY_CHECKS["device"] = (r"device|channel", "只能是 device 或 channel")   # 2026-12-02 起二维码也可以是插口码(c=), 类型是 channel
_proxy_stats = {}                      # 只计数, 不记来源地址和时间: 每个接口的次数、platform_calls、errors
_proxy_stats_lock = threading.Lock()
_proxy_cache = {"at": 0.0, "answer": None}   # 概况接口的缓存: 填入的时刻(单调时钟)、平台的原样回答
_proxy_lock = threading.Lock()


def _proxy_count(key):
    with _proxy_stats_lock:
        _proxy_stats[key] = _proxy_stats.get(key, 0) + 1


def _proxy_token():
    """令牌服务里现在的 (openId, authorization); 还没有令牌时返回 None"""
    oid, auth = _state.get("openId"), _state.get("authorization")
    return (oid, auth) if oid and auth else None


def _proxy_form(api, form):
    """检查 App 传来的字段。返回 (服务器用的字段, 错误说明); 有错误时字段是 None"""
    out = {}
    for name, kind in PROXY_FIELDS[api].items():
        v = (form.get(name) or [""])[0].strip()
        if kind == "gids":
            gids = list(dict.fromkeys(g.upper() for g in v.split(",") if g))
            if not gids:
                return None, "没有给出设备编号(gids)"
            if len(gids) > PROXY_MAX_GIDS or any(not re.fullmatch(r"[0-9A-F]{16}", g) for g in gids):
                return None, "gids 里的设备编号应当是 16 位, 一次最多 %d 台" % PROXY_MAX_GIDS
            out[name] = gids
            continue
        if kind == "gid":
            v = v.upper()                      # 设备编号不分大小写; 其他字段(qrCodeType=device)原样
        pattern, why = PROXY_CHECKS[kind]
        if not re.fullmatch(pattern, v):
            return None, "%s %s" % (name, why)
        out[name] = v
    return out, None


def _proxy_base():
    """平台的接口地址(从配置文件现读)。读不到时抛异常, 带原因"""
    if PROXY_DIR not in sys.path:
        sys.path.insert(0, PROXY_DIR)
    import platform_addr
    return platform_addr.api_base()


def _proxy_ask(base, api, fields, token):
    """向平台问一次, 返回平台回答的 JSON。连不上、超时、状态不是 200、回答不是 JSON 都抛异常(带原因)"""
    _proxy_count("platform_calls")
    body = urllib.parse.urlencode(dict(fields, openId=token[0])).encode()
    req = urllib.request.Request(base + api, data=body, headers={"authorization": token[1]})
    with urllib.request.urlopen(req, timeout=PROXY_TIMEOUT) as r:
        if r.status != 200:
            raise RuntimeError("平台回了 HTTP %d" % r.status)
        raw = r.read()
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise RuntimeError("平台的回答不是 JSON(开头是 %r)" % raw[:40])


def _proxy_query(api, fields):
    """用令牌服务里现在的令牌向平台问, 带两条服务器这一侧的重试, 各最多用一次:
         没问成(连不上、超时、回答不是 JSON) -> 立刻用同一个令牌再问一次;
         平台回 code=02(令牌校验失败), 而令牌服务里的令牌在这期间换了 -> 用新令牌再问一次(多半是正好赶上换令牌)。
    返回 (200, 平台的回答) 或 (HTTP 状态, 原因)"""
    try:
        base = _proxy_base()
    except Exception as e:
        return 503, "服务器读不到平台的接口地址: %s: %s" % (type(e).__name__, str(e)[:120])
    used = _proxy_token()
    if used is None:
        return 503, "令牌服务里还没有令牌"
    retried = set()
    while True:
        try:
            o = _proxy_ask(base, api, fields, used)
        except Exception as e:
            if "ask" in retried:
                return 502, "服务器向平台请求没有成功(已立刻重试一次): %s: %s" % (type(e).__name__, str(e)[:120])
            retried.add("ask")
            continue
        now = _proxy_token()
        if isinstance(o, dict) and o.get("code") == "02" and "token" not in retried and now is not None and now != used:
            retried.add("token")
            used = now
            continue
        return 200, o


def _proxy_answer(platform, cached=None):
    """给 App 的应答: ok; tokenAge 令牌是多少秒前换的(和 /ping 一样); cached 概况接口的回答是几秒前取的;
    platform 平台的回答(概况接口只含 App 名单里的设备)"""
    t = _state.get("time") or 0
    return {"ok": True, "tokenAge": int(time.time() - t / 1000) if t else -1, "cached": cached, "platform": platform}


def _proxy_overview(gids):
    """全校页概况: 平台只支持按中心点和半径查, 所以问的是"学校中心 1.5 公里内", 再只留下 gids 里的设备。
    平台的原样回答最多保留 PROXY_CACHE_SEC 秒, 期间所有人共用; 平台说令牌不能用(code 不是 00)时不保留。
    同一时刻只让一个请求去问平台, 其他的等它问完直接用它的结果。
    "过了多久"用单调时钟量: 墙上时钟被校时往回拨的时候, 缓存不会因此多留一会儿"""
    cached = None
    with _proxy_lock:
        answer, age = _proxy_cache["answer"], time.monotonic() - _proxy_cache["at"]
        if answer is not None and age <= PROXY_CACHE_SEC:
            cached = round(age, 1)
        else:
            status, o = _proxy_query("getNearDevice.do", dict(PROXY_OVERVIEW, timestamp=str(int(time.time() * 1000))))
            if status != 200:
                return status, o
            answer = o
            if isinstance(o, dict) and o.get("code") == "00":
                _proxy_cache["answer"], _proxy_cache["at"] = o, time.monotonic()
                cached = 0.0
                _byid_refresh(o)                 # 名单上有、这个回答里没有的设备: 按编号逐台补查, 和概况一起缓存
    data = answer.get("data") if isinstance(answer, dict) else None
    lst = data.get("deviceList") if isinstance(data, dict) else None
    keep = [e for e in (lst if isinstance(lst, list) else [])
            if isinstance(e, dict) and str(e.get("GID", "")).upper() in gids]
    platform = dict(answer, data=dict(data if isinstance(data, dict) else {}, deviceList=keep)) if isinstance(answer, dict) else answer
    _byid_merge(platform, gids)         # 补查到的设备并进这一次的回答(只并这次要的编号)
    return 200, _proxy_answer(platform, cached)


def _proxy_handle(h):
    """POST /platform/<接口名> 的处理。应答:
       200 {ok, tokenAge, cached, platform}; 400 App 传的字段不对; 403 密钥不对; 404 没有这个接口; 413 请求体太大;
       502 服务器没有问成平台(原因在 msg 里); 503 服务器自己没配好, 或者还没有令牌"""
    api = h.path.split("?", 1)[0][len("/platform/"):]
    if api not in PROXY_FIELDS:
        h._json(404, {"ok": False, "msg": "没有这个接口"})
        return
    if not h._key_ok():
        h._json(403, {"ok": False, "msg": "密钥错误或未配置"})
        return
    _proxy_count(api)
    try:
        n = int(h.headers.get("Content-Length") or 0)
        if n > PROXY_MAX_BODY:
            h.close_connection = True      # 请求体没有读, 这条连接不能再用了
            h._json(413, {"ok": False, "msg": "请求体太大(最多 %d 字节)" % PROXY_MAX_BODY})
            return
        form = urllib.parse.parse_qs(h.rfile.read(n).decode("utf-8", "replace")) if n else {}
    except Exception as e:
        h._json(400, {"ok": False, "msg": "请求体读不出来: %s" % e})
        return
    fields, msg = _proxy_form(api, form)
    if msg:
        h._json(400, {"ok": False, "msg": msg})
        return
    if api == "getNearDevice.do":
        status, o = _proxy_overview(set(fields["gids"]))
    elif api == "chargingBike.do":
        status, o = _proxy_query(api, dict(fields, timestamp=str(int(time.time() * 1000))))   # 这个接口平台要求带 timestamp
        if status == 200:
            o = _proxy_answer(o)
    else:                                  # 扫码查设备: 平台只要 openId、qrCodeType、qrCode
        status, o = _proxy_query(api, fields)
        if status == 200:
            o = _proxy_answer(o)
    if status != 200:
        _proxy_count("errors")
        h._json(status, {"ok": False, "msg": o})
        return
    h._json(200, o)


class _FixLock:
    """改位置记录文件时的互斥: 进程内一把锁, 再加上文件锁(维护工具 fixes_tool.py 是另一个进程)"""
    def __enter__(self):
        _fix_mutex.acquire()
        try:
            self.f = open(FIXES_LOCK, "a")
            if fcntl is not None:
                fcntl.flock(self.f, fcntl.LOCK_EX)
        except Exception:
            if getattr(self, "f", None) is not None:
                self.f.close()
            _fix_mutex.release()
            raise
        return self

    def __exit__(self, *exc):
        if fcntl is not None:
            fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()
        _fix_mutex.release()


def _fix_dist(lat1, lng1, lat2, lng2):
    """两点间的米数(与 App 里 Geo.distanceMeters 是同一个公式)"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def _fix_name(v):
    """整理名字: 去掉不可打印的字符(含换行)和首尾空格。没填返回 ""; 太长或不是文字返回 None"""
    if v is None:
        return ""
    if not isinstance(v, str):
        return None
    v = "".join(c for c in v if c.isprintable()).strip()
    return v if len(v) <= FIX_MAX_NAME else None


def _fix_check(gid, lat, lng, acc):
    """检查一条记录的编号、位置、精度。合格返回 "", 否则返回原因"""
    if not (isinstance(gid, str) and len(gid) == 16 and all(c in "0123456789ABCDEF" for c in gid)):
        return "桩的编号格式不对"
    for k, v in (("lat", lat), ("lng", lng), ("acc", acc)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            return k + " 不是数字"
    if not (FIX_AREA[0] <= lat <= FIX_AREA[1] and FIX_AREA[2] <= lng <= FIX_AREA[3]):
        return "位置不在学校范围内"
    if not (0 < acc <= FIX_MAX_ACC):
        return "定位精度不够（%.0f 米，需要不超过 %.0f 米）" % (acc, FIX_MAX_ACC)
    return ""


def _fix_groups(recs):
    """分组: 返回 [[记录在 recs 里的下标, ...], ...], 记录最多的一组在最前, 组内按时间先后。
    两组一样多时取先记录的那一组(以组内最早一条的时间为准); 时间也相同时取更紧凑的, 再相同取下标小的"""
    left = list(range(len(recs)))
    groups = []
    while left:
        best = None       # (排序用的比较键, 这一组的下标)
        for i in left:
            members = [j for j in left if _fix_dist(recs[i][1], recs[i][2], recs[j][1], recs[j][2]) <= FIX_NEAR_M]
            tight = sum(_fix_dist(recs[i][1], recs[i][2], recs[j][1], recs[j][2]) for j in members)
            key = (-len(members), min(recs[j][0] for j in members), tight, i)
            if best is None or key < best[0]:
                best = (key, members)
        groups.append(sorted(best[1], key=lambda j: recs[j][0]))
        left = [j for j in left if j not in best[1]]
    return groups


def _fix_summary(recs):
    """一台桩的记录 -> 给 App 的结果(不含桩编号)"""
    groups = _fix_groups(recs)
    top = groups[0]
    lat = sum(recs[j][1] for j in top) / len(top)
    lng = sum(recs[j][2] for j in top) / len(top)
    names = []
    for j in top:
        if recs[j][4] and recs[j][4] not in names:
            names.append(recs[j][4])
    rest = [j for g in groups[1:] for j in g]
    return {"n": len(top), "lat": round(lat, 6), "lng": round(lng, 6), "names": names,
            "second": len(groups[1]) if len(groups) > 1 else 0,
            "others": len(rest),
            "farM": round(max([_fix_dist(lat, lng, recs[j][1], recs[j][2]) for j in rest] or [0.0]), 1),
            "updated": max(recs[j][0] for j in range(len(recs)))}


def _fix_load():
    """读记录文件。文件不存在算作还没有记录; 读不出来或格式不对抛异常(调用方应答 503)"""
    if not os.path.exists(FIXES_FILE):
        return {"version": 1, "records": {}}
    with open(FIXES_FILE, encoding="utf-8") as f:
        d = json.load(f)
    ok = isinstance(d, dict) and d.get("version") == 1 and isinstance(d.get("records"), dict)
    if ok:
        for recs in d["records"].values():
            ok = ok and isinstance(recs, list)
            if ok:
                for r in recs:
                    ok = ok and (isinstance(r, list) and len(r) == 5 and isinstance(r[0], int)
                                 and isinstance(r[1], (int, float)) and isinstance(r[2], (int, float))
                                 and isinstance(r[3], (int, float)) and isinstance(r[4], str))
    if not ok:
        raise ValueError("格式不对")
    return d


def _fix_save(d):
    """先写临时文件并落盘, 再替换原文件。任何一步失败都抛异常"""
    os.makedirs(os.path.dirname(FIXES_FILE), exist_ok=True)
    tmp = FIXES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, FIXES_FILE)


# ---------- App 更新(2026-11-26, 契约文档第七章"App 内更新") ----------
# APP_RELEASE(版本信息)由 app_release.py 在发布时写进 APP_DIR: {"versionCode": 版本号, "versionName": "版本名",
#   "file": "evcharge-<版本号>.apk", "size": 字节数, "sha256": "安装包的校验值", "signer": "签名证书的 SHA-256",
#   "notes": "更新内容", "published": "发布时间(UTC)"}。这里每次请求都重新读它, 所以发布新版本不用重启服务。
# 读不出来或内容不对时应答 503, 不猜。


def _app_int(s):
    """把 Range 里的一个数字转成整数; 不是非负整数返回 None"""
    return int(s) if s and s.isascii() and s.isdigit() else None


def _app_release():
    """读版本信息, 返回发给 App 的那一部分(字典)。还没发布过返回 None; 读不出来或内容不对抛异常(调用方应答 503)"""
    try:
        with open(APP_RELEASE, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError("读不了文件：" + str(e))
    except ValueError as e:
        raise ValueError("不是有效的版本信息文件：" + str(e))
    hexdigits = set("0123456789abcdef")
    name = d.get("file") if isinstance(d, dict) else None
    # 文件名只允许字母、数字、点、横线、下划线, 并且以字母或数字开头: 这样就不可能带着路径
    ok = isinstance(name, str) and name.endswith(".apk") and name[0].isascii() and name[0].isalnum() \
        and all(c.isascii() and (c.isalnum() or c in "._-") for c in name)
    ok = ok and type(d.get("versionCode")) is int and d["versionCode"] > 0
    ok = ok and isinstance(d.get("versionName"), str) and 0 < len(d["versionName"]) <= 40
    ok = ok and type(d.get("size")) is int and d["size"] > 0
    ok = ok and isinstance(d.get("sha256"), str) and len(d["sha256"]) == 64 and set(d["sha256"]) <= hexdigits
    ok = ok and isinstance(d.get("signer"), str) and len(d["signer"]) == 64 and set(d["signer"]) <= hexdigits
    ok = ok and isinstance(d.get("notes"), str) and len(d["notes"]) <= APP_NOTES_MAX
    ok = ok and isinstance(d.get("published"), str) and 0 < len(d["published"]) <= 40
    if not ok:
        raise ValueError("内容不对")
    return {k: d[k] for k in ("versionCode", "versionName", "size", "sha256", "signer", "notes", "published", "file")}


def _app_send_apk(h):
    """把最新版本的安装包发给 h(正在处理的这个请求)。支持 Range 断点续传。出错时由这里直接应答, 不向调用方抛异常"""
    try:
        rel = _app_release()
    except Exception as e:
        h._json(503, {"ok": False, "msg": "版本信息读不出来：" + str(e)})
        return
    if rel is None:
        h._json(404, {"ok": False, "msg": "服务器上还没有发布过安装包"})
        return
    try:
        f = open(os.path.join(APP_DIR, rel["file"]), "rb")
        size = os.fstat(f.fileno()).st_size
    except OSError as e:
        h._json(503, {"ok": False, "msg": "安装包不在服务器上：%s（%s）" % (rel["file"], e)})
        return
    if size != rel["size"]:
        f.close()
        h._json(503, {"ok": False, "msg": "安装包和版本信息对不上：文件是 %d 字节，版本信息里写的是 %d 字节" % (size, rel["size"])})
        return
    start, end, partial = 0, size - 1, False      # 要发送的字节范围, 两端都包含; partial 表示只发其中一段
    rng = h.headers.get("Range")
    if rng:
        unit, _, spec = rng.strip().partition("=")
        a, _, b = spec.strip().partition("-")
        a, b = _app_int(a.strip()), _app_int(b.strip())
        if unit.strip().lower() == "bytes" and "," not in spec:
            if a is not None and a < size:            # "a-b" 或 "a-": 从第 a 个字节开始
                start, partial = a, True
                if b is not None:
                    if b < a:
                        start, partial = 0, False     # 首尾写反了: 当作没带 Range
                    else:
                        end = min(b, end)
            elif a is None and b is not None and b > 0:     # "-n": 最后 n 个字节
                start, partial = max(size - b, 0), True
            elif a is not None:                       # 起点超出了文件
                h.send_response(416)
                h.send_header("Content-Range", "bytes */%d" % size)
                h.send_header("Content-Length", "0")
                h.end_headers()
                f.close()
                return
    try:
        h.send_response(206 if partial else 200)
        h.send_header("Content-Type", "application/vnd.android.package-archive")
        h.send_header("Content-Length", str(end - start + 1))
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("ETag", '"' + rel["sha256"] + '"')
        h.send_header("Cache-Control", "no-cache")
        if partial:
            h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        h.end_headers()
        f.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = f.read(min(65536, left))
            if not chunk:
                break         # 文件在发送途中变短了: 发出去的会比 Content-Length 少, 客户端会判为没有传完
            try:
                h.wfile.write(chunk)
            except OSError:
                return         # 客户端断开了(比如暂停下载)
            left -= len(chunk)
    finally:
        f.close()


class _LeftReader:
    """包在连接的读文件外面: 请求体每读走一段, 就从"还没读的字节数"里扣掉(保持连接要用, 见 H._drain)"""
    def __init__(self, f, h):
        self._f, self._h = f, h

    def read(self, n=-1):
        b = self._f.read(n)
        self._h._left = 0 if n is None or n < 0 else max(0, self._h._left - len(b))
        return b

    def readline(self, *a):
        return self._f.readline(*a)

    def __getattr__(self, name):
        return getattr(self._f, name)     # close、closed 等都交给里层的文件(连接结束时标准库会调 rfile.close())


# ---------- 全校充电桩的名单(2026-12-02, 契约文档第四章"名单在服务器上维护") ----------
# 名单在服务器上维护: 同目录下的 school_piles.json, 用 tools/publish_piles.py 发布(替换文件, 不用重启)。
# 每次请求按文件的大小和修改时间判断文件换没换, 换了就重新读并用 piles_rules.py 核对(和发布工具、自检是同一份规则)。
# 文件不存在、读不出来、核对不过: 接口回 503 并写明原因, 不拿旧名单顶替
PILES_FILE = os.path.join(HERE, "school_piles.json")
_piles_cache = {"stat": None, "version": None, "piles": None, "error": None}
_piles_lock = threading.Lock()


def _piles_load():
    """返回 (版本, 名单); 文件读不出来或核对不过时抛 RuntimeError, 消息就是原因"""
    try:
        st = os.stat(PILES_FILE)
    except OSError as e:
        raise RuntimeError("名单文件 %s 读不出来: %s" % (PILES_FILE, e.strerror or e))
    key = (st.st_mtime_ns, st.st_size, st.st_ino)     # 内容没变只是重写了一遍: 版本不变(版本只看内容), 只是重新读一次
    with _piles_lock:
        if _piles_cache["stat"] == key:
            if _piles_cache["error"]:
                raise RuntimeError(_piles_cache["error"])
            return _piles_cache["version"], _piles_cache["piles"]
    error = None
    try:
        sys.path.insert(0, PROXY_DIR)          # piles_rules.py 和 platform_addr.py 放在一起
        import piles_rules
        version, piles = piles_rules.check(open(PILES_FILE, "rb").read())
    except Exception as e:                     # 文件在这期间被换了、规则文件缺失、核对不过
        version = piles = None
        error = "全校名单读不出来或不合格: %s: %s" % (type(e).__name__, e)
    with _piles_lock:
        _piles_cache.update(stat=key, version=version, piles=piles, error=error)
    if error:
        raise RuntimeError(error)
    return version, piles


# ---------- 概况补查: 名单上有、附近查询没有返回的设备, 按编号逐台查(2026-12-02, 契约文档第四章"概况补查") ----------
# 规则见契约文档第四章"概况补查"。补查在概况向平台重新问完之后、还拿着 _proxy_lock 时进行, 所以同一时刻只有一个请求在补查

BYID_MAX = 20                           # 一次最多补查多少台
_byid_cache = {"entries": {}}           # 最近一次补查的结果: 设备编号 -> 概况里的一条(没查到的是 None)


def _byid_entry(gid, o):
    """把单桩状态接口的回答换算成概况里的一条(另带 byId=True)。不是这里列的几种回答时返回 None"""
    if not isinstance(o, dict):
        return None
    code, msg = str(o.get("code", "")), str(o.get("msg") or "")
    d = o.get("data")
    if code == "00" and isinstance(d, dict):
        cm = d.get("channelMap") if isinstance(d.get("channelMap"), dict) else {}
        n = sum(1 for v in cm.values() if isinstance(v, dict))
        if n == 0:                     # 没有插口数据: 不并进去
            return None
        return {"GID": gid, "deviceName": d.get("deviceName"), "allChannel": n,
                "freeChannel": sum(1 for v in cm.values() if isinstance(v, dict) and v.get("channelStatus") == "I"),
                "deviceStatus": "在线", "byId": True}
    if code == "400" and "离线" in msg:
        return {"GID": gid, "deviceStatus": "离线", "byId": True}
    return None


def _byid_refresh(answer):
    """概况刚向平台重新问完: 找出名单上有、回答里没有的设备, 同时逐台问, 结果放进 _byid_cache(整个换掉)"""
    entries = {}
    d = answer.get("data") if isinstance(answer, dict) else None
    lst = d.get("deviceList") if isinstance(d, dict) else None
    if isinstance(lst, list):
        have = {str(e.get("GID", "")).upper() for e in lst if isinstance(e, dict)}
        try:
            want = [p["gid"] for p in _piles_load()[1] if p["gid"] not in have][:BYID_MAX]
        except Exception:              # 名单读不出来或核对不过: 不补查(GET /piles 那边会写明原因)
            want = []
        if want:
            def ask(gid):
                _proxy_count("byid_calls")
                return gid, _proxy_query("chargingBike.do", {"operatorId": PROXY_OVERVIEW["operatorId"], "GID": gid,
                                                             "timestamp": str(int(time.time() * 1000))})
            with ThreadPoolExecutor(max_workers=min(8, len(want))) as pool:
                for gid, (status, o) in pool.map(ask, want):
                    e = _byid_entry(gid, o) if status == 200 else None
                    if e is None:
                        _proxy_count("byid_failed")
                    entries[gid] = e
    _byid_cache["entries"] = entries


def _byid_merge(platform, gids):
    """把补查到的、这一次要的、附近回答里没有的设备并进概况(platform 是每次请求新拼的, 缓存的那份不动)"""
    d = platform.get("data") if isinstance(platform, dict) else None
    if isinstance(d, dict) and isinstance(d.get("deviceList"), list):
        have = {str(e.get("GID", "")) for e in d["deviceList"] if isinstance(e, dict)}
        d["deviceList"] = list(d["deviceList"]) + [e for g, e in _byid_cache["entries"].items() if g in gids and g not in have and e]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # 2026-11-30 起: 保持连接(原先是 HTTP/1.0, 每个请求后关闭连接)
    timeout = 65                    # 连接空闲超过这么多秒就由服务器关掉(每条保持连接占一个线程)
    disable_nagle_algorithm = True  # 2026-11-30 起: 应答分"头"和"正文"两次写, 不关 Nagle 时正文要等对方确认了头才发得出(公网实测每个请求多等 75 毫秒)

    def parse_request(self):
        ok = super().parse_request()
        if ok:
            # 记下这个请求的请求体有多少字节没读, 并让读请求体的操作记账
            try:
                self._left = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._left = 0
            if self.headers.get("Transfer-Encoding"):
                self.close_connection = True      # 分块传输的请求体这里读不了长度: 应答后关掉连接
            raw = getattr(self, "_raw_rfile", None)
            if raw is None:
                raw = self._raw_rfile = self.rfile
            self.rfile = _LeftReader(raw, self)
        return ok

    def _drain(self):
        """上一个请求如果没把请求体读完(比如没带密钥就直接回了 403), 先读完丢掉, 不然它会留在连接里被当成下一个请求。
        剩下的超过 1 MB 就不读了, 直接关掉这条连接"""
        left = getattr(self, "_left", 0)
        if left <= 0:
            return
        if left > 1048576:
            self.close_connection = True
            return
        while left > 0:
            b = self._raw_rfile.read(min(left, 65536))
            if not b:
                break
            left -= len(b)
        self._left = 0

    def handle_one_request(self):
        self._drain()
        super().handle_one_request()

    def log_error(self, fmt, *args):
        if fmt.startswith("Request timed out"):
            return                 # 空闲的保持连接到了 timeout 被关掉, 是正常现象, 不记日志
        super().log_error(fmt, *args)

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # ---------- 基础防护 ----------
    def _ip(self):
        return self.client_address[0]

    def _rate_ok(self):
        now = time.time()
        q = _rate.setdefault(self._ip(), deque())
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= 60:
            return False
        q.append(now)
        return True

    def _key_ok(self):
        if not ACCESS_KEY:  # 未设密钥: 仅允许本机调试
            return self._ip() in ("127.0.0.1", "::1")
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        got = q.get("key", [""])[0] or self.headers.get("X-Key", "")
        return hmac.compare_digest(got, ACCESS_KEY)

    def _query(self):
        from urllib.parse import parse_qs, urlparse
        return parse_qs(urlparse(self.path).query)

    # ---------- 路由 ----------
    def do_GET(self):
        if not self._rate_ok():
            self._json(429, {"ok": False, "msg": "请求过于频繁"})
            return
        if self.path.startswith("/ping"):
            self._json(200, {"ok": True, "service": "evcharge-token-store",
                             "tokenAge": int(time.time() - _state["time"] / 1000)
                             if _state["time"] else -1})
        elif self.path.startswith("/token"):
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            if _state["authorization"]:
                self._json(200, {"ok": True, **_state})
            else:
                self._json(503, {"ok": False, "msg": "尚无令牌，等待PC推送"})
        elif self.path.startswith("/devices"):
            # 设备位置表 {fetchedAt, count, devices:{GID:{lat,lng,address,name}}}
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                with open(DEVICES_FILE, "rb") as f:
                    data = f.read()
            except OSError:
                self._json(503, {"ok": False, "msg": "设备位置表尚未生成"})
                return
            gids = self._query().get("gids", [""])[0]
            if gids:
                # 只返回指定的设备: App 传自己列表里的几台, 响应约 1KB(整张表 388KB)。其余字段原样保留
                try:
                    table = json.loads(data)
                except ValueError:
                    self._json(503, {"ok": False, "msg": "设备位置表格式异常"})
                    return
                if not isinstance(table, dict) or not isinstance(table.get("devices"), dict):
                    self._json(503, {"ok": False, "msg": "设备位置表格式异常"})
                    return
                wanted = dict.fromkeys(g for g in gids.split(",") if g)
                found = {g: table["devices"][g] for g in wanted if g in table["devices"]}
                data = json.dumps(dict(table, count=len(found), devices=found),
                                  ensure_ascii=False, separators=(",", ":")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/platform/stats"):
            # 代理接口的计数(不记来源地址): 每个接口多少次、服务器向平台问了多少次、没问成多少次
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            with _proxy_stats_lock:
                stats = dict(_proxy_stats)
            self._json(200, {"ok": True, "stats": stats})
        elif self.path.startswith("/piles"):
            # 全校充电桩的名单。App 带上 If-None-Match(它手里那份的版本)而版本没有变: 回 304, 不发正文
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                version, piles = _piles_load()
            except Exception as e:
                self._json(503, {"ok": False, "msg": str(e)})
                return
            if self.headers.get("If-None-Match", "").strip() == '"%s"' % version:
                self.send_response(304)
                self.send_header("ETag", '"%s"' % version)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                return
            # 和 _json 一样的应答, 多带一个 ETag(版本), App 下一次带着它来问
            data = json.dumps({"ok": True, "version": version, "count": len(piles), "piles": piles}, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("ETag", '"%s"' % version)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/fixes"):
            # 现场记录的桩位置: {"ok": true, "fixes": {桩编号: {n, lat, lng, names, second, others, farM, updated}}}
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                d = _fix_load()
                fixes = {g: _fix_summary(v) for g, v in d["records"].items() if v}
            except Exception as e:
                self._json(503, {"ok": False, "msg": "位置记录文件读不出来：" + str(e)})
                return
            self._json(200, {"ok": True, "fixes": fixes})
        elif self.path.startswith("/app/latest"):
            # App 更新: 最新版本的信息 {ok, release}。还没发布过时 release 为 null
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                rel = _app_release()
            except Exception as e:
                self._json(503, {"ok": False, "msg": "版本信息读不出来：" + str(e)})
                return
            self._json(200, {"ok": True, "release": rel})
        elif self.path.startswith("/app/apk"):
            # App 更新: 最新版本的安装包, 支持 Range(断点续传)
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                _app_send_apk(self)
            except Exception as e:
                self._json(500, {"ok": False, "msg": "发送安装包时出错：" + str(e)})
        else:
            self._json(404, {"ok": False})

    def do_POST(self):
        if not self._rate_ok():
            self._json(429, {"ok": False, "msg": "请求过于频繁"})
            return
        if self.path.startswith("/update"):
            if not self._key_ok():
                self._json(403, {"ok": False})
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
                o = json.loads(self.rfile.read(n).decode())
                oid, auth = o.get("openId", ""), o.get("authorization", "")
                if oid and auth:
                    _state.update(openId=oid, authorization=auth,
                                  time=int(time.time() * 1000))
                    save()
                    self._json(200, {"ok": True})
                else:
                    self._json(400, {"ok": False})
            except Exception as e:
                self._json(400, {"ok": False, "msg": str(e)})
        elif self.path.startswith("/platform/"):
            # App 经由令牌服务查询平台(见文件前面"App 经由令牌服务查询平台"那一节)
            _proxy_handle(self)
        elif self.path.startswith("/fix"):
            # 收一条现场记录 {gid, lat, lng, acc, name}。检查合格、并且写盘成功之后才应答
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
            except ValueError:
                n = FIX_MAX_BODY + 1
            if n > FIX_MAX_BODY:
                self._json(413, {"ok": False, "msg": "请求内容过大"})
                return
            try:
                o = json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception as e:
                self._json(400, {"ok": False, "msg": "请求内容不是正确的 JSON：" + str(e)})
                return
            if not isinstance(o, dict):
                self._json(400, {"ok": False, "msg": "请求内容不是 JSON 对象"})
                return
            gid, lat, lng, acc = o.get("gid"), o.get("lat"), o.get("lng"), o.get("acc")
            name = _fix_name(o.get("name"))
            if name is None:
                self._json(400, {"ok": False, "msg": "名字太长或不是文字（最多 %d 个字）" % FIX_MAX_NAME})
                return
            msg = _fix_check(gid, lat, lng, acc)
            if msg:
                self._json(400, {"ok": False, "msg": msg})
                return
            lock = _FixLock()
            try:
                lock.__enter__()
            except Exception as e:
                self._json(500, {"ok": False, "msg": "位置记录文件加不上锁：" + str(e)})
                return
            try:
                try:
                    d = _fix_load()
                except Exception as e:
                    self._json(503, {"ok": False, "msg": "位置记录文件读不出来：" + str(e)})
                    return
                recs = d["records"].setdefault(gid, [])
                recs.append([int(time.time() * 1000), lat, lng, acc, name])
                del recs[:-FIX_MAX_RECORDS]
                # 先算好要应答的结果, 再写盘: 这一步出错时还没有写盘, 不会出现"存进去了却回答失败"
                summary = _fix_summary(recs)
                try:
                    _fix_save(d)
                except Exception as e:
                    self._json(500, {"ok": False, "msg": "位置记录没有写进磁盘：" + str(e)})
                    return
            except Exception as e:
                self._json(500, {"ok": False, "msg": "保存位置记录时出错：" + str(e)})
                return
            finally:
                lock.__exit__(None, None, None)
            self._json(200, dict(ok=True, gid=gid, **summary))
        else:
            self._json(404, {"ok": False})

    def log_request(self, code='-', size='-'):
        # 代理接口不逐条记日志(不记来源地址和时间), 只在 _proxy_stats 里计数; 其他接口照旧。
        # 写坏的请求在给 self.path 赋值之前就会被要求记日志, 所以这里要容错地读
        # 全校名单接口(GET /piles)也不逐条记日志: 每次 App 启动都会来问一次, 和代理接口一样只关心次数、不记来源
        if getattr(self, "path", "").startswith("/piles"):
            return
        if not getattr(self, 'path', '').startswith("/platform/"):
            super().log_request(code, size)

    def log_message(self, fmt, *args):
        # 日志脱敏: 查询串里的 key 不论在哪个位置都换成 ***, 这一行其余的部分(接口、别的参数、HTTP 版本、状态码)照旧记。
        # (2026-12-03 之前密钥在第一个参数位置时是"截到密钥为止", 那样的行后面缺了 HTTP 版本和状态码)
        msg = re.sub(r"([?&]key=)[^&\s\"]*", r"\1***", fmt % args)
        print(f"[{time.strftime('%H:%M:%S')}] {self._ip()} {msg}", flush=True)


if __name__ == "__main__":
    load()
    if not ACCESS_KEY:
        print("=" * 56)
        print("  ⚠ 没有设置令牌服务的密钥！公网请求将被拒绝（仅本机可调试）")
        print("  照同目录的 secrets.example.json 复制一份 secrets.json, 填上 token_key 后重启")
        print("=" * 56)
    print(f"令牌仓库启动 :{PORT}  (状态文件 {STATE})")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
