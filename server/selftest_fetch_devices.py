"""本地回归(不连服务器、不连平台): 用一个模拟的平台接口验证 fetch_devices.py 处理令牌的方式。

模拟接口校验 authorization: 与"当前令牌"不一致就返回 02, 和平台一致(平台发出新令牌后, 上一个立即作废)。
覆盖的场景:
  1. 令牌全程有效: 4 页全部取到, 写出完整的表, 没有 02
  2. 某一页请求处理期间令牌被换掉(2026-11-24 复盘的故障): 该页返回 02, 等待后用新令牌重试成功
  3. 两页之间令牌被换掉: 下一页请求前重新读令牌, 不出现 02
  4. 被换掉后新令牌一直拿不到: 重试两次后整体失败, 旧表原样保留
  5. 一开始令牌就不可用: 不发请求, 直接 skip
  6. 其他错误码(400): 不重试, 整体失败, 旧表原样保留
  7. 读不到平台的接口地址(配置文件不在): 不发请求, 直接 skip
用法: python -I server/selftest_fetch_devices.py [被测脚本]      默认测同目录下的 fetch_devices.py
被测脚本原样拷进一个临时目录里运行(不改写它): 它按自己所在的位置找 data/last_token.json、data/devices.json 和 platform_addr.py。
平台的接口地址写进一个临时的配置文件, 指向这里的模拟接口。
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'fetch_devices.py')
ADDR = os.path.join(os.path.dirname(SCRIPT), 'platform_addr.py')     # 被测脚本读配置用的那一个
if not os.path.exists(ADDR):
    ADDR = os.path.join(HERE, 'platform_addr.py')
PY = sys.executable
TOTAL, PAGE = 1867, 500
OLD_TABLE = b'{"old": true}'
A, B = 'token-A', 'token-B'


def write_token(path, token, probe='00'):
    """模拟 capture.py 写出的 last_token.json"""
    with open(path, 'w') as f:
        json.dump({'openId': 'oX', 'authorization': token, 'ts': int(time.time() * 1000),
                   'probe_code': probe, 'probe_msg': ''}, f)


class Platform:
    """模拟 getNearDevice.do。
    rotate_on[off]:    收到某一页请求时(校验之前)把当前令牌换掉 —— 对应换令牌恰好在这一页处理期间完成
    rotate_after[off]: 某一页正常返回之后把当前令牌换掉 —— 对应换令牌发生在两页之间
    换令牌后默认把新令牌写进令牌文件(模拟 capture.py); 不需要时把 on_rotate 改成空函数"""

    def __init__(self):
        self.token = A
        self.token_file = None          # 由 run() 填
        self.rotate_on, self.rotate_after, self.code_for = {}, {}, {}
        self.requests = []              # [(offSet, authorization)]
        self.lock = threading.Lock()
        self.on_rotate = lambda new: write_token(self.token_file, new)

    def page(self, off):
        return [{'GID': 'G%06d' % i, 'deviceName': 'n%d' % i, 'address': 'a%d' % i,
                 'lat': 39.9 + i * 1e-5, 'lng': 116.3 + i * 1e-5}
                for i in range(off, min(off + PAGE, TOTAL))]

    def handler(self):
        state = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get('Content-Length', 0))
                form = urllib.parse.parse_qs(self.rfile.read(n).decode())
                off, auth = int(form['offSet'][0]), self.headers.get('authorization')
                with state.lock:
                    state.requests.append((off, auth))
                    new = state.rotate_on.pop(off, None)
                    after = state.rotate_after.pop(off, None)
                    forced = state.code_for.get(off)
                    if new is not None:
                        state.token = new      # 先换令牌再校验: 这个请求带着旧令牌, 会被拒
                    valid = auth == state.token and forced is None
                if forced:
                    body = {'code': forced, 'msg': '业务拒绝'}
                elif not valid:
                    body = {'code': '02', 'msg': '用户令牌校验失败'}
                else:
                    body = {'code': '00', 'data': {'deviceList': state.page(off)}}
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                if new is not None:
                    state.on_rotate(new)       # 新令牌写入令牌文件(模拟 capture.py)
                if after is not None:
                    state.token = after
                    state.on_rotate(after)

            def log_message(self, *a):
                pass
        return H


def run(state, probe='00', conf=True):
    """在临时目录里跑一次被测脚本(令牌文件、输出文件、配置文件都换成临时的)。
    conf=False 时不给配置文件(被测脚本应当 skip)。返回 (退出码, 输出, 请求列表, 输出文件内容)"""
    d = tempfile.mkdtemp().replace('\\', '/')
    os.makedirs(d + '/data')                      # 被测脚本按自己所在的位置找数据文件: data/last_token.json、data/devices.json
    state.token_file = d + '/data/last_token.json'
    write_token(state.token_file, A, probe)
    open(d + '/data/devices.json', 'wb').write(OLD_TABLE)
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), state.handler())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    open(d + '/run.py', 'w', encoding='utf-8').write(open(SCRIPT, encoding='utf-8').read())     # 原样的源码, 不改写
    shutil.copyfile(ADDR, d + '/platform_addr.py')
    open(d + '/platform.json', 'w', encoding='utf-8').write('{"api_base": "http://127.0.0.1:%d/"}' % srv.server_address[1])
    env = dict(os.environ, EV_PLATFORM_CONF=d + ('/platform.json' if conf else '/no_such_config.json'))
    r = subprocess.run([PY, '-I', d + '/run.py'], capture_output=True, env=env)
    srv.shutdown()
    srv.server_close()
    out = r.stdout.decode('utf-8', 'replace') + r.stderr.decode('utf-8', 'replace')
    with open(d + '/data/devices.json', 'rb') as f:
        table = f.read()
    shutil.rmtree(d, ignore_errors=True)
    return r.returncode, out, list(state.requests), table


def main():
    bad = 0

    def check(ok, name, detail=''):
        nonlocal bad
        bad += (not ok)
        print(('PASS' if ok else 'FAIL'), name.ljust(28), detail)

    def last(out):
        return out.strip().splitlines()[-1:] or ['(无输出)']

    # 1
    s = Platform(); rc, out, reqs, table = run(s)
    pages = [l for l in out.splitlines() if ' 条,' in l]
    check(rc == 0 and len(pages) == 4 and 'wrote' in out, '1 令牌全程有效', 'rc=%d, %d 页' % (rc, len(pages)))
    check(reqs == [(0, A), (500, A), (1000, A), (1500, A)], '1 请求序列', str(reqs))
    check(table != OLD_TABLE and json.loads(table)['count'] == TOTAL, '1 写出完整的表',
          '' if table != OLD_TABLE else last(out))

    # 2
    s = Platform(); s.rotate_on[1000] = B; rc, out, reqs, table = run(s)
    check(rc == 0 and 'wrote' in out, '2 处理中令牌被换: 最终成功', 'rc=%d %s' % (rc, last(out)))
    check(reqs == [(0, A), (500, A), (1000, A), (1000, B), (1500, B)], '2 请求序列(02 后用新令牌重试)', str(reqs))
    check('offSet=1000: code=02' in out and table != OLD_TABLE, '2 日志里有 02 和重试, 表完整',
          '表 %d 台' % json.loads(table)['count'] if table != OLD_TABLE else last(out))

    # 3
    s = Platform(); s.rotate_after[500] = B; rc, out, reqs, table = run(s)
    check(rc == 0 and 'code=' not in out and 'wrote' in out, '3 两页之间被换: 不出现 02', 'rc=%d %s' % (rc, last(out)))
    check(reqs == [(0, A), (500, A), (1000, B), (1500, B)], '3 请求序列(下一页用新令牌)', str(reqs))
    check(table != OLD_TABLE and json.loads(table)['count'] == TOTAL, '3 写出完整的表', '')

    # 4
    s = Platform(); s.rotate_on[500] = B; s.on_rotate = lambda new: None
    # 量时长用单调时钟: 被测脚本的等待是 time.sleep(), 按单调时钟计。墙钟会被系统往回拨——本机的 WSL 里单调时钟比实际时间快约 5%,
    # 墙钟每 30 秒左右被往回拨 1.4 秒(2026-12-05 实测), 按墙钟量, 13 秒的等待有时不到 12 秒, 这一项就偶发失败
    # (2026-11-30 selftest_push.py 里按墙钟写的断言也是这样失败过)
    t0 = time.monotonic(); rc, out, reqs, table = run(s)
    check(rc == 1 and 'wrote' not in out, '4 新令牌拿不到: 最终失败', 'rc=%d %s' % (rc, last(out)))
    check(reqs == [(0, A), (500, A), (500, A), (500, A)], '4 请求序列(重试 2 次)', str(reqs))
    check(out.count('重试') >= 2 and time.monotonic() - t0 >= 12, '4 确实等待后重试',
          '%d 条重试提示, 耗时 %.1fs' % (out.count('重试'), time.monotonic() - t0))
    check(table == OLD_TABLE, '4 旧表原样保留', '')

    # 5
    s = Platform(); rc, out, reqs, table = run(s, probe='400')
    check(rc == 1 and out.lstrip().startswith('skip:') and reqs == [], '5 一开始令牌不可用: skip', 'rc=%d %s' % (rc, last(out)))
    check(table == OLD_TABLE, '5 旧表原样保留', '')

    # 6
    s = Platform(); s.code_for[500] = '400'; rc, out, reqs, table = run(s)
    check(rc == 1 and reqs == [(0, A), (500, A)] and 'code=400' in out, '6 其他错误码: 不重试', 'rc=%d %s' % (rc, last(out)))
    check(table == OLD_TABLE, '6 旧表原样保留', '')

    # 7
    s = Platform(); rc, out, reqs, table = run(s, conf=False)
    check(rc == 1 and out.lstrip().startswith('skip:') and reqs == [], '7 读不到平台地址: skip', 'rc=%d %s' % (rc, last(out)))
    check(table == OLD_TABLE, '7 旧表原样保留', '')

    print('FAILED_CASES', bad)
    sys.exit(1 if bad else 0)


main()
