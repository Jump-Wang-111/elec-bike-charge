#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 加两样东西(2026-12-02):
1. 概况补查: 全校页概况(POST /platform/getNearDevice.do)里, 名单上有、平台的"附近设备"回答里没有的设备, 按编号逐台查并进来。
2. 扫码查设备(POST /platform/getChargingBikeByQrCode.do)的 qrCodeType 也接受 channel(二维码链接里 c= 后面的是插口号)。

为什么要补查: 平台的"附近设备"按设备在平台上登记的坐标筛选。坐标登记错了或没登记的设备不在回答里
(2026-12-02 实测: 名单 56 台里缺 4 台, 正是新加的那 4 台)。平台的单桩状态接口(chargingBike.do, 首页卡片用的就是它)不靠坐标。
需要先打过 patch_token_store_proxy.py(概况接口)和 patch_token_store_piles.py(名单)。

规则:
  - 每次概况向平台重新问的时候(每 PROXY_CACHE_SEC 秒至多一次), 找出"名单上有、回答里没有"的编号, 同时逐台问单桩状态,
    结果和附近的回答一起缓存, 期间所有人共用; 每次请求只并进这次要的编号
  - 换算成和附近设备一样的几项: GID、deviceName、allChannel、freeChannel、deviceStatus, 另带 byId=true 标明来源
  - 空闲数 = 状态是 I(空闲)的插口数, 总数 = 插口数(2026-12-02 用名单上 47 台在线的设备和附近设备的 freeChannel/allChannel 逐台对过)
  - 平台回"设备处于离线状态": 记为离线, 没有插口数
  - 别的回答(别的错误码、两次都没问成): 这一台这一次不并进去, 只计数(byid_failed); 不拿旧的数字顶替
  - 单桩状态要带运营商编号, 固定用本校的 100664(名单上的桩都是这一家)
  - 一次最多补查 BYID_MAX 台; 名单读不出来时不补查, 附近的设备照常返回
  - 只返回汇总数, 平台回答里每个插口上的用户编号等不转给 App

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
五个锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。
只新增行, 不改动也不删除任何原有行(qrCodeType 的检查是在原定义之后加一行覆盖)。

用法: patch_token_store_byid.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

# 1. 文件头的接口说明
A1 = '  POST /platform/getChargingBikeByQrCode.do?key=...  手机App扫码查设备（字段 qrCodeType=device、qrCode）\n'
N1 = A1 + ('  POST /platform/getChargingBikeByQrCode.do?key=...  同上, qrCodeType 也可以是 channel: 二维码链接里 c= 后面的是插口号,'
           ' 平台回它所属的设备(2026-12-02 起)\n'
           '  POST /platform/getNearDevice.do?key=...            同上, 名单上有而附近查询没有返回的设备, 服务器按编号逐台补查并进来(2026-12-02 起)\n')

# 2. qrCodeType 的检查: 原来只允许 device, 这里加一行改成也允许 channel
A2 = '                "gid": (r"[0-9A-F]{16}", "应当是 16 位的设备编号"), "device": (r"device", "只能是 device")}\n'
N2 = A2 + ('PROXY_CHECKS["device"] = (r"device|channel", "只能是 device 或 channel")   # 2026-12-02 起二维码也可以是插口码(c=), 类型是 channel\n')

# 3. 概况刷新之后补查(在 _proxy_overview 里, 拿着 _proxy_lock 的那一段)
A3 = ('                _proxy_cache["answer"], _proxy_cache["at"] = o, time.monotonic()\n'
      '                cached = 0.0\n')
N3 = A3 + '                _byid_refresh(o)                 # 名单上有、这个回答里没有的设备: 按编号逐台补查, 和概况一起缓存\n'

# 4. 并进这一次的回答(_proxy_overview 的最后一行之前)
A4 = '    return 200, _proxy_answer(platform, cached)\n'
N4 = '    _byid_merge(platform, gids)         # 补查到的设备并进这一次的回答(只并这次要的编号)\n' + A4

# 5. 常量和函数: 加在 class H 之前(名单补丁的那一段之后, 这里要用它的 _piles_load)
A5 = '\n\nclass H(BaseHTTPRequestHandler):\n'
N5 = r'''

# ---------- 概况补查: 名单上有、附近查询没有返回的设备, 按编号逐台查(2026-12-02, patch_token_store_byid.py) ----------
# 规则见文件开头和 patch_token_store_byid.py 的说明。补查在概况向平台重新问完之后、还拿着 _proxy_lock 时进行, 所以同一时刻只有一个请求在补查
import concurrent.futures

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
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(want))) as pool:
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
'''


def main():
    s = open(P, encoding="utf-8").read()
    if "BYID_MAX" in s:
        print("already patched")
        return 0
    for need in ("_proxy_overview", "PILES_FILE"):
        if need not in s:
            print("需要先运行 patch_token_store_proxy.py 和 patch_token_store_piles.py(文件里没有 %s): 不修改" % need)
            return 1
    for a in (A1, A2, A3, A4, A5):
        if s.count(a) != 1:
            print(f"anchor count={s.count(a)} for {a[:60]!r}: 不修改")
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
