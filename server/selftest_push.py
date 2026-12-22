"""push_token.py、capture.py(推送部分)、renew.py(接上真实的 push_token)的本地回归。

用一个模拟的令牌服务(本机随机端口上的一个小 HTTP 服务)测, 不连真实的令牌服务, 也不连平台。
只能在 Linux 上运行(push_token.py 用了文件锁); 在 WSL 或服务器上运行, 不需要任何密钥文件(密钥在测试里换成测试密钥):
    python3 selftest_push.py [这些脚本所在的目录: push_token.py、access_key.py、platform_addr.py、token_probe.py、capture.py、renew.py]
"""
import http.server
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types

HERE = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import push_token  # noqa: E402
import platform_addr  # noqa: E402
import token_probe  # noqa: E402     # capture.py 从 token_probe.py 拿 probe(这里会把它换成不连平台的假函数)

KEY = "selftest-key-0123456789"
TMP = tempfile.mkdtemp(prefix="evcharge_selftest_push_")
import atexit  # noqa: E402
import shutil  # noqa: E402
push_token.STATE = os.path.join(TMP, "last_token.json")
push_token.LOCK = os.path.join(TMP, "last_token.lock")
push_token.KEY = KEY
n = 0


def ok(cond, name):
    global n
    n += 1
    if not cond:
        raise AssertionError("第 %d 项失败: %s" % (n, name))
    print("ok %2d %s" % (n, name))


def state():
    with open(push_token.STATE, encoding="utf-8") as f:
        return json.load(f)


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _cleanup():
    """退出时删临时目录(通过还是中途失败都做)。capture.py 的推送线程不会自己停, 退出时它常常还排着重试: 最后一项故意让令牌服务
    不可用, 留下一个待推送的令牌, 它每 RETRY_SEC 秒试一次, 试的时候往这个目录里写记录。直接删目录会和它撞上——它刚建好
    last_token.json.tmp、还没改名, 目录里的东西就被删了, 它接着写的那个文件留了下来, 目录也就删不掉(2026-12-05 CI 上抓到过
    这样的目录, 里面只有 last_token.json.tmp; 本机 WSL 的 /tmp 里以前清出过 17 个同样的目录)。所以先让它没事可做:
    把它每一轮要做的两件事换成空操作, 叫醒它, 等它报完这一轮(手上没做完的那一轮做完也会报), 之后它只会停在等待上"""
    cap = sys.modules.get("capture")
    if cap is not None:
        done = []
        cap._say = lambda m: done.append(m)
        cap._reverify = lambda: None
        push_token.attempt = lambda: push_token.Result(False, True, "自检结束")
        cap._wake.set()
        if not wait_until(lambda: done, 15):     # 手上那一轮最多卡在两个 HTTP 请求上, 各等 push_token.TIMEOUT 秒
            print("推送线程 15 秒内没有停下来, 临时目录没有删:", TMP, file=sys.stderr)
            return
    shutil.rmtree(TMP, True)
    if os.path.exists(TMP):
        print("临时目录没有删干净:", TMP, sorted(os.listdir(TMP)), file=sys.stderr)


atexit.register(_cleanup)


# ---------- 模拟的令牌服务 ----------
class Store(http.server.BaseHTTPRequestHandler):
    mode = "ok"            # ok / http503 / garbage / noaccept / amnesia / swap
    seen = []              # 收到的请求 (方法, 路径不含查询串)
    held = None            # 服务里"存着"的令牌
    on_update = None       # 处理 /update 时先调用它(用来模拟"推送期间文件里换了令牌")

    def log_message(self, *args):
        pass

    def _send(self, code, text):
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _key_ok(self):
        return ("key=" + KEY) in self.path

    def do_GET(self):
        Store.seen.append(("GET", self.path.split("?")[0]))
        if Store.mode == "http503" or not self._key_ok():
            return self._send(503 if Store.mode == "http503" else 403, '{"ok": false}')
        if Store.held is None:
            return self._send(503, '{"ok": false, "msg": "尚无令牌"}')
        self._send(200, json.dumps(dict({"ok": True}, **Store.held)))

    def do_POST(self):
        Store.seen.append(("POST", self.path.split("?")[0]))
        if Store.mode == "http503" or not self._key_ok():
            return self._send(503 if Store.mode == "http503" else 403, '{"ok": false}')
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode())
        if Store.on_update is not None:
            Store.on_update()
        if Store.mode == "garbage":
            return self._send(200, "<html>not json</html>")
        if Store.mode == "noaccept":
            return self._send(200, '{"ok": false}')
        if not (body.get("openId") and body.get("authorization")):
            return self._send(400, '{"ok": false}')
        if Store.mode != "amnesia":
            Store.held = {"openId": body["openId"], "authorization": body["authorization"], "time": 1}
        self._send(200, '{"ok": true}')


def store_start():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Store)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def closed_port():
    srv, base = store_start()
    srv.shutdown()
    srv.server_close()
    return base


CLI = os.path.join(TMP, "push_cli.py")


def use_store(base):
    """之后所有推送都发到 base。命令行方式用的包装脚本也跟着改"""
    push_token.BASE = base
    with open(CLI, "w", encoding="utf-8") as f:
        f.write(
            "import sys, time\n"
            "sys.path.insert(0, %r)\n"
            "import push_token\n"
            "push_token.STATE = %r\npush_token.LOCK = %r\npush_token.BASE = %r\npush_token.KEY = %r\n"
            "a = sys.argv[1:]\n"
            "if a and a[0] == '--hold':\n"        # 拿着锁睡一会儿, 用来测另一个进程会等; 打印拿到锁、释放锁的时刻
            "    import fcntl\n"
            "    fd = open(push_token.LOCK, 'r+')\n"
            "    fcntl.flock(fd, fcntl.LOCK_EX)\n"
            "    print('locked %%r' %% time.monotonic(), flush=True)\n"
            "    time.sleep(float(a[1]))\n"
            "    print('released %%r' %% time.monotonic(), flush=True)\n"
            "    sys.exit(0)\n"
            "if a and a[0] == '--record':\n"      # 模拟 capture.py 记录一个新令牌
            "    tok = 'tok-' + a[2]\n"
            "    push_token.record_token('oid', tok, '00' if a[1] == 'usable' else '400', '模拟')\n"
            "    print(tok)\n"
            "    sys.exit(0)\n"
            "sys.exit(push_token.main())\n"
            % (HERE, push_token.STATE, push_token.LOCK, base, KEY))


def cli(*args, timeout=30):
    p = subprocess.run([sys.executable, CLI] + list(args), capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def reset():
    Store.mode = "ok"
    Store.seen = []
    Store.held = None
    Store.on_update = None
    for f in (push_token.STATE, push_token.LOCK):
        try:
            os.remove(f)
        except FileNotFoundError:
            pass


def requests():
    return list(Store.seen)


print("临时目录:", TMP)
srv, BASE = store_start()
DOWN = closed_port()
use_store(BASE)
messages = []        # 所有返回过的说明文字, 最后统一检查里面没有密钥

# ---------- push_token.attempt() ----------
reset()
push_token.record_token("oid", "tok-A", "00", "查询成功")
ok(state()["pushed"] is False and state()["push_tries"] == 0, "记录新令牌后: pushed 是 false, 尝试次数 0")
ts_before = state()["ts"]
r = push_token.attempt(); messages.append(r.message)
ok(r.pending is False and r.ok is True, "令牌服务正常: 推送成功")
s = state()
ok(s["pushed"] is True and s["push_tries"] == 1 and s.get("pushed_at") and "push_error" not in s,
   "成功后: pushed 是 true, 尝试次数 1, 有推送时间, 没有失败原因")
ok(s["authorization"] == "tok-A" and s["ts"] == ts_before, "记结果不改令牌和换令牌的时间")
ok(Store.held["authorization"] == "tok-A", "令牌服务里存的是这个令牌")
ok(requests() == [("POST", "/update"), ("GET", "/token")], "一次推送发了两个请求: 先 /update, 再 /token 核对")
r = push_token.attempt(); messages.append(r.message)
ok(r.ok is True and len(requests()) == 2, "已经推送过的再调用: 不发请求")

reset(); use_store(DOWN)
push_token.record_token("oid", "tok-A", "00", "查询成功")
r = push_token.attempt(); messages.append(r.message)
ok(r.pending is True and r.ok is False and "连不上令牌服务" in r.message, "令牌服务不可用: 报告失败, 并且还有待推送的令牌")
s = state()
ok(s["pushed"] is False and s["push_tries"] == 1 and "连不上" in s["push_error"], "失败后: pushed 是 false, 写明原因")
r = push_token.attempt()
ok(state()["push_tries"] == 2, "再失败一次: 尝试次数变成 2")
use_store(BASE)
r = push_token.attempt(); messages.append(r.message)
ok(r.ok is True and state()["pushed"] is True and state()["push_tries"] == 3 and "push_error" not in state(),
   "令牌服务恢复后: 第 3 次尝试成功, 失败原因被删掉")

for mode, word in (("http503", "HTTP 503"), ("garbage", "不是 JSON"), ("noaccept", "没有接受")):
    reset(); Store.mode = mode
    push_token.record_token("oid", "tok-B", "00", "查询成功")
    r = push_token.attempt(); messages.append(r.message)
    ok(not r.ok and word in r.message and not state()["pushed"], "令牌服务 %s: 报告失败(%s)" % (mode, word))

reset(); use_store(BASE)
push_token.record_token("oid", "tok-B", "00", "查询成功")
real_key = push_token.KEY
push_token.KEY = "wrong-key"
r = push_token.attempt(); messages.append(r.message)
push_token.KEY = real_key
ok(not r.ok and "HTTP 403" in r.message, "密钥不对: 报告 HTTP 403")

reset(); Store.mode = "amnesia"
Store.held = {"openId": "oid", "authorization": "tok-OLD", "time": 1}
push_token.record_token("oid", "tok-NEW", "00", "查询成功")
r = push_token.attempt(); messages.append(r.message)
ok(not r.ok and "读回来的不是刚推送的令牌" in r.message and not state()["pushed"],
   "令牌服务说收到了但读回来是别的令牌: 不算成功")

reset()
before = len(requests())
push_token.record_token("oid", "tok-X", "400", "用户不存在或已注销")
r = push_token.attempt(); messages.append(r.message)
ok(not r.ok and not r.pending and "不可用" in r.message and len(requests()) == before,
   "不可用的令牌: 不推送, 也不算有待推送的令牌")

reset()
legacy = {"openId": "oid", "authorization": "tok-LEGACY", "ts": int(time.time() * 1000), "probe_code": "00", "probe_msg": "ok"}
json.dump(legacy, open(push_token.STATE, "w"))
r = push_token.attempt(); messages.append(r.message)
ok(r.ok and state()["pushed"] is True and Store.held["authorization"] == "tok-LEGACY",
   "旧格式的记录(没有 pushed 字段): 按没有推送处理, 再推一次")

reset()
r = push_token.attempt(); messages.append(r.message)
ok(r.ok and not r.pending and "没有 last_token.json" in r.message, "没有记录文件: 没有可推送的, 不算失败")


def swap_now():
    """模拟推送还在进行时 capture.py 记录了另一个令牌(在令牌服务的处理线程里被调用)"""
    Store.on_update = None
    push_token.record_token("oid", "tok-SECOND", "00", "ok")


reset()
Store.on_update = swap_now
Store.held = {"openId": "oid", "authorization": "tok-BEFORE", "time": 1}
push_token.record_token("oid", "tok-FIRST", "00", "查询成功")
r = push_token.attempt(); messages.append(r.message)
ok(r.pending is True and r.ok is False and "换成了新的令牌" in r.message, "推送期间文件里换了令牌: 报告还有新令牌待推送")
ok(state()["authorization"] == "tok-SECOND" and state()["pushed"] is False and state()["push_tries"] == 0,
   "推送期间文件里换了令牌: 旧令牌的结果不记到新令牌上")
r = push_token.attempt(); messages.append(r.message)
ok(r.ok and Store.held["authorization"] == "tok-SECOND", "接着再调用一次: 推的是文件里现在的令牌")

reset()
push_token.record_token("oid", "tok-C", "00", "查询成功")
procs = [subprocess.Popen([sys.executable, CLI], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(8)]
outs = [p.communicate() for p in procs]
codes = [p.returncode for p in procs]
messages += [o[0].strip() for o in outs]
ok(all(c == 0 for c in codes), "8 个进程同时推送: 全部正常结束")
s = state()
ok(s["pushed"] is True and 1 <= s.get("push_tries", 0) <= 8, "8 个进程同时推送: 文件完好, pushed 是 true, 尝试次数 1~8 (实际 %d)" % s.get("push_tries", 0))
ok(Store.held["authorization"] == "tok-C", "8 个进程同时推送: 令牌服务里是这个令牌")
ok(not os.path.exists(push_token.STATE + ".tmp"), "没有留下临时文件")

reset()
push_token.record_token("oid", "tok-D", "00", "查询成功")
holder = subprocess.Popen([sys.executable, CLI, "--hold", "2"], stdout=subprocess.PIPE, text=True)
t_lock = float(holder.stdout.readline().split()[1])       # 等它拿到锁
r = push_token.attempt(); messages.append(r.message)
t_done = time.monotonic()                                  # attempt() 返回的时刻
t_rel = float(holder.stdout.read().split()[1])            # 它释放锁的时刻
holder.wait()
# 证明"等过"的办法是比时刻: 推送返回的时刻不早于锁被释放的时刻。用单调时钟(同一台机器上各个进程共用): 墙钟会回跳——
# 2026-11-30 本机的 Linux 子系统里, 持有者 sleep(2) 前后用墙钟量出来只差 0.7 秒, 两种按墙钟写的断言都这样失败过
ok(r.ok and t_rel - t_lock >= 1.5 and t_done >= t_rel - 0.05,
   "别的进程拿着锁时会等它释放 (它持锁 %.1f 秒; 推送在它释放之后 %.2f 秒返回)" % (t_rel - t_lock, t_done - t_rel))

reset()
push_token.record_token("oid", "tok-E", "00", "查询成功")
rc, out = cli(); messages.append(out)
ok(rc == 0 and "推送成功" in out, "命令行方式: 推送成功, 退出码 0")
rc, out = cli(); messages.append(out)
ok(rc == 0 and "已经推送过" in out, "命令行方式: 已推送过的退出码 0")
reset(); use_store(DOWN)
push_token.record_token("oid", "tok-E", "00", "查询成功")
rc, out = cli(); messages.append(out)
ok(rc == 1 and "连不上" in out, "命令行方式: 推送失败, 退出码 1")
reset(); use_store(BASE)
push_token.record_token("oid", "tok-E", "400", "x")
rc, out = cli(); messages.append(out)
ok(rc == 1 and "不可用" in out, "命令行方式: 令牌不可用, 退出码 1")
use_store(BASE)

reset()
if os.geteuid() == 0:
    import pwd
    mitm = pwd.getpwnam("mitm")
    push_token.record_token("oid", "tok-F", "00", "查询成功")
    os.chown(push_token.STATE, mitm.pw_uid, mitm.pw_gid)
    os.chmod(push_token.STATE, 0o640)
    push_token.attempt()
    st = os.stat(push_token.STATE)
    ok(st.st_uid == mitm.pw_uid and stat.S_IMODE(st.st_mode) == 0o640,
       "以 root 身份改写文件后, 文件仍属于 mitm, 权限不变")
else:
    print("    (不是 root, 跳过\"所有者保持不变\"这一项)")

ok(all(KEY not in m for m in messages), "所有说明文字里都没有密钥")

# ---------- 读密钥、读记录、把重新验证的结果写回记录 ----------
import access_key  # noqa: E402

reset()
kf = os.path.join(TMP, "secrets.json")
saved_file = access_key.FILE                     # 平时读的是脚本所在目录里的那一份; 这里换成临时文件来测各种情况
access_key.FILE = kf
open(kf, "w").write('{"token_key": "abc123def456"}\n')
ok(access_key.load() == "abc123def456", "access_key.load: 从 secrets.json 里读出 token_key")
open(kf, "w").write('{"other": 1}\n')
ok(access_key.load() == "", "access_key.load: 文件里没有 token_key 时返回空串")
open(kf, "w").write('{not json')
try:
    access_key.load()
    raised = ""
except ValueError as e:
    raised = str(e)
ok("JSON" in raised, "access_key.load: 文件不是合法的 JSON 时报错(不猜)", )
access_key.FILE = os.path.join(TMP, "no_such_secrets.json")
ok(access_key.load() == "", "access_key.load: 文件不存在时返回空串, 不抛异常")
access_key.FILE = saved_file

reset()
saved_key = push_token.KEY
push_token.KEY = ""
push_token.record_token("oid", "tok-Z", "00", "ok")
before = len(requests())
try:
    push_token.push("oid", "tok-Z")
    raised = ""
except push_token.PushError as e:
    raised = str(e)
ok("读不到令牌服务的密钥" in raised and len(requests()) == before, "KEY 是空的: push 报出原因, 一个请求都不发")
push_token.KEY = saved_key

reset()
ok(push_token.peek_state() is None, "peek_state: 没有记录文件时返回 None")
push_token.record_token("oid", "tok-N", "ERR", "timeout")
st = push_token.peek_state()
ok(st["authorization"] == "tok-N" and st["probe_code"] == "ERR", "peek_state: 返回记录的内容")
ok(push_token.set_probe_result("oid", "tok-OTHER", "00", "ok") is False and state()["probe_code"] == "ERR",
   "set_probe_result: 令牌对不上时不写")
ok(push_token.set_probe_result("oid", "tok-N", "00", "ok") is True, "set_probe_result: 令牌对得上时写入")
st = state()
ok(st["probe_code"] == "00" and st["pushed"] is False and "push_error" not in st, "重新验成之后: 记录变成可用、待推送")
push_token.record_token("oid", "tok-M", "ERR", "timeout")
push_token.set_probe_result("oid", "tok-M", "400", "用户不存在或已注销")
st = state()
ok(st["probe_code"] == "400" and st["pushed"] is False and "不可用" in st["push_error"], "重新验之后还是不能用: 写明原因")

# ---------- capture.py 的推送线程 ----------
for name in ("mitmproxy", "mitmproxy.ctx", "mitmproxy.http"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["mitmproxy"].ctx = sys.modules["mitmproxy.ctx"]
sys.modules["mitmproxy"].http = sys.modules["mitmproxy.http"]


class _Log:
    lines = []

    def info(self, m): self.lines.append(("info", m))
    def warn(self, m): self.lines.append(("warn", m))
    def error(self, m): self.lines.append(("error", m))


sys.modules["mitmproxy.ctx"].log = _Log()
sys.modules["mitmproxy.http"].HTTPFlow = object
# 导入 capture.py 的那一刻推送线程就启动了。事先放一个没推送成功的旧格式记录, 看它启动时会不会推
reset()
json.dump(legacy, open(push_token.STATE, "w"))
sys.path.insert(0, HERE)
import capture  # noqa: E402

capture.RETRY_SEC = 0.4
said = []
capture._say = lambda m: said.append(m)
capture.probe = lambda openid, token: ("00", "查询成功")      # 不连平台


class Resp:
    def __init__(self, text):
        self._text = text

    def get_text(self):
        return self._text

    status_code = 200


class Flow:
    def __init__(self, token):
        self.request = types.SimpleNamespace(pretty_url="https://mini.99cda.com/cda-mini-program/userAuthorization.do")
        self.response = Resp(json.dumps({"code": "00", "data": {"openId": "oid", "authorization": token}}))


ok(wait_until(lambda: state().get("pushed") is True), "推送线程启动时: 文件里有没推送成功的令牌, 启动时就推一次")

reset(); said.clear()
capture.response(Flow("tok-G"))
ok(state()["authorization"] == "tok-G" and state()["pushed"] is False, "截获新令牌: 先记进文件, pushed 是 false")
ok(wait_until(lambda: state().get("pushed") is True, 3), "截获新令牌后立刻推送: 3 秒内推送成功")
ok(Store.held["authorization"] == "tok-G", "令牌服务里是刚截获的令牌")

reset(); said.clear(); use_store(DOWN)
capture.response(Flow("tok-H"))
ok(wait_until(lambda: state().get("push_tries", 0) >= 2, 5), "令牌服务不可用: 推送线程自动重试(第 2 次尝试在 5 秒内)")
ok(state()["pushed"] is False and "连不上" in state()["push_error"], "重试期间: 文件里仍是待推送, 原因写明")
use_store(BASE)
ok(wait_until(lambda: state().get("pushed") is True, 5), "令牌服务恢复后: 推送线程在下一次重试时推送成功")
ok(Store.held["authorization"] == "tok-H", "恢复后推的是这个令牌")

reset(); said.clear()
use_store(DOWN)
capture.response(Flow("tok-I"))
ok(wait_until(lambda: state().get("push_tries", 0) >= 1, 3), "令牌服务不可用: 第一次推送失败")
use_store(BASE)
capture.response(Flow("tok-J"))          # 还在等着重试的时候来了新令牌
ok(wait_until(lambda: state().get("pushed") is True, 3), "来了新令牌: 立刻推送新的")
ok(Store.held["authorization"] == "tok-J", "令牌服务里是新的令牌, 不是作废的旧令牌")

reset(); said.clear()
before = len(requests())
capture.probe = lambda openid, token: ("400", "用户不存在或已注销")
capture.response(Flow("tok-K"))
time.sleep(1.2)
ok(state()["pushed"] is False and "不可用" in state()["push_error"], "截获的令牌不可用: 不推送, 文件里写明原因")
ok(len(requests()) == before, "截获的令牌不可用: 一个请求都没发")
ok(any(level == "warn" and "NOT usable" in m for level, m in _Log.lines), "代理日志里有一条警告说明令牌不可用")
capture.probe = lambda openid, token: ("00", "查询成功")

reset(); said.clear()
real_attempt = push_token.attempt
boom = {"left": 1}


def flaky():
    if boom["left"]:
        boom["left"] -= 1
        raise RuntimeError("模拟的推送故障")
    return real_attempt()


push_token.attempt = flaky
capture.response(Flow("tok-L"))
ok(wait_until(lambda: any("推送时出错" in m for m in said), 3), "推送时出异常: 线程记下错误, 不退出")
ok(wait_until(lambda: state().get("pushed") is True, 5), "出过异常之后线程继续工作, 令牌最终推送成功")
push_token.attempt = real_attempt

# ---------- 截到了、但验证的时候出了错(probe_code 是 ERR)的令牌 ----------
reset(); said.clear()
capture.probe = lambda openid, token: ("00", "查询成功")
push_token.record_token("oid", "tok-RV", "ERR", "timeout")
capture._wake.set()
ok(wait_until(lambda: state().get("pushed") is True, 3), "没验成的令牌(ERR): 推送线程重新验证, 验成了就推送")
ok(Store.held["authorization"] == "tok-RV", "令牌服务里是重新验成的那个令牌")
ok(any("没验成的令牌现在验成了" in m for m in said), "日志里写明是重新验成的")

reset(); said.clear()
capture.probe = lambda openid, token: ("ERR", "timeout")
push_token.record_token("oid", "tok-RV2", "ERR", "timeout")
capture._wake.set()
ok(wait_until(lambda: any("还没有验成" in m for m in said), 3), "没验成的令牌(ERR): 还是验不成时记下原因, 按 RETRY_SEC 继续重验")
ok(state()["pushed"] is False and Store.held is None, "验不成时不推送")
capture.probe = lambda openid, token: ("00", "查询成功")

# ---------- renew.py 接上真实的 push_token(点开小程序、连通性检查、自动检查地址、通知都是假的) ----------
import contextlib  # noqa: E402
import io  # noqa: E402
import renew  # noqa: E402

POKE_OK = os.path.join(TMP, "poke_ok.sh")            # 模拟一次成功的换令牌
POKE_BAD = os.path.join(TMP, "poke_bad.sh")          # 模拟换到的令牌不可用
POKE_NOOP = os.path.join(TMP, "poke_noop.sh")        # 模拟没触发换令牌
POKE_FAIL = os.path.join(TMP, "poke_fail.sh")
open(POKE_OK, "w").write("#!/bin/bash\n%s %s --record usable $(date +%%s%%N)\n" % (sys.executable, CLI))
open(POKE_BAD, "w").write("#!/bin/bash\n%s %s --record unusable $(date +%%s%%N)\n" % (sys.executable, CLI))
open(POKE_NOOP, "w").write("#!/bin/bash\necho fake poke\n")
open(POKE_FAIL, "w").write("#!/bin/bash\necho 'RESULT=wechat_not_logged_in'\nexit 4\n")


class Renew(renew.Ops):
    RENEW_STATE = os.path.join(TMP, "renew_state.json")
    MP_LOG_GLOB = os.path.join(TMP, "no-such-log*")
    mails = []

    def read_token(self):                 # 读测试用的那份记录(和 push_token 用同一个文件、同一把锁), 不碰服务器上的真实记录
        return push_token.peek_state()

    def sleep(self, sec):
        pass

    def poke(self):
        r = subprocess.run(self.POKE, capture_output=True, text=True, timeout=60)
        return r.returncode, (r.stdout + r.stderr).strip()

    def addr_check(self):
        return {"configured": "x", "package": "x", "version": 0, "changed": False}

    def netcheck(self):
        return {"internet": "ok", "platform": "ok", "detail": []}

    def mitm_log(self, since):
        return []

    def notify(self, subject, body):
        Renew.mails.append((subject, body))


def renew_run(poke):
    Renew.POKE = ["bash", poke]
    Renew.mails = []
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = renew.run(Renew())
    return rc, buf.getvalue()


try:
    os.remove(Renew.RENEW_STATE)
except FileNotFoundError:
    pass

reset(); use_store(BASE)
rc, out = renew_run(POKE_NOOP)
ok(rc == 1 and out.count("结果: real") == 3 and "RESULT=failed not_captured" in out, "renew.py: 没有记录文件、没截到 → 三次都是真故障, 退出码 1")
ok(len(Renew.mails) == 1 and "连续 3 次换令牌失败" in Renew.mails[0][0], "renew.py: 发了一封通知")

reset()
push_token.record_token("oid", "tok-R", "00", "查询成功")
push_token.attempt()                                              # 刚换的、已推送
rc, out = renew_run(POKE_OK)
ok(rc == 0 and "RESULT=renewed_ok" in out and [m[0] for m in Renew.mails] == ["充电桩令牌：已恢复"],
   "renew.py: 令牌还新、已推送: 照样换(每一次运行都换), renewed_ok; 之前通知过, 这次发\"已恢复\"")
ok(state()["pushed"] is True and state()["authorization"] != "tok-R", "文件里是这次换到的令牌, 已推送")

rc, out = renew_run(POKE_OK)
ok(rc == 0 and "RESULT=renewed_ok" in out and not Renew.mails, "renew.py: 紧接着再运行一次: 又换一次; 没有通知过的故障, 不发\"已恢复\"")

reset()
push_token.record_token("oid", "tok-R", "400", "x")             # 还新, 但不可用
rc, out = renew_run(POKE_OK)
ok(rc == 0 and "RESULT=renewed_ok" in out and state()["authorization"] != "tok-R", "renew.py: 令牌还新但不可用: 去换, 换到了可用的")

reset()
rc, out = renew_run(POKE_FAIL)
ok(rc == 1 and out.count("结果: real wechat_not_logged_in") == 3 and "微信没有登录" in Renew.mails[0][1],
   "renew.py: 没有记录文件、点开小程序失败(微信没登录) → 三次都是真故障, 通知里带每一次的原因")

reset()
rc, out = renew_run(POKE_BAD)
ok(rc == 1 and "结果: real token_not_usable" in out and "code=400" in out, "renew.py: 换到的令牌不可用 → token_not_usable")

rc, out = renew_run(POKE_OK)
ok(rc == 0 and "RESULT=renewed_ok" in out and [m[0] for m in Renew.mails] == ["充电桩令牌：已恢复"],
   "renew.py: 换到可用令牌且已推送 → renewed_ok, 退出码 0; 之前通知过, 这次发\"已恢复\"")

reset(); use_store(DOWN)
rc, out = renew_run(POKE_OK)
ok(rc == 1 and "RESULT=failed push_failed" in out and "连不上" in out, "renew.py: 换到了可用令牌但令牌服务不可用 → push_failed, 退出码 1")
ok(state()["pushed"] is False and state()["authorization"].startswith("tok-"), "这时文件里是新令牌, 待推送")
use_store(BASE)

srv.shutdown()
srv.server_close()
print("全部 %d 项通过" % n)
