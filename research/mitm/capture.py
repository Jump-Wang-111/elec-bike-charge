"""mitmproxy 脚本: 拦截小程序换令牌响应, 验证令牌可用后推送给本机 token_store。

只处理 userAuthorization.do 的响应, 其余流量原样转发不记录。
小程序源码(appservice.app.js App.onShow):
    wx.login -> POST userAuthorization.do (body: code, timestamp)
    -> {"code":"00","data":{"openId":..,"authorization":..}}

推送门槛: 用捕获的令牌实际调用一次 chargingBike.do, 返回 00 才推送。
依据(2026-11-23实测): 未在平台注册的账号同样能拿到令牌, 但业务接口返回
400 "用户不存在或已注销"。这样的令牌推上去, 手机 App 会查不出数据。

推送(实现在同目录的 push_token.py): 平台发出新令牌时, 上一个令牌立即作废, 所以新令牌必须马上进 token_store。
本文件里有一个常驻的推送线程: 每截获一个新令牌, 立刻推一次; 没有成功(令牌服务那一刻不可用)时每 RETRY_SEC 秒
重试一次, 直到令牌服务确认收到。推送成功的标准是"从令牌服务读回来的就是刚推送的令牌", 不是"发出去了"。
"""
import json
import sys
import threading
import time
import urllib.parse
import urllib.request

from mitmproxy import ctx, http

sys.path.insert(0, "/opt/mitm")
import push_token

PROBE = "https://mini.99cda.com/cda-mini-program/chargingBike.do"
RETRY_SEC = 30.0            # 推送没有成功时, 隔多少秒重试

_wake = threading.Event()   # 置位表示: 文件里有了新的令牌, 或者到了重试的时间


def probe(openid, token):
    """用令牌实际查询一次充电桩状态。返回 (业务code, msg); 网络异常返回 ('ERR', 异常描述)。"""
    body = urllib.parse.urlencode({
        "openId": openid, "operatorId": "100664",
        "timestamp": str(int(time.time() * 1000)), "GID": "FFFF000102078890"}).encode()
    req = urllib.request.Request(PROBE, data=body, headers={"authorization": token})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            o = json.loads(r.read().decode("utf-8", "replace"))
        return str(o.get("code")), str(o.get("msg"))
    except Exception as e:
        return "ERR", repr(e)[:120]


def _say(msg):
    # 推送线程不在 mitmproxy 的事件循环线程里, 不用 ctx.log; 写到标准错误, 会进 journal
    print("[capture %s] %s" % (time.strftime("%H:%M:%S"), msg), file=sys.stderr, flush=True)


def _push_worker():
    _wake.set()            # 启动时先检查一次: 代理程序重启之前可能还有没推送成功的令牌
    retry_at = None        # None: 没有等着重试的; 否则是最早可以重试的时刻
    while True:
        if retry_at is None:
            _wake.wait()
        else:
            _wake.wait(timeout=max(0.0, retry_at - time.monotonic()))
        _wake.clear()
        try:
            r = push_token.attempt()
        except Exception as e:
            _say("推送时出错: %r; 5 秒后再试" % (e,))
            retry_at = time.monotonic() + 5
            continue
        if r.pending:
            _say("%s; %d 秒后重试" % (r.message, RETRY_SEC))
            retry_at = time.monotonic() + RETRY_SEC
        else:
            retry_at = None
            _say(r.message)


def response(flow: http.HTTPFlow):
    if "userAuthorization.do" not in flow.request.pretty_url:
        return
    try:
        body = json.loads(flow.response.get_text())
    except Exception as e:
        ctx.log.warn(f"userAuthorization 响应无法解析: {e!r} http={flow.response.status_code}")
        return
    if body.get("code") != "00":
        ctx.log.warn(f"userAuthorization 返回 code={body.get('code')} msg={body.get('msg')}")
        return
    d = body.get("data") or {}
    open_id, authorization = d.get("openId"), d.get("authorization")
    code, msg = probe(open_id, authorization)
    try:
        push_token.record_token(open_id, authorization, code, msg)
    except Exception as e:
        ctx.log.error(f"写 last_token.json 失败, 这个令牌没有记录、也不会推送: {e!r}")
        return
    if code != "00":
        ctx.log.warn(f"token captured but NOT usable: chargingBike.do code={code} {msg}; not pushed")
        return
    ctx.log.info(f"token captured and usable: openId={open_id[:8]}... pushing")
    _wake.set()


threading.Thread(target=_push_worker, name="evcharge-push", daemon=True).start()
