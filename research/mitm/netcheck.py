#!/usr/bin/env python3
"""本机的连通性检查。续期脚本(renew.py)在换令牌失败之后用它区分"本机断网"和"平台不可达"。只做两件事, 各有时限:
  1. 参照站点两个(不同运营商): 各发一次 HTTPS GET, 任意一个返回 200 就算本机能上网
  2. 平台: 向配置里的接口地址发一次不带令牌的 chargingBike.do。平台正常时回 HTTP 200 和 {"code":"02",...}
输出一行 JSON: {"internet": "ok"|"fail", "platform": "ok"|"fail", "detail": [每一步的结果]}。退出码总是 0, 结果看 JSON。
必须以 mitm 用户运行(renew.py 就是这样调用的): 拦截规则把"mitm 用户以外"发往平台的连接都送进代理, 用别的用户测出来的是
"经过代理通不通", 不是直连的结果(2026-11-30 断网演练里看到: 代理被挡住时, root 的平台检查也超时)。
测试时用环境变量 EV_NETCHECK_REFS(JSON 数组)换掉参照站点, EV_PLATFORM_CONF 换掉配置文件。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python -I 不会自动加上脚本所在的目录
import platform_addr  # noqa: E402

REFS = ["https://www.baidu.com", "https://223.5.5.5/resolve?name=x"]
TIMEOUT = 5            # 每个请求最多等几秒


def refs():
    v = os.environ.get("EV_NETCHECK_REFS")
    return json.loads(v) if v else REFS


def get(url):
    """发一次 GET。返回 (HTTP 状态码 或 None, 说明)"""
    t0 = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=TIMEOUT) as r:
            return r.status, "%.2fs" % (time.time() - t0)
    except urllib.error.HTTPError as e:
        return e.code, "HTTP %d" % e.code
    except Exception as e:
        return None, "%s: %s" % (type(e).__name__, str(e)[:100])


def check():
    out = {"internet": "fail", "platform": "fail", "detail": []}
    for u in refs():
        code, why = get(u)
        out["detail"].append("%s -> %s" % (u, code if code is not None else why))
        if code == 200:
            out["internet"] = "ok"
    try:
        base = platform_addr.api_base()
    except RuntimeError as e:
        out["detail"].append("读不到平台的接口地址: %s" % e)
        return out
    body = urllib.parse.urlencode({
        "openId": "", "operatorId": "100664",
        "timestamp": str(int(time.time() * 1000)), "GID": "FFFF000102078890"}).encode()
    req = urllib.request.Request(base + "chargingBike.do", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            o = json.loads(r.read().decode("utf-8", "replace"))
        if r.status == 200 and isinstance(o, dict) and "code" in o:
            out["platform"] = "ok"
            out["detail"].append("平台 -> HTTP 200 code=%s (%.2fs)" % (o.get("code"), time.time() - t0))
        else:
            out["detail"].append("平台的回答不像平常的样子: HTTP %d" % r.status)
    except urllib.error.HTTPError as e:
        out["detail"].append("平台 -> HTTP %d" % e.code)
    except Exception as e:
        out["detail"].append("平台 -> %s: %s" % (type(e).__name__, str(e)[:100]))
    return out


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False))
