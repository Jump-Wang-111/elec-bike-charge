#!/usr/bin/env python3
"""本地回归, 不连服务器、不连平台、不发邮件: 续期控制器 renew.py, 以及它用的 platform_addr.py、platform_check.py、
netcheck.py、notify.py。在任何系统上都能跑(需要系统里有 openssl 命令, 用来造测试用的小程序包)。

renew.py 的所有对外动作都在类 Ops 里; 这里用一个子类把它们全换成假的, 把每一种情形走一遍:
  跳过 / 只推送 / 一次成功 / 网络波动(不计数不通知) / 各种真故障(三次都失败后只通知一次) / 恢复后通知 /
  自动检查出地址变了并修好(立刻重试、通知) / 修了还不行 / 自动检查自己出错 / 通知发不出去 / 脚本自己出错

用法: python -I server/selftest_renew.py       退出码: 0 全部通过; 1 有没通过的
"""
import base64
import contextlib
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import netcheck  # noqa: E402
import notify  # noqa: E402
import platform_addr  # noqa: E402
import platform_check  # noqa: E402
import renew  # noqa: E402

PY = sys.executable
Result = namedtuple("Result", "pending ok message")
NOW = 1_800_000_000.0
OLD, NEW = "https://old.example/cda-mini-program/", "https://new.example/cda-mini-program/"
bad = 0


def check(ok, name, detail=""):
    global bad
    bad += (not ok)
    print(("PASS" if ok else "FAIL"), name.ljust(46), detail if not ok else "")


# ======================= 一、renew.py(全是假的动作) =======================
class Fake(renew.Ops):
    def __init__(self):
        self.clock = NOW
        self.sleeps, self.logs, self.mails = [], [], []
        self.token, self.state = None, None
        self.pokes = []                 # 每次点开小程序: 一个函数, 返回 (退出码, 输出), 顺便设置 self.token
        self.pushes = []                # push() 的返回值; 空的时候是"推送成功"
        self.net = {"internet": "ok", "platform": "ok", "detail": []}
        self.addr = {"configured": OLD, "package": OLD, "version": 58, "changed": False}
        self.addr_error = self.apply_error = self.notify_error = None
        self.applied = 0
        self.mp, self.mitm = [], []
        self.poke_calls = 0

    def now(self): return self.clock
    def sleep(self, sec): self.sleeps.append(sec)
    def log(self, msg): self.logs.append(msg)
    def load_state(self): return dict(self.state) if self.state else {"notified": False}
    def save_state(self, st): self.state = dict(st)
    def read_token(self): return dict(self.token) if self.token else None
    def push(self): return self.pushes.pop(0) if len(self.pushes) > 1 else (self.pushes[0] if self.pushes else Result(False, True, "推送成功"))
    def netcheck(self): return dict(self.net)
    def mp_log(self, since): return list(self.mp) if self.mp is not None else None
    def mitm_log(self, since): return list(self.mitm)

    def poke(self):
        self.poke_calls += 1
        step = self.pokes.pop(0)
        return step(self)

    def addr_check(self):
        if self.addr_error:
            raise RuntimeError(self.addr_error)
        return dict(self.addr)

    def addr_apply(self):
        if self.apply_error:
            raise RuntimeError(self.apply_error)
        self.applied += 1
        self.addr = dict(self.addr, changed=False, configured=self.addr["package"])

    def notify(self, subject, body):
        if self.notify_error:
            raise RuntimeError(self.notify_error)
        self.mails.append((subject, body))


_seq = [0]


def CAPTURE(code="00", pushed=True, msg="查询成功", ts=None):
    """模拟一次截获: 记录文件里的令牌换成了另一个(每次都不一样, 和平台一样)"""
    def step(f):
        _seq[0] += 1
        f.token = {"openId": "oid", "authorization": "tok-%d" % _seq[0], "ts": ts if ts is not None else int(f.clock * 1000),
                   "probe_code": code, "probe_msg": msg, "pushed": pushed}
        return 0, "  poke: windows: [Weixin,车充安充电助手,]\nDONE"
    return step


def NOCAP(out="  poke: windows: [Weixin,车充安充电助手,]\nDONE"):
    return lambda f: (0, out)


def FAIL(code, name):
    return lambda f: (code, "RESULT=%s" % name)


def BOOM(f):
    raise RuntimeError("模拟的故障")


def stale(code="00", pushed=True):
    return {"openId": "oid", "authorization": "tok", "ts": int((NOW - 1500) * 1000), "probe_code": code, "probe_msg": "m", "pushed": pushed}


def fresh(**kw):
    t = stale(**kw)
    t["ts"] = int((NOW - 300) * 1000)
    return t


def go(pokes, **kw):
    f = Fake()
    f.pokes = list(pokes)
    for k, v in kw.items():
        setattr(f, k, v)
    rc = renew.run(f)
    kinds = [" ".join(l.split()[1:3]) for l in f.logs if l.startswith("  结果: ")]
    return rc, f, kinds


OFF = {"internet": "fail", "platform": "fail", "detail": ["x -> fail"]}
LOGINFAIL = ["wx.login api invoke", "wx.login fail callback with msg login:fail network error"]

print("== 一、renew.py")
rc, f, kinds = go([CAPTURE()], token=fresh())
check(rc == 0 and f.poke_calls == 1 and kinds == ["ok renewed_ok"], "令牌还新、已推送: 每一次运行都换(不判断离上次成功多久)", (kinds, f.logs[-1:]))

check(renew._changed(None, {"authorization": "a"}) and renew._changed({"openId": "o", "authorization": "a"}, {"openId": "o", "authorization": "b"})
      and not renew._changed({"openId": "o", "authorization": "a"}, {"openId": "o", "authorization": "a"})
      and not renew._changed({"authorization": "a"}, None) and not renew._changed(None, {"authorization": ""}),
      "_changed: 只看令牌有没有换成了另一个, 不看时间")
rc, f, kinds = go([CAPTURE(ts=int((NOW - 3600) * 1000))], token=stale())
check(rc == 0 and kinds == ["ok renewed_ok"], "截到的令牌写入时间比这次尝试还早(时钟回跳): 令牌换成了另一个, 就算截到", kinds)

rc, f, kinds = go([CAPTURE()], token=stale())
check(rc == 0 and kinds == ["ok renewed_ok"] and f.sleeps == [] and not f.mails and "RESULT=renewed_ok" in f.logs, "需要换令牌: 第一次就成功, renewed_ok", kinds)
check("  验证: code=00 查询成功" in f.logs, "日志里有一行写明截获时的验证结果", [l for l in f.logs if l.startswith("  验证")])
NOTE = ("验证用的两台桩(F1、F2)都回 code=400 设备处于离线状态!。平台先查令牌, 令牌不对一律回 02(2026-12-22 实测), 所以令牌有效; 账号有没有注册没有验证到")
rc, f, kinds = go([CAPTURE(msg=NOTE)], token=stale())
check(rc == 0 and kinds == ["ok renewed_ok"] and not f.mails and any(l == "  验证: code=00 " + NOTE for l in f.logs),
      "两台验证用的桩都离线(代理程序按规则判成可用): 照常算成功, 验证的说明留在日志里", kinds)

rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=LOGINFAIL, net=OFF)
check(rc == 1 and kinds == ["network local_network_down"] * 3 and f.sleeps == [0, 60] and not f.mails and f.state is None
      and any("RESULT=network" in l for l in f.logs), "本机断网: 三次都是 network, 不通知, 不记状态, 退出码 1", (kinds, f.sleeps))

rc, f, kinds = go([NOCAP()] * 3, token=stale(), net=OFF,
                  mp=["wx.login api invoke", "wx.login success callback with msg login:ok", "wx.request api invoke"])
check(rc == 1 and kinds == ["network local_network_down"] * 3 and not f.mails and f.state is None,
      "没截到、小程序日志里还没有失败的记录、此刻本机断网: 也是网络波动(2026-11-30 演练里判错过)", (kinds, f.mails))

rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=LOGINFAIL)
check(rc == 1 and kinds == ["real mini_program_login_failed"] * 3 and len(f.mails) == 1 and f.state == {"notified": True}
      and "连续 3 次换令牌失败" in f.mails[0][0] and f.mails[0][1].count("第 ") == 3 and "25 分钟前" in f.mails[0][1],
      "真故障: 三次都失败后通知一次, 记下已通知", (kinds, [m[0] for m in f.mails], f.state))
rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=LOGINFAIL, state={"notified": True})
check(rc == 1 and len(f.mails) == 0 and f.state == {"notified": True}, "同一个故障: 之后的运行不再通知")
rc, f, kinds = go([CAPTURE()], token=stale(), state={"notified": True})
check(rc == 0 and [m[0] for m in f.mails] == ["充电桩令牌：已恢复"] and f.state == {"notified": False}, "通知过的故障好了: 发\"已恢复\", 清掉已通知", f.mails)
rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=LOGINFAIL, net=OFF, state={"notified": True})
check(rc == 1 and not f.mails and f.state == {"notified": True}, "通知过的故障没好, 这一次是断网: 不发\"已恢复\"")

rc, f, kinds = go([FAIL(4, "wechat_not_logged_in")] * 3, token=stale())
check(rc == 1 and kinds == ["real wechat_not_logged_in"] * 3 and "微信没有登录" in f.mails[0][1] and "RESULT=failed wechat_not_logged_in" in f.logs[-1],
      "微信没登录: poke 的退出码 4 → 真故障, 通知里写明原因", kinds)

rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=LOGINFAIL, net={"internet": "ok", "platform": "fail", "detail": ["平台 -> timeout"]})
check(kinds == ["real platform_unreachable"] * 3, "本机能上网、平台不可达: 真故障(平台不可达)", kinds)

rc, f, kinds = go([CAPTURE("ERR", msg="<urlopen error timed out>")] * 3, token=stale(), net=OFF)
check(kinds == ["network local_network_down"] * 3 and not f.mails, "截到了但没验成, 此刻本机断网: 网络波动", kinds)
rc, f, kinds = go([CAPTURE("ERR", msg="boom")] * 3, token=stale(), net={"internet": "ok", "platform": "fail", "detail": []})
check(kinds == ["real platform_unreachable"] * 3, "截到了但没验成, 此刻平台不可达: 真故障", kinds)
rc, f, kinds = go([CAPTURE("ERR", msg="boom")] * 3, token=stale())
check(kinds == ["real probe_error"] * 3, "截到了但没验成, 此刻都通: 真故障(验证令牌时出错)", kinds)
rc, f, kinds = go([CAPTURE("400", msg="用户不存在或已注销")] * 3, token=stale())
check(kinds == ["real token_not_usable"] * 3 and "code=400" in f.mails[0][1], "换到的令牌平台说不能用: 真故障", kinds)
rc, f, kinds = go([CAPTURE()] * 3, token=stale(), pushes=[Result(True, False, "推送没有成功: 连不上")])
check(kinds == ["real push_failed"] * 3, "换到了可用令牌但推不进令牌服务: 真故障", kinds)

rc, f, kinds = go([NOCAP()] * 3, token=stale(), mitm=["userAuthorization 返回 code=400 msg=用户不存在或已注销"])
check(kinds == ["real platform_rejected_login"] * 3, "代理日志: 平台拒绝了登录 → 真故障", kinds)
rc, f, kinds = go([NOCAP()] * 3, token=stale(),
                  mp=["wx.login api invoke", "wx.login success callback with msg login:ok", "wx.request success callback with msg request:ok with seq 0"])
check(kinds == ["real request_bypassed_proxy"] * 3, "登录请求成功了但代理没看到, 地址没变: 真故障", kinds)
rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=["page pages/index/index onShow have been invoked"])
check(kinds == ["real mini_program_no_login"] * 3, "小程序没有调用登录: 真故障", kinds)
rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=["wx.login api invoke", "wx.login success callback with msg login:ok"])
check(kinds == ["real not_captured"] * 3, "调用了登录、没有失败记录、却没截到: 真故障(原因不明)", kinds)
rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=None)
check(kinds == ["real not_captured"] * 3, "读不到小程序的日志: 真故障", kinds)

rc, f, kinds = go([NOCAP(), CAPTURE()], token=stale(), addr={"configured": OLD, "package": NEW, "version": 59, "changed": True})
check(rc == 0 and kinds == ["ok renewed_ok"] and f.poke_calls == 2 and f.applied == 1 and f.sleeps == [] and f.mails[0][0] == "充电桩令牌：平台换了地址，已自动跟上"
      and NEW in f.mails[0][1], "自动检查出地址变了: 改配置、重装规则、立刻重试成功, 发一封通知", (kinds, f.applied, f.sleeps, [m[0] for m in f.mails]))

rc, f, kinds = go([NOCAP()] * 4, token=stale(), mp=LOGINFAIL, addr={"configured": OLD, "package": NEW, "version": 59, "changed": True})
check(rc == 1 and f.applied == 1 and f.poke_calls == 4 and kinds == ["real mini_program_login_failed"] * 3 and len(f.mails) == 1
      and "连续 3 次换令牌失败" in f.mails[0][0], "地址变了、修了之后重试仍失败: 继续按三次算, 通知的是失败", (kinds, f.applied, f.poke_calls))

rc, f, kinds = go([NOCAP()] * 3, token=stale(), addr_error="找不到小程序包: …")
check(kinds == ["real address_check_failed"] * 3 and "找不到小程序包" in f.mails[0][1], "自动检查自己读不出地址: 真故障, 通知里带原因", kinds)
rc, f, kinds = go([NOCAP()] * 3, token=stale(), addr={"configured": OLD, "package": NEW, "version": 59, "changed": True},
                  apply_error="重装拦截规则没有成功")
check(kinds == ["real address_check_failed"] * 3 and f.poke_calls == 3 and f.applied == 0 and "重装拦截规则" in f.mails[0][1],
      "地址变了但重装规则失败: 不重试, 真故障, 通知里带原因", kinds)

rc, f, kinds = go([NOCAP()] * 3, token=stale(), mp=LOGINFAIL, notify_error="连不上邮件服务器")
check(rc == 1 and not f.mails and f.state is None and any("通知没有发出去" in l for l in f.logs), "通知发不出去: 记日志, 不记已通知(下次还会再发)")

rc, f, kinds = go([BOOM] * 3, token=stale())
check(rc == 1 and kinds == ["real renew_internal_error"] * 3 and "续期脚本自己出错了" not in "\n".join(f.logs) and len(f.mails) == 1,
      "收集证据时脚本出错: 算真故障, 不悄悄放过", kinds)

rc, f, kinds = go([CAPTURE()], token=fresh(code="400"))
check(rc == 0 and f.poke_calls == 1, "令牌还新但不可用: 去换", kinds)
rc, f, kinds = go([CAPTURE()], token=fresh(pushed=False))
check(rc == 0 and f.poke_calls == 1, "令牌还新、可用但没推送成功: 也是去换(新令牌由 capture.py 的推送线程推)", kinds)

buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc = renew.main(["--nonsense"])
check(rc == 2 and "手动运行" in buf.getvalue(), "命令行带了参数(没有这种用法): 打印说明, 退出码 2", rc)
saved_ops = renew.Ops
try:
    ff = Fake()
    ff.token, ff.pokes = fresh(), [CAPTURE()]
    renew.Ops = lambda: ff                       # main() 里新建的 Ops 换成假的, 不碰服务器
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        rc_plain = renew.main([])
        rc_arg = renew.main(["--force"])
finally:
    renew.Ops = saved_ops
check(rc_plain == 0 and rc_arg == 2 and ff.poke_calls == 1 and "RESULT=renewed_ok" in ff.logs[-1], "命令行不带参数: 走完整的一次运行; --force 不是参数",
      (rc_plain, rc_arg, ff.poke_calls, ff.logs[-1:]))


class _P(renew.Ops):
    """只测 mp_log: 时间过滤、取最新的文件"""
    MP_LOG_GLOB = ""


tmp = tempfile.mkdtemp().replace("\\", "/")
try:
    p = _P()
    p.MP_LOG_GLOB = os.path.join(tmp, "log*")
    with open(os.path.join(tmp, "log1"), "w", encoding="utf-8") as fh:
        fh.write("2027-01-15 7:59:0 [log] wx.login api invoke\n")
    time.sleep(0.02)
    with open(os.path.join(tmp, "log2"), "w", encoding="utf-8") as fh:
        fh.write("2027-01-15 8:0:1 [log] wx.login api invoke\n")
        fh.write("2027-01-15 8:0:2 [log] wx.request fail callback with msg request:fail\n")
        fh.write("没有时间戳的一行\n")
    since = 1_800_000_000 + 0            # NOW = 2027-01-15 08:00:00 UTC
    got = p.mp_log(since)
    check(got == ["[log] wx.login api invoke", "[log] wx.request fail callback with msg request:fail"], "mp_log: 只取最新文件里、指定时刻之后的行", got)
    p.MP_LOG_GLOB = os.path.join(tmp, "nothing*")
    check(p.mp_log(since) is None, "mp_log: 没有日志文件时返回 None")
    check(renew._after_last(["a", "wx.login api invoke", "b", "c"], "wx.login api invoke") == ["b", "c"], "_after_last")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ======================= 二、platform_addr.py =======================
print("== 二、platform_addr.py")
tmp = tempfile.mkdtemp().replace("\\", "/")
try:
    conf = os.path.join(tmp, "platform.json")

    def write(text):
        with open(conf, "w", encoding="utf-8") as fh:
            fh.write(text)
        return conf

    os.environ["EV_PLATFORM_CONF"] = conf
    write('{"api_base": "%s"}' % NEW)
    check(platform_addr.api_base() == NEW and platform_addr.host() == "new.example", "正常的配置: 读出地址和主机名")
    for text, why in [('{"api_base": "http://x.example/a/"}', "不是 https"), ('{"api_base": "https://x.example/a"}', "末尾没有斜杠"),
                      ('{"api_base": "https://x.example/a/?q=1"}', "带查询串"), ('{"x": 1}', "没有 api_base"), ("not json", "不是 JSON")]:
        write(text)
        try:
            platform_addr.api_base()
            ok = False
        except RuntimeError:
            ok = True
        check(ok, "配置不对时报错: " + why)
    write('{"api_base": "http://127.0.0.1:18734/"}')
    check(platform_addr.api_base() == "http://127.0.0.1:18734/", "本机回环地址上的 http 放行(给自检的模拟平台用)")
    os.environ["EV_PLATFORM_CONF"] = os.path.join(tmp, "nope.json")
    try:
        platform_addr.api_base()
        ok = False
    except RuntimeError as e:
        ok = "没有配置文件" in str(e)
    check(ok, "配置文件不在时报错")
    os.environ.pop("EV_PLATFORM_CONF")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ======================= 三、platform_check.py =======================
print("== 三、platform_check.py")
APPID = platform_check.MP_APPID


def make_package(plain):
    """按加密规则造一个小程序包(与 decrypt 互为逆运算)"""
    key = hashlib.pbkdf2_hmac("sha1", APPID.encode(), b"saltiest", 1000, 32)
    enc = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-K", key.hex(), "-iv", platform_check.IV.hex(), "-nosalt", "-nopad"],
                         input=plain[:1023] + b"\x01", capture_output=True, check=True).stdout
    table = bytes(i ^ ord(APPID[-2]) for i in range(256))
    return b"V1MMWX" + enc + plain[1023:].translate(table)


def plain_with(*urls):
    return os.urandom(600) + b"".join(b'serverUrl:"%s"' % u.encode() for u in urls) + b"padding-padding-padding" * 20


tmp = tempfile.mkdtemp().replace("\\", "/")
try:
    users = os.path.join(tmp, "u1", "applet", "packages", APPID)
    os.makedirs(os.path.join(users, "57"))
    os.makedirs(os.path.join(users, "58"))
    os.makedirs(os.path.join(users, "abc"))
    p57 = os.path.join(users, "57", "__APP__.wxapkg")
    p58 = os.path.join(users, "58", "__APP__.wxapkg")
    plain57, plain58 = plain_with(OLD), plain_with(NEW)
    open(p57, "wb").write(make_package(plain57))
    open(p58, "wb").write(make_package(plain58))
    open(os.path.join(users, "abc", "__APP__.wxapkg"), "wb").write(b"V1MMWX" + b"\0" * 2000)

    check(platform_check.decrypt(make_package(plain58)) == plain58, "decrypt 与造包互为逆运算")
    check(platform_check.decrypt(open(p58, "rb").read()) == plain58, "decrypt 读文件")
    os.environ["EV_MP_PACKAGES"] = os.path.join(tmp)
    conf = os.path.join(tmp, "platform.json")
    os.environ["EV_PLATFORM_CONF"] = conf

    def setconf(url):
        with open(conf, "w", encoding="utf-8") as fh:
            json.dump({"api_base": url}, fh)

    setconf(OLD)
    info = platform_check.check()
    check(info.package == NEW and info.configured == OLD and info.version == 58
          and os.path.normcase(os.path.normpath(info.path)) == os.path.normcase(os.path.normpath(p58)),
          "检查: 取版本号最大的包(58), 读出地址, 忽略不是数字的目录", (info.package, info.version))
    setconf(NEW)
    check(platform_check.check().package == NEW, "检查: 地址一致")

    for urls, n in [((), 0), ((NEW, OLD), 2)]:
        open(p58, "wb").write(make_package(plain_with(*urls)))
        try:
            platform_check.check()
            ok, detail = False, ""
        except platform_check.CheckError as e:
            ok, detail = ("%d 次" % n) in str(e), str(e)
        check(ok, "包里地址出现 %d 次: 报错不猜" % n, detail)
    open(p58, "wb").write(b"XXXXXX" + b"\0" * 2000)
    try:
        platform_check.check()
        ok = False
    except platform_check.CheckError as e:
        ok = "开头不对" in str(e)
    check(ok, "包的开头不对: 报错")
    open(p58, "wb").write(make_package(plain58))
    os.environ["EV_MP_PACKAGES"] = os.path.join(tmp, "nobody")
    try:
        platform_check.check()
        ok = False
    except platform_check.CheckError as e:
        ok = "找不到小程序包" in str(e)
    check(ok, "找不到包: 报错")
    os.environ["EV_MP_PACKAGES"] = os.path.join(tmp)

    # 代替规则脚本的小程序: Windows 上是 .cmd, 别的系统上是带执行位的 .sh
    if os.name == "nt":
        fake_ipt = os.path.join(tmp, "iptables.cmd")
        open(fake_ipt, "w", encoding="utf-8", newline="\n").write("@echo off\r\necho fake-iptables 1.2.3.4\r\nexit /b 0\r\n")
    else:
        fake_ipt = os.path.join(tmp, "iptables.sh")
        open(fake_ipt, "w", encoding="utf-8", newline="\n").write("#!/bin/bash\necho 'fake-iptables 1.2.3.4'\nexit 0\n")
        os.chmod(fake_ipt, 0o755)
    platform_check.IPTABLES = fake_ipt
    os.environ["EV_IPTABLES"] = fake_ipt
    setconf(OLD)
    out = platform_check.apply(platform_check.check())
    with open(conf, encoding="utf-8") as fh:
        c = json.load(fh)
    check(c["api_base"] == NEW and "58 号版本" in c["note"] and "1.2.3.4" in out, "apply: 改配置(写明来源), 运行规则脚本", (c, out))

    r = subprocess.run([PY, "-I", os.path.join(HERE, "platform_check.py")], capture_output=True, text=True, encoding="utf-8", errors="replace")
    o = json.loads(r.stdout.strip().splitlines()[-1])
    check(r.returncode == 0 and o["changed"] is False and o["package"] == NEW, "命令行(不带 --apply): 只输出 JSON, 退出码 0", r.stdout[-200:])
    r = subprocess.run([PY, "-I", os.path.join(HERE, "platform_check.py"), "--apply"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    o = json.loads(r.stdout.strip().splitlines()[-1])
    check(r.returncode == 0 and "什么都没做" in o["applied"], "命令行 --apply: 地址没变时什么都不做")
    setconf(OLD)
    if os.name == "nt":
        open(fake_ipt, "w", encoding="utf-8", newline="\n").write("@echo off\r\necho boom\r\nexit /b 1\r\n")
    else:
        open(fake_ipt, "w", encoding="utf-8", newline="\n").write("#!/bin/bash\necho boom >&2\nexit 1\n")
    r = subprocess.run([PY, "-I", os.path.join(HERE, "platform_check.py"), "--apply"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    o = json.loads(r.stdout.strip().splitlines()[-1])
    with open(conf, encoding="utf-8") as fh:
        c = json.load(fh)
    check(r.returncode == 1 and "重装拦截规则没有成功" in o["error"] and c["api_base"] == NEW, "apply: 规则脚本失败 → 退出码 1、原因在 JSON 里(配置已改)", r.stdout[-200:])
    os.environ.pop("EV_MP_PACKAGES")
    os.environ.pop("EV_PLATFORM_CONF")
    os.environ.pop("EV_IPTABLES")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ======================= 四、netcheck.py =======================
print("== 四、netcheck.py")


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/ok":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(500)
            self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        body = b'{"code":"02","msg":"token"}' if self.path.startswith("/good/") else (b"not json" if self.path.startswith("/badjson/") else b"{}")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
base = "http://127.0.0.1:%d" % port
tmp = tempfile.mkdtemp().replace("\\", "/")
try:
    conf = os.path.join(tmp, "p.json")

    def setenv(refs, api):
        os.environ["EV_NETCHECK_REFS"] = json.dumps(refs)
        if api is None:
            # 指向一个不存在的文件。不能去掉这个环境变量: 那样会去读服务器上真实的配置(platform_addr.py 的默认路径)
            os.environ["EV_PLATFORM_CONF"] = os.path.join(tmp, "no-such-platform.json")
        else:
            with open(conf, "w", encoding="utf-8") as fh:
                json.dump({"api_base": api}, fh)
            os.environ["EV_PLATFORM_CONF"] = conf

    setenv([base + "/ok", base + "/closed"], base + "/good/")
    o = netcheck.check()
    check(o["internet"] == "ok" and o["platform"] == "ok" and any("code=02" in d for d in o["detail"]), "参照站点一个通、一个不通: 本机能上网; 平台正常", o)
    setenv([base + "/closed", base + "/also-closed"], base + "/good/")
    o = netcheck.check()
    check(o["internet"] == "fail" and o["platform"] == "ok", "参照站点都不通: 本机断网(平台这一项照常测)", o)
    setenv([base + "/ok"], base + "/badjson/")
    check(netcheck.check()["platform"] == "fail", "平台回了 200 但不是平常的 JSON: 平台不可达")
    setenv([base + "/ok"], base + "/down/")
    check(netcheck.check()["platform"] == "fail", "平台地址连不上: 平台不可达")
    setenv([base + "/ok"], None)
    o = netcheck.check()
    check(o["platform"] == "fail" and any("读不到平台的接口地址" in d for d in o["detail"]), "读不到平台地址: 平台这一项是 fail, 说明原因")
    del os.environ["EV_NETCHECK_REFS"]
finally:
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(tmp, ignore_errors=True)
    os.environ.pop("EV_PLATFORM_CONF", None)

# ======================= 五、notify.py =======================
print("== 五、notify.py")
tmp = tempfile.mkdtemp().replace("\\", "/")
try:
    conf = os.path.join(tmp, "n.json")
    os.environ["EV_NOTIFY_CONF"] = conf

    def cfg(**kw):
        with open(conf, "w", encoding="utf-8") as fh:
            json.dump(dict({"smtp_host": "mail.example", "smtp_port": 465, "user": "u@example", "password": "p@ss", "to": ["u@example", "v@example"]}, **kw), fh)

    class FakeSMTP:
        last = None
        auth = (235, b"ok")
        # smtplib.ehlo() 返回的样子: 每一行已经去掉了状态码和分隔符(照学校邮件服务器 2026-11-30 的真实应答写)
        mechs = b"mail.example\nPIPELINING\nSIZE 80240000\nVRFY\nETRN\nSTARTTLS\nAUTH PLAIN LOGIN\nAUTH=PLAIN LOGIN\nENHANCEDSTATUSCODES\n8BITMIME"

        def __init__(self, host, port, timeout=None):
            self.host, self.port, self.cmds, self.sent = host, port, [], []
            FakeSMTP.last = self

        def ehlo(self):
            return 250, self.mechs

        def docmd(self, c, a):
            self.cmds.append((c, a))
            return self.auth

        def send_message(self, msg):
            self.sent.append(msg)
            return {}

        def quit(self):
            pass

    real = notify.smtplib.SMTP_SSL
    notify.smtplib.SMTP_SSL = FakeSMTP
    try:
        cfg()
        n = notify.send("标题", "正文")
        f = FakeSMTP.last
        token = base64.b64decode(f.cmds[0][1].split()[1].encode()).decode()
        check(n == 2 and f.host == "mail.example" and f.port == 465 and token == "\0u@example\0p@ss" and f.sent[0]["Subject"] == "标题"
              and f.sent[0]["To"] == "u@example, v@example", "发信: SSL 连接, AUTH PLAIN 登录一次, 两个收件人")
        cfg()
        FakeSMTP.last = None
        FakeSMTP.auth = (535, b"auth failed")
        try:
            notify.send("s", "b")
            ok, detail = False, ""
        except RuntimeError as e:
            ok, detail = "拒绝了登录" in str(e) and "p@ss" not in str(e) and len(FakeSMTP.last.cmds) == 1, str(e)
        check(ok, "登录被拒: 报错里不带密码, 只登录了一次", detail)
        FakeSMTP.auth = (235, b"ok")
        FakeSMTP.last = None

        class NoPlain(FakeSMTP):
            mechs = b"mail.example\nPIPELINING\nAUTH LOGIN\nAUTH=LOGIN"

        saved = notify.smtplib.SMTP_SSL
        notify.smtplib.SMTP_SSL = NoPlain
        try:
            notify.send("s", "b")
            ok, detail = False, ""
        except RuntimeError as e:
            ok, detail = "不支持 AUTH PLAIN" in str(e) and "LOGIN" in str(e) and FakeSMTP.last.cmds == [], str(e)
        notify.smtplib.SMTP_SSL = saved
        check(ok, "服务器不支持 AUTH PLAIN: 报错并写明它支持什么, 不尝试登录", detail)

        class NoAuth(FakeSMTP):
            mechs = b"mail.example\nPIPELINING\nSIZE 80240000"

        notify.smtplib.SMTP_SSL = NoAuth
        try:
            notify.send("s", "b")
            ok, detail = False, ""
        except RuntimeError as e:
            ok, detail = "不支持 AUTH PLAIN" in str(e) and FakeSMTP.last.cmds == [], str(e)
        notify.smtplib.SMTP_SSL = saved
        check(ok, "服务器的应答里没有 AUTH 这一行: 报错, 不尝试登录", detail)
        cfg(to=[])
        try:
            notify.send("s", "b")
            ok = False
        except RuntimeError as e:
            ok = "缺少 to" in str(e)
        check(ok, "配置缺字段: 报错")
        os.environ["EV_NOTIFY_CONF"] = conf
        r = subprocess.run([PY, "-I", os.path.join(HERE, "notify.py"), "test"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        check(r.returncode == 1 and "缺少 to" in r.stdout, "命令行 test: 配置不全时退出码 1")
        cfg()
        os.environ["EV_NOTIFY_CONF"] = conf
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = notify.main(["test"])
        out = [buf.getvalue()]
        check(rc == 0 and "已发出，收件人 2 个" in out[0] and "p@ss" not in out[0] and FakeSMTP.last.sent[0]["Subject"] == "充电桩令牌服务：通知渠道测试",
              "命令行入口 test: 发出测试邮件, 输出里没有密码", out)
        r = subprocess.run([PY, "-I", os.path.join(HERE, "notify.py")], capture_output=True, text=True, encoding="utf-8", errors="replace")
        check(r.returncode == 1 and "用法" in r.stdout, "命令行不带 test: 只打印用法, 退出码 1")
        os.environ.pop("EV_NOTIFY_CONF")
        os.environ["EV_NOTIFY_CONF"] = os.path.join(tmp, "nope.json")
        try:
            notify.send("s", "b")
            ok = False
        except RuntimeError as e:
            ok = "没有发信配置" in str(e)
        os.environ.pop("EV_NOTIFY_CONF")
        check(ok, "配置文件不在: 报错")
    finally:
        notify.smtplib.SMTP_SSL = real
        os.environ.pop("EV_NOTIFY_CONF", None)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\nFAILED_CASES %d" % bad)
sys.exit(1 if bad else 0)
