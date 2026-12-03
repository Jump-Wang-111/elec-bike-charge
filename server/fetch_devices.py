#!/usr/bin/env python3
"""定时(每 2 小时)从平台拉取学校周边 10km 内全部设备的位置, 精简后存成 devices.json,
供手机 App 通过令牌服务的 GET /devices 读取。

接口 getNearDevice.do 只能按"中心点+半径"查, 处理时间与返回条数成正比
(2026-11-23 实测: 100 条 3.5s, 500 条 18s, 一次 1867 条 52s, 5000 条网关 504), 所以每页 500 条分页取。
参数 latitudeAndLongitude 实际是 "经度,纬度", 与参数名相反(同日对照实验确认)。
坐标是 GCJ-02(地址文本是高德逆地理格式, 小程序也直接交给 wx.openLocation 显示)。

令牌取自 mitmproxy 最近一次捕获的换令牌响应。每一页请求前都重新读一次; 某一页返回 02 时等待后重试这一页。
原因: 平台发出新令牌时, 上一个令牌立即作废, 而换令牌每 20 分钟一次, 可能正好落在拉取过程中
(2026-11-24 复盘: 16:05:48 换令牌完成, 拉取的第 2 页在 16:05:49 返回 02, 整次拉取失败)。
重试两次仍拿不到可用令牌, 或遇到其他错误, 整体失败并保留旧表。

以 mitm 用户运行: 它的出站流量不在本机重定向规则之内, 直连平台。
平台的接口地址从同目录的 platform.json 读(见 platform_addr.py), 每次运行时现读。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                                        # python -I 不会自动加上脚本所在的目录
import platform_addr  # noqa: E402

CENTER = "116.313,39.949"        # 北京理工大学中关村校区 (经度,纬度)
RADIUS = "10000"                 # 米
PAGE = 500                       # 每页条数
MAX_PAGES = 12                   # 最多 6000 条, 防止异常时无限翻页
TOKEN_FILE = os.path.join(HERE, "data", "last_token.json")
OUT = os.path.join(HERE, "data", "devices.json")
TOKEN_RETRY_WAITS = (3, 10)      # 某一页因令牌失败时, 分别等待这么多秒再重试


def load_token():
    """读 mitmproxy 最近一次捕获的令牌。不可用或临近过期时抛 RuntimeError。"""
    with open(TOKEN_FILE, encoding="utf-8") as f:
        tok = json.load(f)
    age = time.time() - tok["ts"] / 1000
    if tok.get("probe_code") != "00" or age > 25 * 60:
        raise RuntimeError(f"最近的令牌不可用或临近过期 (age={age:.0f}s probe={tok.get('probe_code')})")
    return tok


def fetch_page(tok, off, api):
    """请求一页。返回 (code, msg, deviceList 或 None)。网络异常直接抛出。"""
    body = urllib.parse.urlencode({
        "openId": tok["openId"], "operatorId": "100664",
        "timestamp": str(int(time.time() * 1000)),
        "latitudeAndLongitude": CENTER, "distance": RADIUS,
        "offSet": str(off), "pageSize": str(PAGE)}).encode()
    req = urllib.request.Request(api, data=body, headers={
        "authorization": tok["authorization"],
        "Content-Type": "application/x-www-form-urlencoded"})
    r = json.loads(urllib.request.urlopen(req, timeout=90).read().decode("utf-8", "replace"))
    lst = (r.get("data") or {}).get("deviceList") if r.get("code") == "00" else None
    return r.get("code"), r.get("msg"), lst


def main():
    try:
        api = platform_addr.api_base() + "getNearDevice.do"
    except RuntimeError as e:
        print(f"skip: {e}")
        sys.exit(1)
    try:
        load_token()
    except Exception as e:
        print(f"skip: {e}")
        sys.exit(1)

    devices, off, got = {}, 0, 0
    while off < PAGE * MAX_PAGES:
        lst, code, msg = None, None, None
        for attempt in range(len(TOKEN_RETRY_WAITS) + 1):
            if attempt:
                time.sleep(TOKEN_RETRY_WAITS[attempt - 1])
            tok, err = None, None
            try:
                tok = load_token()     # 每次请求前重新读: 上一页处理期间可能已经换过令牌
            except Exception as e:
                err = str(e)
            t0 = time.time()
            if tok is None:
                code, msg = "TOKEN", f"读不到可用的令牌 ({err})"
            else:
                try:
                    code, msg, lst = fetch_page(tok, off, api)
                except Exception as e:
                    print(f"page offSet={off}: 请求失败 {e!r}")
                    sys.exit(1)
            if lst is not None:
                break
            lst = None
            if code not in ("02", "TOKEN"):
                break                    # 其他错误码与令牌无关, 重试没有意义
            if attempt < len(TOKEN_RETRY_WAITS):
                # 02: 这个请求用的令牌刚被新一轮换令牌作废. capture.py 写入新令牌只需一两秒, 所以等一下再重试
                print(f"page offSet={off}: code={code} msg={msg}; {TOKEN_RETRY_WAITS[attempt]}s 后重新取令牌重试")
        if lst is None:
            print(f"page offSet={off}: code={code} msg={msg}")
            sys.exit(1)
        if attempt:
            print(f"page offSet={off}: 重试第 {attempt} 次成功")
        for e in lst:
            g, lat, lng = e.get("GID"), e.get("lat"), e.get("lng")
            if g and lat not in (None, "", 0, "0") and lng not in (None, "", 0, "0"):
                devices[g] = {"lat": lat, "lng": lng, "address": e.get("address") or "",
                              "name": e.get("deviceName") or ""}
        got += len(lst)
        print(f"page offSet={off}: {len(lst)} 条, {time.time() - t0:.1f}s")
        if len(lst) < PAGE:
            break
        off += PAGE

    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"fetchedAt": int(time.time() * 1000), "center": CENTER,
                   "radiusMeters": int(RADIUS), "count": len(devices), "devices": devices},
                  f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    print(f"wrote {OUT}: {len(devices)} 台有坐标 (接口共返回 {got} 条), {os.path.getsize(OUT)} bytes")


main()
