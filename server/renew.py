#!/usr/bin/env python3
"""续期: 让充电小程序重新登录一次, 由 mitmproxy 截获新令牌并推送给令牌服务(capture.py、push_token.py)。
本文件只负责触发和判定结果。由 evcharge-renew.timer 每 20 分钟触发一次。

规则(用户 2026-11-30 定, 见契约文档第二章"续期"):
  定期更换  定时器(evcharge-renew.timer)每 20 分钟触发一次, 每一次触发都换令牌。不判断"离上一次成功多久了"
            (2026-11-30 实测: 加上"不到 20 分钟就跳过"的判断后, 因为令牌总比这一次运行开始晚十几秒写入, 每隔一次就被跳过,
            实际成了 40 分钟一换; 令牌 30 分钟过期, 每个周期有约 10 分钟没有可用令牌)
  出故障后  某一次更换失败 -> 马上再试一次 -> 还失败 -> 等 60 秒再试一次; 三次都失败才算这次故障成立
  失败之后  按证据分成两类(见 classify):
              网络波动(本机断网): 不计入失败, 不通知, 下一次 20 分钟照常
              真故障: 发一封邮件(带每一次的原因), 一个故障期间只发一次; 之后照常每 20 分钟一次
  自动检查  没截到令牌时, 读一遍服务器上最新的小程序包里的接口地址, 和配置文件比(见 platform_check.py)。
            不一样就改配置、重装拦截规则、立刻重试一次; 修好了发一封"平台换了地址, 已自动跟上"
  恢复      通知过的故障自己好了 -> 发一封"已恢复"

"成功"的标准: 换到了可用的令牌, 并且令牌服务确认收到了它(见 push_token.py)。
退出码是 systemd 判断成败的唯一依据: 0 = 令牌服务里是刚换到的可用令牌; 1 = 不是。

手动运行(排查问题、修完之后马上验证): systemctl start evcharge-renew.service, 和定时触发完全一样, 会换一次令牌。
所有"对外做事"的动作都在类 Ops 里; 自检(selftest_renew.py)用一个子类把它们全换成假的, 不碰服务器上的任何东西。
"""
import calendar
import glob
import json
import os
import re
import subprocess
import sys
import time
from collections import namedtuple

MAX_ATTEMPTS = 3                # 一次运行里最多试几次(第一次 + 两次重试)
RETRY_WAITS = (0, 60)           # 第 1 次失败后马上重试(一次尝试本身要 20 多秒); 第 2 次失败后等 60 秒
PROBLEMS = (RuntimeError, OSError, ValueError, subprocess.SubprocessError)

Outcome = namedtuple("Outcome", "kind code detail auto_fixed")   # kind: ok / network / real


class Ops:
    """对外的动作: 点开小程序、推送、连通性检查、自动检查地址、读日志、发通知、存状态"""

    HERE = os.path.dirname(os.path.abspath(__file__))       # 服务器上是 /opt/evcharge; 所有脚本都在这一个目录里
    POKE = ["bash", os.path.join(HERE, "poke.sh")]
    TOKEN_STATE = os.path.join(HERE, "data", "last_token.json")
    RENEW_STATE = os.path.join(HERE, "data", "renew_state.json")
    NETCHECK = ["runuser", "-u", "mitm", "--", "/usr/bin/python3", os.path.join(HERE, "netcheck.py")]
    ADDR_CHECK = ["/usr/bin/python3", os.path.join(HERE, "platform_check.py")]
    MP_LOG_GLOB = "/home/wxuser/.xwechat/radium/users/*/applet/local/wx4585a754e4a51df5/usr/miniprogramLog/log*"
    MP_TS = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2}) (\d{1,2}):(\d{1,2}):(\d{1,2}) (.*)$")

    def now(self):
        return time.time()

    def sleep(self, sec):
        time.sleep(sec)

    def log(self, msg):
        print(msg, flush=True)

    def load_state(self):
        try:
            with open(self.RENEW_STATE, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {"notified": False}

    def save_state(self, st):
        tmp = self.RENEW_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f)
            f.write("\n")
        os.replace(tmp, self.RENEW_STATE)

    def read_token(self):
        try:
            with open(self.TOKEN_STATE, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def push(self):
        sys.path.insert(0, self.HERE)
        import push_token
        return push_token.attempt()

    def poke(self):
        r = subprocess.run(self.POKE, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
        return r.returncode, (r.stdout + r.stderr).strip()

    def netcheck(self):
        r = subprocess.run(self.NETCHECK, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def addr_check(self):
        r = subprocess.run(self.ADDR_CHECK, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        o = json.loads(r.stdout.strip().splitlines()[-1])
        if r.returncode != 0 or "error" in o:
            raise RuntimeError(o.get("error") or "platform_check.py 退出码 %d" % r.returncode)
        return o

    def addr_apply(self):
        r = subprocess.run(self.ADDR_CHECK + ["--apply"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180)
        o = json.loads(r.stdout.strip().splitlines()[-1])
        if r.returncode != 0 or "error" in o:
            raise RuntimeError(o.get("error") or "platform_check.py --apply 退出码 %d" % r.returncode)
        return o.get("applied", "")

    def mp_log(self, since):
        """小程序自己的日志里, since 之后写的那几行(UTC)。取最新的那个日志文件(它会轮转)。读不到返回 None"""
        files = [p for p in glob.glob(self.MP_LOG_GLOB) if os.path.isfile(p)]
        if not files:
            return None
        with open(max(files, key=os.path.getmtime), encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        out = []
        for line in lines:
            m = self.MP_TS.match(line)
            if not m:
                continue
            y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
            if calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)) >= since - 2:
                out.append(m.group(7))
        return out

    def mitm_log(self, since):
        """代理程序 since 之后的日志里, 与令牌有关的那几行。读不到返回 None"""
        r = subprocess.run(["journalctl", "-u", "evcharge-mitm", "--since", "@%d" % int(since - 1), "--no-pager", "-o", "cat"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if r.returncode != 0:
            return None
        keys = ("capture ", "captured", "NOT usable", "userAuthorization")
        return [l for l in r.stdout.splitlines() if any(k in l for k in keys)][-20:]

    def notify(self, subject, body):
        sys.path.insert(0, self.HERE)
        import notify
        return notify.send(subject, body)


def _tail(text, n=6):
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return " | ".join(lines[-n:])[:400]


def _net(net):
    return "本机能上网=%s, 平台=%s; %s" % (net.get("internet"), net.get("platform"), "; ".join(net.get("detail") or [])[:300])


def _after_last(lines, key):
    """lines 里最后一次出现 key 之后的那几行"""
    lines = lines or []
    idx = max([i for i, l in enumerate(lines) if key in l] or [-1])
    return lines[idx + 1:] if idx >= 0 else []


def _changed(before, tok):
    """记录文件里的令牌换成了另一个。只比 openId 和 authorization, 不看时间, 不依赖时钟。
    (平台每次登录都发新的令牌并作废上一个, 所以"截到了"就是"换成了另一个"。早先按令牌的写入时间判断, 时钟一回跳就会判错;
    2026-11-30 本机的 Linux 子系统就出现过 2 秒里时钟回跳 1 秒)"""
    if not tok or not tok.get("authorization"):
        return False
    return before is None or (tok.get("openId"), tok.get("authorization")) != (before.get("openId"), before.get("authorization"))


def attempt(ops):
    """让小程序登录一次, 收集证据(见 classify 用到的字段)"""
    t0 = ops.now()
    before = ops.read_token()            # 这一次尝试之前记录文件里的令牌
    rc, out = ops.poke()
    m = re.search(r"^RESULT=(\S+)", out or "", re.M)
    ev = {"poke_rc": rc, "poke_out": out, "poke_result": m.group(1) if m else None, "auto_fixed": False,
          "addr": None, "addr_error": None, "tok": None, "mp_log": None, "mitm_log": None}
    tok = ops.read_token()
    if rc != 0 or _changed(before, tok):
        ev["tok"] = tok if _changed(before, tok) else None
        return ev
    # 没截到: 自动检查小程序包里的接口地址
    try:
        a = ops.addr_check()
        ev["addr"] = a
        if a.get("changed"):
            ops.addr_apply()
            ev["auto_fixed"] = True
            ops.log("  小程序包(%s 号版本)里的接口地址是 %s, 配置里是 %s: 已改配置、重装拦截规则, 立刻重试"
                    % (a.get("version"), a.get("package"), a.get("configured")))
            t0 = ops.now()
            before = tok
            rc, out = ops.poke()
            m = re.search(r"^RESULT=(\S+)", out or "", re.M)
            ev.update(poke_rc=rc, poke_out=out, poke_result=m.group(1) if m else None)
            tok = ops.read_token()
            if rc != 0 or _changed(before, tok):
                ev["tok"] = tok if _changed(before, tok) else None
                return ev
    except PROBLEMS as e:
        ev["addr_error"] = "%s: %s" % (type(e).__name__, str(e)[:200])
    ev["mp_log"] = ops.mp_log(t0)
    ev["mitm_log"] = ops.mitm_log(t0)
    return ev


def _by_net(net):
    """按连通性检查的结果归类: 本机不能上网是网络波动, 能上网但平台不通是真故障; 都通时返回 None(要看别的证据)"""
    if net.get("internet") != "ok":
        return Outcome("network", "local_network_down", _net(net), False)
    if net.get("platform") != "ok":
        return Outcome("real", "platform_unreachable", _net(net), False)
    return None


def classify(ops, ev):
    """按证据给一次尝试的结果归类。返回 Outcome: kind 是 ok / network / real"""
    tok = ev["tok"]
    if tok is not None:
        ops.log("  验证: code=%s %s" % (tok.get("probe_code"), tok.get("probe_msg")))    # 代理程序截获时的验证结果, 见 token_probe.py
        if tok.get("probe_code") == "00":
            r = ops.push()            # 确认令牌服务里就是它(推送线程通常已经推过, 已经推过的立刻返回)
            ops.log("  push: " + r.message)
            if r.ok:
                fixed = ""
                if ev["auto_fixed"] and ev.get("addr"):
                    a = ev["addr"]
                    fixed = "(接口地址 %s -> %s, 小程序包 %s 号版本; " % (a.get("configured"), a.get("package"), a.get("version")) + r.message + ")"
                return Outcome("ok", "renewed_ok", fixed or r.message, ev["auto_fixed"])
            return Outcome("real", "push_failed", r.message, False)
        if tok.get("probe_code") == "ERR":
            return _by_net(ops.netcheck()) or Outcome("real", "probe_error",
                                                      "截到了令牌, 但验证它的时候出了错, 而此刻本机和平台都通: %s" % tok.get("probe_msg"), False)
        return Outcome("real", "token_not_usable",
                       "平台说这个令牌不能用: code=%s %s" % (tok.get("probe_code"), tok.get("probe_msg")), False)
    if ev["poke_rc"] != 0:
        return Outcome("real", ev["poke_result"] or "poke_exit_%d" % ev["poke_rc"], _tail(ev["poke_out"]), False)
    if ev["addr_error"]:
        return Outcome("real", "address_check_failed", ev["addr_error"], False)
    # 没截到令牌: 连通性是第一手证据。2026-11-30 断网演练: 本机断网时代理连不上平台, 小程序的登录请求先是挂着
    # (10 秒后被客户端断开、自己重试), 那时它的日志里还没有失败的记录, 只认日志会判成"没有截到登录请求"的真故障。
    first = _by_net(ops.netcheck())
    if first is not None:
        return first
    mitm, mp = ev["mitm_log"] or [], ev["mp_log"]
    rejected = [l for l in mitm if "userAuthorization 返回 code=" in l]
    if rejected:
        return Outcome("real", "platform_rejected_login", rejected[-1][-200:], False)
    if any("request:ok" in l for l in _after_last(mp, "wx.login api invoke")):
        return Outcome("real", "request_bypassed_proxy",
                       "小程序的登录请求发出并成功了, 代理没有看到它; 小程序包里的地址没有变: 检查拦截规则", False)
    fails = [l for l in (mp or []) if "login:fail" in l or "request:fail" in l]
    if fails:
        return Outcome("real", "mini_program_login_failed", fails[-1][-200:], False)
    if mp is None:
        return Outcome("real", "not_captured", "没有截到登录请求, 也读不到小程序自己的日志", False)
    if not any("wx.login" in l for l in mp):
        return Outcome("real", "mini_program_no_login", "小程序这次打开之后没有调用登录", False)
    return Outcome("real", "not_captured", "没有截到登录请求, 小程序自己的日志里也没有失败的记录", False)


def _beijing(now):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now + 8 * 3600))


NAMES = {"local_network_down": "本机断网", "platform_unreachable": "平台不可达", "probe_error": "验证令牌时出错",
         "token_not_usable": "换到的令牌不能用", "push_failed": "推送不进令牌服务", "address_check_failed": "自动检查地址失败",
         "platform_rejected_login": "平台拒绝了登录", "request_bypassed_proxy": "登录请求没有经过代理",
         "mini_program_login_failed": "小程序的登录或请求失败", "mini_program_no_login": "小程序没有调用登录",
         "not_captured": "没有截到登录请求", "wechat_not_logged_in": "微信没有登录", "mp_entry_not_found": "找不到小程序条目",
         "blocking_window": "有别的窗口挡着", "no_main_window": "找不到微信主窗口", "renew_internal_error": "续期脚本自己出错了"}


def _failure_body(ops, outcomes, age):
    lines = ["换令牌连续 %d 次都没有成功(北京时间 %s)。上一次成功是 %d 分钟前。"
             % (len(outcomes), _beijing(ops.now()), int((age or 0) // 60)),
             "", "每一次的结果:"]
    for i, o in enumerate(outcomes, 1):
        lines.append("  第 %d 次: %s%s" % (i, NAMES.get(o.code, o.code), (" -- " + o.detail) if o.detail else ""))
    lines += ["", "之后服务器仍然每 20 分钟试一次, 恢复以后会再发一封\"已恢复\"。",
              "排查用的命令见 docs/事故复盘与机制契约.md 第八章\"服务器上的运维命令\"。"]
    return "\n".join(lines)


def run(ops):
    st = ops.load_state()
    if not isinstance(st, dict) or "notified" not in st:
        st = {"notified": False}
    tok = ops.read_token()
    age = None if tok is None else ops.now() - tok.get("ts", 0) / 1000     # 只用在故障通知里
    outcomes = []
    for i in range(MAX_ATTEMPTS):
        if i:
            ops.sleep(RETRY_WAITS[i - 1])
        ops.log("== 第 %d 次(共 %d 次)" % (i + 1, MAX_ATTEMPTS))
        try:
            ev = attempt(ops)
            if ev["poke_out"]:
                ops.log("\n".join("  poke: " + l for l in ev["poke_out"].splitlines()[-12:]))
            o = classify(ops, ev)
        except PROBLEMS as e:
            # 收集证据、判断结果这一步自己出了错: 算一次真故障, 不悄悄放过
            o = Outcome("real", "renew_internal_error", "%s: %s" % (type(e).__name__, str(e)[:200]), False)
        outcomes.append(o)
        ops.log("  结果: %s %s%s" % (o.kind, o.code, (" -- " + o.detail) if o.kind != "ok" and o.detail else ""))
        if o.kind == "ok":
            break

    last = outcomes[-1]
    if last.kind == "ok":
        if last.auto_fixed:
            try:
                ops.notify("充电桩令牌：平台换了地址，已自动跟上",
                           "服务器上更新的小程序用了新的接口地址, 已改配置并重装拦截规则, 令牌已经恢复(北京时间 %s)。\n%s"
                           % (_beijing(ops.now()), last.detail))
            except Exception as e:
                ops.log("  通知没有发出去(平台换了地址): %s" % e)
        if st["notified"]:
            try:
                ops.notify("充电桩令牌：已恢复", "换令牌恢复了(北京时间 %s), 令牌服务里是新的可用令牌。" % _beijing(ops.now()))
            except Exception as e:
                ops.log("  通知没有发出去(已恢复): %s" % e)
            else:
                st["notified"] = False
                ops.log("  已发通知: 已恢复")
                ops.save_state(st)
        ops.log("RESULT=renewed_ok")
        return 0
    if last.kind == "network":
        ops.log("RESULT=network %s -- %s。本机断网: 不计入失败, 不通知" % (last.code, last.detail))
        return 1

    if not st["notified"]:
        try:
            ops.notify("充电桩令牌：连续 %d 次换令牌失败" % MAX_ATTEMPTS, _failure_body(ops, outcomes, age))
        except Exception as e:
            ops.log("  通知没有发出去, 下一次仍然失败时会再试: %s" % e)
        else:
            st["notified"] = True
            ops.save_state(st)
            ops.log("  已发通知: 连续 %d 次失败" % MAX_ATTEMPTS)
    ops.log("RESULT=failed %s -- %s" % (last.code, last.detail))
    return 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv:                                   # 手动运行用 systemctl start evcharge-renew.service, 不带参数
        print(__doc__)
        return 2
    for s in (sys.stdout, sys.stderr):        # systemd 里没有字符集设置时, 默认的输出编码不是 UTF-8
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    try:
        return run(Ops())
    except Exception as e:
        print("续期脚本自己出错了: %s: %s" % (type(e).__name__, str(e)[:300]), flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
