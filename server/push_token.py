"""把 last_token.json 里的令牌推送给令牌服务, 并确认令牌服务确实存下了它。
capture.py(代理程序, 里的推送线程)和 evcharge-renew.sh 都调用这里的 attempt(); 也可以直接用命令行跑一次, 见文件末尾。

"推送成功"的标准: POST /update 返回 HTTP 200 且 ok=true, 并且紧接着 GET /token 读回来的 openId、authorization
与推送的相同。只看 POST 有没有发出去是不够的: 令牌服务那一刻不可用时发不进去, 而新令牌一发出旧令牌就作废了,
令牌服务里会一直留着作废的旧令牌。确认的含义是"令牌服务这个进程里存的是这个令牌"; 它把状态写到磁盘的那一步
失败时自己不报错(原有行为, 没有改)。

last_token.json 里与推送有关的字段:
  pushed       true 表示记录里的这个令牌已经推送成功
  pushed_at    推送成功的时间(ms)
  push_tries   从记录这个令牌开始, 一共尝试推送了几次
  push_error   最近一次失败的原因(推送成功后删掉)
capture.py 每截获一个新令牌就重写整个文件, pushed 从 false 开始, 所以 pushed 只对文件里现在这个令牌有效。
没有 pushed 字段的旧记录按"没有推送"处理, 会再推一次(同一个令牌重推没有副作用)。

同时推送: 推送线程和 evcharge-renew.sh 可能同时调用 attempt()。读、改文件都在文件锁 last_token.lock 里做;
推送本身不占锁。推送结束后先在锁里确认"文件里的令牌还是刚才推的那个"再记结果,
所以文件里换成了更新的令牌时, 不会把旧令牌的结果记到新令牌上, 也不会把已经作废的旧令牌留在 last_token.json 里。
"""
import fcntl
import json
import os
import re
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

STATE = "/opt/mitm/data/last_token.json"
LOCK = "/opt/mitm/data/last_token.lock"
BASE = "http://127.0.0.1:8734"     # 令牌服务(同一台机器)
TOKEN_STORE = "/opt/evcharge/token_store.py"   # 令牌服务的源文件; 密钥就是它里面 ACCESS_KEY 那一行的值
TIMEOUT = 4.0                     # 每个请求最多等几秒


def read_key(path=TOKEN_STORE):
    """从令牌服务的源文件里读 ACCESS_KEY。读不到返回空串、不抛异常, 原因在真正要用密钥的时候报。
    (令牌服务那个文件归 root 所有、所有用户可读, 所以以 mitm 用户运行的推送也读得到)"""
    try:
        with open(path, encoding="utf-8") as f:
            m = re.search(r'^ACCESS_KEY = "([^"]+)"', f.read(), re.M)
    except OSError:
        return ""
    return m.group(1) if m else ""


KEY = read_key()                  # 与令牌服务的 ACCESS_KEY 相同; 自检会把它换成测试密钥

# pending: 调用之后文件里还有没有等着推送的令牌。ok: 这次调用的目的达到了(没有要推的, 或者推成功了)
Result = namedtuple("Result", "pending ok message")


class PushError(Exception):
    """推送没有成功, 内容是原因。原因的文字里不带密钥"""


class _Locked:
    """文件锁。所有读写 last_token.json 的地方都用它。锁文件只读打开就能加锁, 所以不同用户之间也用得了"""

    def __enter__(self):
        self.fd = os.open(LOCK, os.O_RDONLY | os.O_CREAT, 0o644)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)
        return False


def _read_state():
    """调用方要先拿到锁。文件不存在返回 None"""
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:
        raise RuntimeError("读不了 %s: %r" % (STATE, e))


def _write_state(d):
    """调用方要先拿到锁。先写临时文件再改名, 别人不会读到写了一半的内容。所有者和权限沿用原来的文件"""
    tmp = STATE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    try:
        st = os.stat(STATE)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)     # 不是文件的所有者时改不了, 这时保持自己的
        except PermissionError:
            pass
        os.chmod(tmp, stat.S_IMODE(st.st_mode))
    except FileNotFoundError:
        pass
    os.replace(tmp, STATE)


def record_token(open_id, authorization, probe_code, probe_msg):
    """capture.py 截获一个新令牌之后调用: 重写 last_token.json, pushed 从 false 开始"""
    with _Locked():
        d = {
            "openId": open_id,
            "authorization": authorization,
            "ts": int(time.time() * 1000),
            "probe_code": probe_code,
            "probe_msg": probe_msg,
            "pushed": False,
            "push_tries": 0,
            "push_error": None,
        }
        if probe_code != "00":
            d["push_error"] = "令牌不可用(code=%s %s), 没有推送" % (probe_code, probe_msg)
        _write_state(d)


def peek_state():
    """返回 last_token.json 内容的一份字典(文件不存在时 None)"""
    with _Locked():
        return _read_state()


def set_probe_result(open_id, authorization, code, msg):
    """把重新验证的结果写回记录。只对文件里现在这个令牌有效: 期间已经换成了别的令牌就不写, 返回 False"""
    with _Locked():
        cur = _read_state()
        if cur is None or (cur.get("openId"), cur.get("authorization")) != (open_id, authorization):
            return False
        cur["probe_code"], cur["probe_msg"] = code, msg
        if code == "00":
            cur.pop("push_error", None)
        else:
            cur["pushed"] = False
            cur["push_error"] = "令牌不可用(code=%s %s), 没有推送" % (code, msg)
        _write_state(cur)
        return True


def usable(d):
    return d is not None and d.get("probe_code") == "00" and bool(d.get("openId")) and bool(d.get("authorization"))


def pending(d):
    """这个记录里的令牌可用, 但还没有推送成功"""
    return usable(d) and d.get("pushed") is not True


# 令牌服务在同一台机器上, 不走环境变量里的代理
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _request(method, path, body=None):
    """返回 (HTTP 状态码, 回应正文)。失败时抛 PushError"""
    url = BASE + path + "?" + urllib.parse.urlencode({"key": KEY})
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with _opener.open(req, timeout=TIMEOUT) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace").strip()[:80]
        except Exception:
            detail = ""
        raise PushError("令牌服务 %s 返回 HTTP %d %s" % (path, e.code, detail))
    except Exception as e:
        raise PushError("连不上令牌服务(%s): %s %s" % (path, type(e).__name__, e))


def push(open_id, authorization):
    """推一次并确认。成功返回 None, 失败抛 PushError"""
    if not KEY:
        raise PushError("读不到令牌服务的密钥(%s 里没有 ACCESS_KEY 那一行)" % TOKEN_STORE)
    body = json.dumps({"openId": open_id, "authorization": authorization}).encode()
    code, text = _request("POST", "/update", body)
    if code != 200:
        raise PushError("/update 返回 HTTP %d" % code)
    try:
        o = json.loads(text)
    except ValueError:
        raise PushError("/update 返回的不是 JSON: %s" % text[:80])
    if o.get("ok") is not True:
        raise PushError("令牌服务没有接受这次推送: %s" % text[:80])
    code, text = _request("GET", "/token")
    try:
        o = json.loads(text)
    except ValueError:
        raise PushError("/token 返回的不是 JSON: %s" % text[:80])
    if o.get("ok") is not True:
        raise PushError("推送之后 /token 返回失败: %s" % text[:80])
    if o.get("openId") != open_id or o.get("authorization") != authorization:
        raise PushError("推送之后 /token 读回来的不是刚推送的令牌(令牌服务里是别的令牌)")


def attempt():
    """推送一次。不需要调用方拿锁。返回 Result(pending, ok, message):
    pending 表示这次调用之后, 文件里是否还有等着推送的令牌"""
    with _Locked():
        d = _read_state()
        if d is None:
            return Result(False, True, "没有 last_token.json, 没有可推送的令牌")
        if not usable(d):
            return Result(False, False, "last_token.json 里的令牌不可用, 不推送: %s" % d.get("push_error"))
        if not pending(d):
            return Result(False, True, "已经推送过, 不用再推")
        token = (d["openId"], d["authorization"])
        tries = int(d.get("push_tries") or 0) + 1
    error = None
    try:
        push(*token)
    except PushError as e:
        error = str(e)
    with _Locked():
        cur = _read_state()
        same = cur is not None and (cur.get("openId"), cur.get("authorization")) == token
        if same:
            cur["push_tries"] = tries
            if error is None:
                cur["pushed"] = True
                cur["pushed_at"] = int(time.time() * 1000)
                cur.pop("push_error", None)
            else:
                cur["pushed"] = False
                cur["push_error"] = error
            _write_state(cur)
    if not same:
        # 推送期间文件里换成了新的令牌(新令牌一出, 刚推的这个就已经作废): 结果不记, 新的还要推
        return Result(True, False, "推送期间 last_token.json 里换成了新的令牌, 新的还没有推送")
    if error is None:
        return Result(False, True, "推送成功, 令牌服务已确认(第 %d 次尝试)" % tries)
    return Result(True, False, "推送没有成功(第 %d 次尝试): %s" % (tries, error))


def main():
    r = attempt()
    print("push_token: " + r.message)
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
