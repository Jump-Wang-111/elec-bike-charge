#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 增加代理接口: App 经由令牌服务查询充电桩平台(2026-11-30)。

App 不再直接访问平台: 它把查询发给 POST /platform/<接口名>, 令牌服务用自己存的令牌去问平台, 把平台的回答转回去。
这样平台只看到这台服务器的地址, 令牌不进手机。只开放三个只读接口: chargingBike.do(单桩实时状态)、
getChargingBikeByQrCode.do(扫码查设备)、getNearDevice.do(全校页概况, 只返回 App 名单里的设备, 10 秒内共用一份)。
服务器向平台问的时候有两条各用一次的重试(见 _proxy_query)。代理接口不逐条记日志, 只记计数(GET /platform/stats)。
依赖: /opt/mitm/platform_addr.py 和 /opt/evcharge/platform.json(平台的接口地址, 每次使用时现读)。

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。只新增行。

用法: patch_token_store_proxy.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

# 1. 文件头的接口说明
A1 = '  GET  /app/apk?key=...      手机App取最新版本的安装包，支持 Range 断点续传（必须带正确密钥）\n'
N1 = A1 + ('  POST /platform/chargingBike.do?key=...             手机App查单桩实时状态（字段 operatorId、GID）；服务器用自己的令牌去问平台\n'
           '  POST /platform/getChargingBikeByQrCode.do?key=...  手机App扫码查设备（字段 qrCodeType=device、qrCode）\n'
           '  POST /platform/getNearDevice.do?key=...            手机App取全校页概况（字段 gids=自己名单里的设备编号）；只返回这些设备，10 秒内共用一份\n'
           '  GET  /platform/stats?key=...                       代理接口的计数（不含来源地址）\n')

# 2. 常量和函数(放在现场记录那一节的后面)
A2 = '_fix_mutex = threading.Lock()\n'
N2 = A2 + r'''

# ---------- App 经由令牌服务查询平台(2026-11-30, patch_token_store_proxy.py) ----------
# App 把查询发给 POST /platform/<接口名>, 这里用令牌服务里现在的令牌去问平台, 把平台的回答转回去。
# 平台只看到这台服务器的地址, 令牌不进手机。只开放 PROXY_FIELDS 里的三个接口, 都是只读查询。
# 平台的接口地址每次使用时从配置文件现读(platform_addr.py 在 PROXY_DIR 里), 平台换域名不用改这里。
import re
import sys
import urllib.parse
import urllib.request

PROXY_DIR = "/opt/mitm"                # platform_addr.py 在这个目录里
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
    data = answer.get("data") if isinstance(answer, dict) else None
    lst = data.get("deviceList") if isinstance(data, dict) else None
    keep = [e for e in (lst if isinstance(lst, list) else [])
            if isinstance(e, dict) and str(e.get("GID", "")).upper() in gids]
    platform = dict(answer, data=dict(data if isinstance(data, dict) else {}, deviceList=keep)) if isinstance(answer, dict) else answer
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
'''

# 3. GET /platform/stats (放在 /fixes 前面)
A3 = '''        elif self.path.startswith("/fixes"):
'''
N3 = '''        elif self.path.startswith("/platform/stats"):
            # 代理接口的计数(不记来源地址): 每个接口多少次、服务器向平台问了多少次、没问成多少次
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            with _proxy_stats_lock:
                stats = dict(_proxy_stats)
            self._json(200, {"ok": True, "stats": stats})
        elif self.path.startswith("/fixes"):
'''

# 4. POST /platform/<接口名> (放在 /fix 前面)
A4 = '''        elif self.path.startswith("/fix"):
'''
N4 = '''        elif self.path.startswith("/platform/"):
            # App 经由令牌服务查询平台(见文件前面"App 经由令牌服务查询平台"那一节)
            _proxy_handle(self)
        elif self.path.startswith("/fix"):
'''

# 5. 代理接口不逐条记日志
A5 = '''    def log_message(self, fmt, *args):
'''
N5 = '''    def log_request(self, code='-', size='-'):
        # 代理接口不逐条记日志(不记来源地址和时间), 只在 _proxy_stats 里计数; 其他接口照旧。
        # 写坏的请求在给 self.path 赋值之前就会被要求记日志, 所以这里要容错地读
        if not getattr(self, 'path', '').startswith("/platform/"):
            super().log_request(code, size)

    def log_message(self, fmt, *args):
'''


def main():
    s = open(P, encoding="utf-8").read()
    if "_proxy_handle" in s:
        print("already patched")
        return 0
    for a in (A1, A2, A3, A4, A5):
        if s.count(a) != 1:
            print(f"anchor count={s.count(a)} for {a[:50]!r}: 不修改")
            return 1
    new = s.replace(A1, N1).replace(A2, N2).replace(A3, N3).replace(A4, N4).replace(A5, N5)
    tmp, pyc = P + ".new", P + ".new.pyc"
    open(tmp, "w", encoding="utf-8").write(new)
    try:
        py_compile.compile(tmp, cfile=pyc, doraise=True)
    except Exception as e:
        print("patched file does not compile:", e)
        return 1
    finally:
        os.remove(tmp)
        if os.path.exists(pyc):
            os.remove(pyc)
    bak = P + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(P, bak)
    open(P, "w", encoding="utf-8").write(new)
    print("patched; backup at", bak)
    return 0


sys.exit(main())
