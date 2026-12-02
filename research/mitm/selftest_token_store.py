"""本地演练(不连服务器): 用服务器版 token_store.py 的一份拷贝, 验证
  1. 十个补丁脚本能依次打上: 先增加 GET /devices 接口(patch_token_store.py), 再给它增加按设备编号过滤
     (patch_token_store_gids.py), 再增加现场记录的桩位置 POST /fix 和 GET /fixes(patch_token_store_fixes.py),
     再增加 App 更新的 GET /app/latest 和 GET /app/apk(patch_token_store_app.py), 再打开保持连接
     (patch_token_store_keepalive.py), 再关掉 Nagle(patch_token_store_nodelay.py), 再增加 App 经由令牌服务查询平台的接口
     (patch_token_store_proxy.py), 再增加全校名单的 GET /piles(patch_token_store_piles.py), 再加概况补查和扫码接受插口码
     (patch_token_store_byid.py), 最后修日志脱敏的缺陷(patch_token_store_logmask.py: 密钥不在第一个参数位置时也打码)。
     每个补丁都只新增行, 不删除也不改动原有任何一行; 重复执行是幂等的
  2. 打完补丁的服务: /devices 的行为(整张表、按编号过滤、各种错误情况), 以及原有接口没有被改坏
  3. /fix 与 /fixes: 检查(编号、范围、精度、名字、请求体大小)、分组(一组、两组、并列取先记录的、与上传先后无关)、
     名字的整理和排列、文件(临时文件不残留、损坏、写盘失败、100 条上限)、维护工具 fixes_tool.py、
     20 个请求同时上传、与另一份独立计算的分组结果逐项比对、服务重启后数据还在、限速对新接口也生效
  4. App 更新: 没发布、发布(app_release.py)、/app/latest 的各项信息、/app/apk 整包下载逐字节一致、
     各种 Range(开头、中间到末尾、末尾一段、起点超出、写得不对)、版本信息损坏、安装包不在或大小对不上、
     发布三版只留两版、回退、七种不合格的发布都被拒绝、撤掉发布、服务重启后还在、限速
  5. 保持连接(HTTP/1.1): 同一条连接上连续请求各个接口, 每个应答都带 Content-Length; 空闲的连接到时间被服务器关掉;
     HTTP/1.0 的客户端和写坏的请求照旧一问一答
  6. 代理接口(用一个模拟的平台): 只开放三个接口、字段检查、服务器用自己的 openId 和令牌(App 传的不转发)、
     平台的回答原样转回、令牌不能用且令牌换了就重发一次、没问成就立刻重试一次、两次都不成回 502、
     概况只返回名单里的设备并在缓存时间内共用一份、同时问只问平台一次、不逐条记日志、计数、限速
  7. 概况补查: 名单上有、附近回答里没有的设备按编号逐台查并进概况(换算的几项、离线、别的错误不并进去、单桩状态问不成时
     附近的设备照常返回、缓存内共用、上限、名单读不出来时不补查、附近回答里有的不重复查、计数); 扫码接口接受插口码 channel
用法: python -I mitm/selftest_token_store.py [源文件] [--without-proxy]
     源文件默认是 mitm/_server_token_store.py(十个补丁都没打的版本, 含密钥, 仅本地使用)。
     也可以给一份线上文件的拷贝(已带前几个补丁): 此时那几个补丁应报告 already patched, 其余正常打上。
     在服务器上部署之前, 就是用线上文件的副本来跑一遍。
     --without-proxy: 不打代理接口的补丁, 也不测代理接口。单独部署"保持连接"补丁时用(那一步线上的文件没有代理接口)。
服务对每个地址每分钟限 60 个请求, 所以检查项分成几个服务实例来跑, 每个实例的计数从头开始。
"""
import difflib
import hashlib
import http.client as httpclient     # 本文件里已经有一个叫 http 的函数, 所以换个名字
import json
import math
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer   # 模拟的平台用(不能写 http.server: 见上面 httpclient 的说明)

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
NO_PROXY = '--without-proxy' in sys.argv          # 不打、不测代理接口的补丁(见文件开头的用法)
_args = [a for a in sys.argv[1:] if a != '--without-proxy']
SRC = _args[0] if _args else os.path.join(HERE, '_server_token_store.py')
KEY = 'selftest-key-0123456789'
# 每个补丁预期新增的行数
ADDED = {'patch_token_store.py': 18, 'patch_token_store_gids.py': 20, 'patch_token_store_fixes.py': 212,
         'patch_token_store_app.py': 133, 'patch_token_store_keepalive.py': 61, 'patch_token_store_nodelay.py': 1,
         'patch_token_store_proxy.py': 212, 'patch_token_store_piles.py': 66, 'patch_token_store_byid.py': 65,
         'patch_token_store_logmask.py': 2}
# 每个补丁打上之后, 文件里一定有、打之前一定没有的一串字符(用来判断是不是已经打过)
SENTINEL = {'patch_token_store.py': 'DEVICES_FILE', 'patch_token_store_gids.py': 'def _query',
            'patch_token_store_fixes.py': 'FIXES_FILE', 'patch_token_store_app.py': 'APP_DIR',
            'patch_token_store_keepalive.py': 'protocol_version = "HTTP/1.1"',
            'patch_token_store_nodelay.py': 'disable_nagle_algorithm = True', 'patch_token_store_proxy.py': '_proxy_handle',
            'patch_token_store_piles.py': 'PILES_FILE', 'patch_token_store_byid.py': 'BYID_MAX',
            'patch_token_store_logmask.py': '([?&]key=)'}
# 上传类检查用的桩编号(都是预置名单里真实的编号); 基准点在信息科技实验楼南侧
G1, G2, G3 = 'FFFF000102078890', 'FFFF000102079310', 'FFFF000102108484'
G4, G5, G6, G0 = 'FFFF000102075629', 'FFFF000102079077', 'FFFF000102124018', 'FFFF000000000000'
P_LAT, P_LNG = 39.95710, 116.31920
N5, E5 = 5 / 111320, 5 / 85380              # 向北 5 米、向东 5 米对应的度数
S300 = 300 / 111320

# 这个自检的所有通信都只在本机的回环地址上进行, 不应当经过任何代理。
# 如果运行自检的 shell 里设了 http_proxy 这类环境变量, 发给 127.0.0.1 的请求会被 urllib 转发给代理再转回来:
# Python 3.10 的 urllib 不认识 no_proxy 里的通配写法(127.*), 只认完整的名字和域名后缀。
# 2026-11-30 在 WSL 里就是这样: 请求绕到 Windows 上的代理软件, 偶发卡满 5 秒超时(strace 看到 connect 到代理的端口后 poll 等满 5 秒)。
# 所以一开始就把这些变量从本进程的环境里去掉(服务实例是子进程, 继承的是去掉之后的环境), 自己发的请求也用不带代理的 opener。
for _k in [k for k in os.environ if len(k) > 5 and k[-6] == '_' and k[-5:].lower() == 'proxy']:
    del os.environ[_k]
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # 不看环境变量和系统设置, 一律直连


CONN_ERR = []      # 整个过程中每一次连接层面的失败(状态码 0): 等了多久、哪个请求、异常文字、服务进程当时是否还在
LIVE = {}          # 正在运行的服务实例: 端口 -> 子进程(出错时用它判断服务进程还在不在)


def http(method, url, body=None, probe=False):
    """返回 (状态码, 响应体)。连不上时状态码为 0, 并记进 CONN_ERR。
    probe=True 是服务刚启动时的探测(那时连不上是正常的), 不记"""
    req = urllib.request.Request(url, data=body, method=method)
    t = time.monotonic()
    try:
        with DIRECT.open(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError as e:
        if not probe:
            p = LIVE.get(int(url.split(':', 2)[2].split('/', 1)[0]))
            CONN_ERR.append('等了 %.2f 秒; %s %s; %r; 服务进程%s; 线程 %s' % (
                time.monotonic() - t, method, url.split('?', 1)[0][-70:], e,
                '还在' if p is not None and p.poll() is None else '不在了' if p is not None else '不是本测试启动的', threading.current_thread().name))
        return 0, repr(e).encode()


class Service:
    """打完补丁的服务的一个运行实例(临时端口, 临时文件, 测试密钥)"""

    def __init__(self, run_text, tmp, env=None, log=None):
        """env: 额外给子进程的环境变量; log: 把服务的标准输出(日志)写进这个文件, 不给就丢弃"""
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        self.port = s.getsockname()[1]
        s.close()
        self.file = '%s/run_%d.py' % (tmp, self.port)
        open(self.file, 'w', encoding='utf-8').write(run_text.replace('PORT = 8734', 'PORT = %d' % self.port))
        e = dict(os.environ)
        e.update(env or {})
        self.log = open(log, 'ab') if log else subprocess.DEVNULL
        # 错误输出写文件, 不用管道: 管道没有人读, 写满了子进程就会卡住
        self.err_file = '%s/err_%d.log' % (tmp, self.port)
        self.err = open(self.err_file, 'ab')
        self.proc = subprocess.Popen([PY, '-I', self.file], stdout=self.log, stderr=self.err, env=e)
        LIVE[self.port] = self.proc
        self.base = 'http://127.0.0.1:%d' % self.port
        self.up = False
        for _ in range(60):
            if self.proc.poll() is not None:
                break
            if http('GET', self.base + '/ping', probe=True)[0] == 200:
                self.up = True
                break
            time.sleep(0.1)

    def stop(self):
        LIVE.pop(self.port, None)
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)
        if self.log is not subprocess.DEVNULL:
            self.log.close()
        self.err.close()

    def why_down(self):
        """没有起来时, 子进程的最后一段错误输出"""
        if self.up:
            return ''
        try:
            with open(self.err_file, 'rb') as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 200))
                return '子进程已退出: ' + f.read().decode('utf-8', 'replace')
        except OSError:
            return ''


QR = '0400000000013703'
QR_C = '0000000000054473'           # 插口码(2026-12-02 用户师弟拍的第二食堂的码)
STATUS_BY_GID = {}                  # 按设备编号指定的单桩状态回答(补查的用例用); 没有指定的设备按 mock_answer 里的规则
G_BAD = 'FFFF000000000BAD'          # 模拟的平台对它回"用户不存在或已注销"
STATUS_OK = {"code": "00", "msg": "查询成功",
             "data": {"deviceName": "模拟的桩", "channelMap": {"1": {"channelStatus": "C"}, "2": {"channelStatus": "I"}}}}
DEVICES = [{'GID': 'FFFF000102078890', 'freeChannel': 3, 'allChannel': 10, 'deviceStatus': '在线'},
           {'GID': 'FFFF000102079310', 'freeChannel': None, 'allChannel': None, 'deviceStatus': '离线'},
           {'GID': 'FFFF000102108484', 'freeChannel': 1, 'allChannel': 4, 'deviceStatus': '在线'},
           {'GID': 'FFFF000000000XXX', 'freeChannel': 0, 'allChannel': 2, 'deviceStatus': '在线'},
           {'GID': 'FFFF000000000YYY', 'freeChannel': 2, 'allChannel': 8, 'deviceStatus': '在线'}]
OVERVIEW_OK = {"code": "00", "msg": "查询成功", "data": {"deviceList": DEVICES, "total": 5}}


def mock_answer(st, api, form, auth):
    """模拟的平台的回答: 令牌或 openId 不对回 02; 其他按接口给固定的回答"""
    if auth != st.token[1] or form.get('openId') != st.token[0]:
        return {"code": "02", "msg": "用户令牌校验失败"}
    if api == 'chargingBike.do':
        if form.get('GID') in STATUS_BY_GID:
            return STATUS_BY_GID[form.get('GID')]
        return STATUS_OK if form.get('GID') != G_BAD else {"code": "400", "msg": "用户不存在或已注销"}
    if api == 'getChargingBikeByQrCode.do':
        if form.get('qrCode') == QR and form.get('qrCodeType') == 'device':             # 设备码(q=): 回答里有设备的编号和运营商
            return {"code": "00", "msg": "成功", "data": {"GID": G1, "operatorId": "100664", "deviceModel": "dpc"}}
        if form.get('qrCode') == QR_C and form.get('qrCodeType') == 'channel':         # 插口码(c=): 和真实的平台一样, 多带是几号插口
            return {"code": "00", "msg": "查询成功", "data": {"GID": G3, "channelNo": "2", "deviceModel": "dpc", "operatorId": "100664"}}
        return {"code": "400", "msg": "设备未注册"}                                      # 类型不对或码不存在(真实平台对按设备码查的插口码就是这样回的)
    if api == 'getNearDevice.do':
        return OVERVIEW_OK
    return {"code": "404", "msg": "没有这个接口"}


class MockServer(ThreadingHTTPServer):
    """模拟的充电桩平台: 记录收到的每一个请求, 按设置制造故障"""

    def handle_error(self, request, client_address):
        pass          # 制造"不回应就断开"时, 收尾会报错; 这是故意的, 不打印
    def __init__(self):
        super().__init__(('127.0.0.1', 0), MockPlatform)
        self.base = 'http://127.0.0.1:%d' % self.server_address[1]
        self.token = ('oid-mock', 'tok-mock')     # 平台认可的 (openId, 令牌)
        self.calls = []                           # 收到的请求: (接口名, 字段, authorization 头)
        self.lock = threading.Lock()
        self.fail = 0          # 接下来这么多个请求: 不回应, 直接断开
        self.http500 = 0       # 接下来这么多个请求: 回 HTTP 500
        self.garbage = 0       # 接下来这么多个请求: 回不是 JSON 的内容
        self.delay = 0.0       # 每个请求先等这么多秒再回应
        self.on_call = None    # 收到下一个请求时先调用它一次(用来模拟"平台回答的时候, 令牌正好换了")
        self.fault_api = None  # 设成某个接口名时, 下面三种故障只对这个接口的请求生效(None = 对所有请求)


class MockPlatform(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        st = self.server
        n = int(self.headers.get('Content-Length', 0))
        form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8', 'replace')).items()}
        api, auth = self.path[1:], self.headers.get('authorization')
        with st.lock:
            st.calls.append((api, form, auth))
            mode = next((m for m, v in (('fail', st.fail), ('http500', st.http500), ('garbage', st.garbage)) if v), None) \
                if st.fault_api is None or st.fault_api == api else None
            if mode == 'fail':
                st.fail -= 1
            elif mode == 'http500':
                st.http500 -= 1
            elif mode == 'garbage':
                st.garbage -= 1
            delay, on_call = st.delay, st.on_call
            st.on_call = None
        if on_call:
            on_call()
        if delay:
            time.sleep(delay)
        if mode == 'fail':
            self.connection.close()            # 不回应, 直接断开
            self.close_connection = True
            return
        if mode == 'http500':
            raw, status = b'Internal Server Error', 500
        else:
            raw, status = json.dumps(mock_answer(st, api, form, auth), ensure_ascii=False).encode(), 200
            if mode == 'garbage':
                raw = b'<html>not json</html>'
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def ref_groups(points):
    """独立的一份分组计算(给"与独立计算逐项比对"用): 距离用平面近似(被测的是球面公式), 写法也不同。
    points: [(时间, 纬度, 经度, ...)]。返回 [[下标, ...], ...], 记录最多的一组在前, 并列取组内时间早的"""
    def near(i, j):
        return math.hypot((points[j][2] - points[i][2]) * 85380, (points[j][1] - points[i][1]) * 111320) <= 30

    left, groups = list(range(len(points))), []
    while left:
        # 每个剩余的记录都能当核心: 候选项按 (组的大小, 组内最早的时间, 下标) 排序
        cands = []
        for i in left:
            members = [j for j in left if near(i, j)]
            cands.append((-len(members), min(points[j][0] for j in members), i))
        core = min(cands)[2]
        members = sorted(j for j in left if near(core, j))
        groups.append(members)
        left = [j for j in left if j not in members]
    return groups


def main():
    bad = 0

    def check(ok, name, detail=''):
        nonlocal bad
        bad += (not ok)
        print(('PASS' if ok else 'FAIL'), name.ljust(36), detail)

    src = open(SRC, encoding='utf-8').read()
    tmp = tempfile.mkdtemp().replace('\\', '/')
    srv = tmp + '/token_store.py'
    open(srv, 'w', encoding='utf-8').write(src)

    # 1. 依次打七个补丁
    def apply(script, first_time):
        before = open(srv, encoding='utf-8').read()
        r = subprocess.run([PY, '-I', os.path.join(HERE, script), srv], capture_output=True)
        out = (r.stdout + r.stderr).decode('utf-8', 'replace').strip()
        check(r.returncode == 0 and (b'patched;' if first_time else b'already patched') in r.stdout,
              script + (' 打上' if first_time else ' 已打过'), out[:90])
        after = open(srv, encoding='utf-8').read()
        if first_time:
            diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm='', n=0))[2:]
            removed = sum(1 for l in diff if l.startswith('-'))
            added = sum(1 for l in diff if l.startswith('+'))
            check(removed == 0, '  原有行未被删除或改动', f'删除/改动 {removed} 行')
            check(added == ADDED[script], '  新增行数', f'新增 {added} 行 (预期 {ADDED[script]})')
        else:
            check(after == before, '  文件内容不变', '')
        return after

    patches = [p for p in ADDED if not (NO_PROXY and p in ('patch_token_store_proxy.py', 'patch_token_store_piles.py', 'patch_token_store_byid.py'))]   # 名单补丁要用代理补丁的 PROXY_DIR; 补查补丁要用名单补丁的 _piles_load
    for script in patches:
        apply(script, SENTINEL[script] not in src)
    new = open(srv, encoding='utf-8').read()
    for script in patches:                      # 再执行一遍: 幂等
        apply(script, False)
    check(open(srv, encoding='utf-8').read() == new, '%d 个补丁重复执行后内容不变' % len(patches), '')

    # 2. 启动打完补丁的服务(换成临时端口、临时路径、测试密钥)
    dev_file, state_file = tmp + '/devices.json', tmp + '/state.json'
    fix_file, fix_lock = tmp + '/fixes.json', tmp + '/fixes.lock'
    app_dir = tmp + '/app'
    piles_file = tmp + '/school_piles.json'
    run = re.sub(r'^ACCESS_KEY = .*$', f'ACCESS_KEY = "{KEY}"', new, flags=re.M)
    paths = [('"/opt/mitm/data/devices.json"', dev_file), ('"/opt/evcharge/token.json"', state_file),
             ('"/opt/evcharge/fixes.json"', fix_file), ('"/opt/evcharge/fixes.lock"', fix_lock),
             ('"/opt/evcharge/app"', app_dir)]
    if not NO_PROXY:
        paths.append(('"/opt/evcharge/school_piles.json"', piles_file))
    for a, b in paths:
        check(run.count(a) == 1, '路径在文件里恰好出现一次', a)
        run = run.replace(a, f'"{b}"')

    svc = None
    try:
        svc = Service(run, tmp)
        check(svc.up, '服务能启动', svc.why_down())
        if svc.up:
            base = svc.base
            k = '?key=' + KEY
            D = base + '/devices'
            c, b = http('GET', base + '/ping'); check(c == 200 and json.loads(b)['ok'], '/ping', str(c) if c == 200 else b.decode('utf-8', 'replace')[:160])
            c, b = http('GET', D); check(c == 403, '/devices 无密钥', f'{c} {b.decode()[:40]}')
            c, b = http('GET', D + '?key=wrong'); check(c == 403, '/devices 错密钥', str(c))
            c, b = http('GET', D + k); check(c == 503, '/devices 表尚未生成', f'{c} {b.decode()[:40]}')
            c, b = http('GET', D + '&gids=X'); check(c == 403, '/devices+gids 无密钥', str(c))
            c, b = http('GET', D + k + '&gids=X'); check(c == 503, '/devices+gids 表尚未生成', f'{c} {b.decode()[:40]}')

            E = {'FFFF000102108484': {'lat': 39.955753, 'lng': 116.30991, 'address': '北外西院', 'name': '研究生2号楼'},
                 'FFFF000102078890': {'lat': 39.955513, 'lng': 116.318756, 'address': '魏公村11号楼', 'name': '信息科学实验楼南侧'},
                 'FFFF000102079310': {'lat': 39.959774, 'lng': 116.31928, 'address': '教学南路', 'name': '求是楼南侧'},
                 'X&Y=Z': {'lat': 1.5, 'lng': 2.5, 'address': 'a', 'name': 'n'},
                 '中': {'lat': 3.5, 'lng': 4.5, 'address': 'b', 'name': 'm'}}
            table = {'fetchedAt': 1700000000000, 'center': '116.313,39.949', 'radiusMeters': 10000,
                     'count': len(E), 'devices': E}
            raw = json.dumps(table, ensure_ascii=False, separators=(',', ':')).encode()
            open(dev_file, 'wb').write(raw)
            c, b = http('GET', D + k)
            check(c == 200 and b == raw, '/devices 正常返回整张表', f'{c} {len(b)} 字节, 与文件逐字节一致={b == raw}')

            def gids(q):
                """带 gids 查询。返回 (状态码, 解析后的 JSON; 解析失败时是没有 devices 键的字典)"""
                c, b = http('GET', D + k + '&gids=' + q)
                try:
                    return c, json.loads(b)
                except ValueError:
                    return c, {'raw': b.decode('utf-8', 'replace')[:60]}

            def keys(o):
                d = o.get('devices')
                return list(d) if isinstance(d, dict) else o

            c, o = gids('FFFF000102078890')
            same_rest = all(o.get(x) == table[x] for x in ('fetchedAt', 'center', 'radiusMeters'))
            check(c == 200 and o.get('devices') == {'FFFF000102078890': E['FFFF000102078890']} and o.get('count') == 1 and same_rest,
                  'gids 单个', f'{c} count={o.get("count")} 其余字段一致={same_rest}')
            c, o = gids('FFFF000102079310,NOPE,FFFF000102108484')
            check(c == 200 and keys(o) == ['FFFF000102079310', 'FFFF000102108484'] and o.get('count') == 2,
                  'gids 多个(含不存在的)', f'{c} 返回 {keys(o)}')
            c, o = gids('NOPE')
            check(c == 200 and o.get('devices') == {} and o.get('count') == 0, 'gids 全都不存在', f'{c} {keys(o)}')
            c, o = gids('FFFF000102078890,FFFF000102078890')
            check(c == 200 and o.get('count') == 1, 'gids 重复', f'{c} count={o.get("count")}')
            c, b = http('GET', D + k + '&gids=')
            check(c == 200 and b == raw, 'gids 为空 = 整张表', f'{c} 与文件一致={b == raw}')
            c, o = gids('X%26Y%3DZ')
            check(c == 200 and keys(o) == ['X&Y=Z'], 'gids 含 & 和 = (已编码)', f'{c} {keys(o)}')
            c, o = gids('%E4%B8%AD')
            check(c == 200 and keys(o) == ['中'], 'gids 含中文(已编码)', f'{c} {keys(o)}')
            c, o = gids('A%2CB')
            check(c == 200 and o.get('devices') == {}, 'gids 里的逗号编码 = 分隔符', f'{c} {keys(o)}')
            c, b = http('GET', D + k)
            check(c == 200 and b == raw, '过滤之后整张表仍不变', f'与文件一致={b == raw}')

            # 表损坏时的表现
            open(dev_file, 'wb').write(b'{"devices": {')
            c, b = http('GET', D + k + '&gids=X')
            check(c == 503 and '格式异常' in b.decode('utf-8', 'replace'), '/devices+gids 表损坏', f'{c} {b.decode("utf-8", "replace")[:50]}')
            c, b = http('GET', D + k)
            check(c == 200 and b == b'{"devices": {', '/devices 表损坏仍原样返回', f'{c}')
            open(dev_file, 'wb').write(b'[1,2,3]')
            c, b = http('GET', D + k + '&gids=X'); check(c == 503, '/devices+gids 表是列表', f'{c} {b.decode()[:40]}')
            open(dev_file, 'wb').write(b'{"devices": [1]}')
            c, b = http('GET', D + k + '&gids=X'); check(c == 503, '/devices+gids devices 不是字典', f'{c} {b.decode()[:40]}')
            open(dev_file, 'wb').write(raw)
            c, b = http('GET', base + '/ping'); check(c == 200, '表损坏的请求之后服务仍正常', str(c))

            c, b = http('POST', base + '/update' + k, json.dumps({'openId': 'oX', 'authorization': 't='}).encode())
            check(c == 200 and json.loads(b)['ok'], 'POST /update 原有功能', str(c))
            c, b = http('GET', base + '/token' + k); o = json.loads(b)
            check(c == 200 and o['ok'] and o['authorization'] == 't=' and o['openId'] == 'oX', 'GET /token 原有功能', str(c))
            c, b = http('GET', base + '/token'); check(c == 403, '/token 无密钥', str(c))
            c, b = http('GET', base + '/nope'); check(c == 404, '未知路径', str(c))
            c, b = http('POST', base + '/nope' + k, b'{}'); check(c == 404, '未知的 POST 路径', str(c))
            c, b = http('GET', D + k + '&gids=FFFF000102108484')
            check(c == 200 and json.loads(b).get('devices') == {'FFFF000102108484': E['FFFF000102108484']},
                  'gids 最后再查一次', str(c))

            # ============ /fix 与 /fixes ============
            def restart(title):
                """换一个新的实例(限速计数从头开始)"""
                nonlocal svc
                svc.stop()
                svc = Service(run, tmp)
                check(svc.up, title, svc.why_down())
                return svc.base

            def post(f, gid, lat, lng, acc, name=None, key=KEY, raw=None):
                """POST /fix。返回 (状态码, 解析后的 JSON; 解析失败时是 {'raw': ...})"""
                body = raw if raw is not None else json.dumps(
                    {'gid': gid, 'lat': lat, 'lng': lng, 'acc': acc, 'name': name}, ensure_ascii=False).encode('utf-8')
                c, b = http('POST', f + '?key=' + key, body)
                try:
                    return c, json.loads(b)
                except ValueError:
                    return c, {'raw': b.decode('utf-8', 'replace')[:60]}

            def gets(g):
                c, b = http('GET', g + '?key=' + KEY)
                return c, json.loads(b)

            def rejected(res, name, words):
                c, o = res
                check(c == 400 and not o.get('ok') and all(w in o.get('msg', '') for w in words), name,
                      f'{c} {o.get("msg", o.get("raw", ""))[:40]}')

            def read_file():
                return json.load(open(fix_file, encoding='utf-8'))

            def write_file(d):
                open(fix_file, 'w', encoding='utf-8').write(json.dumps(d, ensure_ascii=False, separators=(',', ':')))

            base = restart('/fix 第一部分: 新的服务实例')
            F, G = base + '/fix', base + '/fixes'
            # ---- 检查 ----
            c, b = http('GET', G); check(c == 403, '/fixes 无密钥', str(c))
            c, b = http('GET', G + '?key=wrong'); check(c == 403, '/fixes 错密钥', str(c))
            c, o = gets(G); check(c == 200 and o.get('ok') and o['fixes'] == {}, '/fixes 还没有记录', f'{c} {len(o.get("fixes", {}))} 台')
            c, o = post(F, G1, P_LAT, P_LNG, 5, '张三', key=''); check(c == 403, '/fix 无密钥', str(c))
            c, o = post(F, G1, P_LAT, P_LNG, 5, '张三', key='wrong'); check(c == 403, '/fix 错密钥', str(c))
            rejected(post(F, None, None, None, None, raw=b'not json'), '/fix 不是 JSON', ['不是正确的 JSON'])
            rejected(post(F, None, None, None, None, raw=b'[1,2]'), '/fix 是数组', ['不是 JSON 对象'])
            rejected(post(F, None, None, None, None, raw=json.dumps({'gid': G1}).encode()), '/fix 缺字段', ['lat 不是数字'])
            rejected(post(F, G1.lower(), P_LAT, P_LNG, 5), '/fix 编号是小写', ['编号'])
            rejected(post(F, G1[:-1], P_LAT, P_LNG, 5), '/fix 编号少一位', ['编号'])
            rejected(post(F, G1, 40.0, P_LNG, 5), '/fix 纬度在范围外', ['学校范围'])
            rejected(post(F, G1, P_LAT, 116.5, 5), '/fix 经度在范围外', ['学校范围'])
            rejected(post(F, G1, P_LAT, P_LNG, 0), '/fix 精度是 0', ['精度不够'])
            rejected(post(F, G1, P_LAT, P_LNG, 60), '/fix 精度 60 米', ['精度不够', '60', '50'])
            rejected(post(F, G1, P_LAT, P_LNG, '5'), '/fix 精度是文字', ['acc 不是数字'])
            rejected(post(F, None, None, None, None, raw=('{"gid": "%s", "lat": NaN, "lng": 116.3192, "acc": 5}' % G1).encode()),
                     '/fix 纬度是 NaN', ['lat 不是数字'])
            rejected(post(F, G1, P_LAT, P_LNG, 5, '一二三四五六七八九十十一十二十三'), '/fix 名字 13 个字', ['名字太长'])
            rejected(post(F, G1, P_LAT, P_LNG, 5, 5), '/fix 名字不是文字', ['名字'])
            c, o = post(F, None, None, None, None, raw=b'{"gid": "%s", "pad": "%s"}' % (G1.encode(), b'x' * 5000))
            check(c == 413, '/fix 请求体超过 4KB', str(c))
            check(not os.path.exists(fix_file), '不合格的请求一条都没有写盘', '')
            c, o = post(F, G0, 39.950, 116.300, 50, '边界')
            check(c == 200 and o.get('n') == 1, '/fix 范围和精度的边界值可以收', f"{c} {o.get('msg', '')}")
            os.remove(fix_file)                 # 这条是有效的, 直接把文件拿掉, 后面的检查从空表开始

            # ---- 分组与名字 ----
            c, o = post(F, G1, P_LAT, P_LNG, 5, '张三')
            check(c == 200 and o.get('ok') and o['gid'] == G1 and o['n'] == 1 and o['second'] == 0 and o['others'] == 0
                  and o['farM'] == 0 and o['names'] == ['张三'] and abs(o['lat'] - P_LAT) < 1e-6 and abs(o['lng'] - P_LNG) < 1e-6,
                  '第一条记录', f"{c} n={o.get('n')} 名字={o.get('names')}")
            r = read_file()['records'][G1][0]
            check(len(r) == 5 and r[1] == P_LAT and r[2] == P_LNG and r[3] == 5 and r[4] == '张三'
                  and abs(r[0] - time.time() * 1000) < 60000 and not os.path.exists(fix_file + '.tmp'),
                  '文件: 记录写进去了(带收到的时间), 没有留下临时文件', f'{len(r)} 个字段')
            c, o = post(F, G1, P_LAT + N5, P_LNG + E5, 6, '李四')
            g1_lat, g1_lng = P_LAT + N5 / 2, P_LNG + E5 / 2
            check(c == 200 and o['n'] == 2 and o['second'] == 0 and abs(o['lat'] - g1_lat) < 2e-6 and abs(o['lng'] - g1_lng) < 2e-6
                  and o['names'] == ['张三', '李四'], '第二条(5 米外): 算一组, 位置是平均', f"{c} n={o.get('n')} 名字={o.get('names')}")
            c, o = post(F, G1, P_LAT - S300, P_LNG, 8, '王五')
            check(c == 200 and o['n'] == 2 and o['second'] == 1 and o['others'] == 1 and 290 <= o['farM'] <= 315
                  and o['names'] == ['张三', '李四'] and abs(o['lat'] - g1_lat) < 2e-6,
                  '第三条(300 米外): 自己一组, 不采用, 名字不列', f"{c} n={o.get('n')} 其余={o.get('others')} 最远={o.get('farM')}")
            c, o = gets(G); f1 = o['fixes'].get(G1, {})
            check(c == 200 and list(o['fixes']) == [G1] and f1.get('n') == 2 and f1.get('second') == 1 and f1.get('others') == 1
                  and f1.get('names') == ['张三', '李四'], 'GET /fixes 与上传的结果一致', f"{c} {len(o['fixes'])} 台")
            c, o = post(F, G1, P_LAT - S300 - 1 / 111320, P_LNG, 8, '')
            check(c == 200 and o['n'] == 2 and o['second'] == 2 and o['others'] == 2 and abs(o['lat'] - g1_lat) < 2e-6,
                  '2 对 2 并列: 采用先记录的那一组', f"{c} n={o.get('n')} 第二多={o.get('second')}")
            c, o = post(F, G1, P_LAT - 1 / 111320, P_LNG + 1 / 85380, 7, '赵六')
            check(c == 200 and o['n'] == 3 and o['second'] == 2 and o['others'] == 2, '第一组再来一条: 3 对 2', f"{c} n={o.get('n')}")
            c, o = post(F, G1, P_LAT, P_LNG, 5, '张三')
            check(c == 200 and o['n'] == 4 and o['names'] == ['张三', '李四', '赵六'], '重名只列一次', f"{c} n={o.get('n')} 名字={o.get('names')}")
            c, o = post(F, G1, P_LAT, P_LNG, 5, '  小\n明\t')
            check(c == 200 and o['names'] == ['张三', '李四', '赵六', '小明'], '名字去掉换行和首尾空格', f"{c} 名字={o.get('names')}")
            check(read_file()['records'][G1][-1][4] == '小明', '文件里存的名字是整理过的', repr(read_file()['records'][G1][-1][4]))
            c, o = gets(G); a = o['fixes'][G1]
            # 与上传先后无关: 同样 7 条记录按相反的顺序传给另一台桩, 分组结果应当相同(名字按时间排, 会不同)
            seven = [(P_LAT, P_LNG, '张三'), (P_LAT + N5, P_LNG + E5, '李四'), (P_LAT - S300, P_LNG, '王五'),
                     (P_LAT - S300 - 1 / 111320, P_LNG, ''), (P_LAT - 1 / 111320, P_LNG + 1 / 85380, '赵六'),
                     (P_LAT, P_LNG, '张三'), (P_LAT, P_LNG, '小明')]
            for lat, lng, name in reversed(seven):
                post(F, G2, lat, lng, 6, name or None)
            c, o = gets(G); b2 = o['fixes'][G2]
            same = all(a[x] == b2[x] for x in ('n', 'second', 'others')) and abs(a['lat'] - b2['lat']) < 2e-6 \
                and abs(a['lng'] - b2['lng']) < 2e-6 and abs(a['farM'] - b2['farM']) < 0.5
            check(c == 200 and same, '与上传先后无关(相反的顺序, 结果相同)', f'n={b2.get("n")} 第二多={b2.get("second")} 名字={b2.get("names")}')
            # 并列时"先记录"看的是时间: 同样的 4 条记录, 先传甲组则甲组胜, 先传乙组则乙组胜
            A1, A2, B1, B2 = (39.95800, 116.31900), (39.95805, 116.31905), (39.95830, 116.31930), (39.95835, 116.31935)
            for g, order in ((G4, [A1, A2, B1, B2]), (G5, [B2, B1, A2, A1])):
                for lat, lng in order:
                    post(F, g, lat, lng, 6, 'x')
                    time.sleep(0.003)
            c, o = gets(G); f4, f5 = o['fixes'][G4], o['fixes'][G5]
            check(f4['n'] == 2 and f5['n'] == 2 and abs(f4['lat'] - (A1[0] + A2[0]) / 2) < 2e-6
                  and abs(f5['lat'] - (B1[0] + B2[0]) / 2) < 2e-6 and f4['second'] == 2 and f5['second'] == 2,
                  '并列取时间早的那一组(先传哪组哪组胜)', f"先传甲组={f4['lat']:.6f} 先传乙组={f5['lat']:.6f}")

            # ============ 文件、维护工具、同时上传、独立计算 ============
            base = restart('/fix 第二部分: 新的服务实例')
            F, G = base + '/fix', base + '/fixes'
            d = read_file()
            d['records'][G3] = [[1000000 + i * 1000, P_LAT + i * 1e-6, P_LNG, 5, 'u%d' % i] for i in range(100)]
            write_file(d)
            c, o = post(F, G3, P_LAT, P_LNG, 5, '新的')
            recs = read_file()['records'][G3]
            check(c == 200 and o['n'] == 100 and len(recs) == 100 and recs[0][0] == 1001000 and recs[-1][4] == '新的',
                  '每台桩最多 100 条, 超出丢掉最旧的', f"{c} n={o.get('n')} 文件里 {len(recs)} 条")

            good = open(fix_file, 'rb').read()
            open(fix_file, 'wb').write(b'{"version": 1, "records": {')
            c, o = gets(G); check(c == 503 and '读不出来' in o.get('msg', ''), '文件损坏: GET /fixes 应答 503', f"{c} {o.get('msg', '')[:30]}")
            c, o = post(F, G1, P_LAT, P_LNG, 5, 'x')
            check(c == 503 and '读不出来' in o.get('msg', ''), '文件损坏: POST /fix 应答 503, 不覆盖文件', f"{c} {o.get('msg', '')[:30]}")
            check(open(fix_file, 'rb').read() == b'{"version": 1, "records": {', '文件损坏: 坏文件原样保留', '')
            open(fix_file, 'wb').write(b'{"version": 2, "records": {}}')
            c, o = gets(G); check(c == 503, '文件版本号不对: 503', str(c))
            open(fix_file, 'wb').write(json.dumps({'version': 1, 'records': {G1: [[1, 1.0, 1.0, 5]]}}).encode())
            c, o = gets(G); check(c == 503, '文件里有一条记录缺字段: 503', str(c))
            c, b = http('GET', base + '/ping'); check(c == 200, '文件损坏之后服务仍正常', str(c))
            open(fix_file, 'wb').write(good)
            c, o = gets(G); check(c == 200 and o['fixes'][G3]['n'] == 100, '文件恢复之后正常', str(c))

            os.mkdir(fix_file + '.tmp')          # 让"写临时文件"失败
            c, o = post(F, G1, P_LAT, P_LNG, 5, '写不进去的')
            check(c == 500 and '没有写进磁盘' in o.get('msg', ''), '写盘失败: 应答 500 并说明原因', f"{c} {o.get('msg', '')[:40]}")
            c, o = gets(G)
            check(c == 200 and o['fixes'][G1]['n'] == 5, '写盘失败: 这条记录没有保留', f"{c} n={o['fixes'].get(G1, {}).get('n')}")
            os.rmdir(fix_file + '.tmp')
            c, o = post(F, G1, P_LAT, P_LNG, 5, '写不进去的')
            check(c == 200 and o['n'] == 6, '临时文件能写了之后, 同一条可以再传', f"{c} n={o.get('n')}")
            post(F, G1, P_LAT, P_LNG, 5, '写不进去的')
            c, o = gets(G); n_before = o['fixes'][G1]['n']

            tool = [PY, '-I', os.path.join(HERE, 'fixes_tool.py'), '--service', svc.file]

            def tool_run(*args):
                r = subprocess.run(tool + list(args), capture_output=True)
                return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()

            rc, out = tool_run('list', G1)
            check(rc == 0 and '采用的位置' in out and '张三' in out and '李四' in out and '写不进去的' in out and '不采用' in out,
                  '维护工具 list 一台桩', f'退出码 {rc}')
            rc, out = tool_run('drop', G1, str(n_before - 1))
            check(rc == 0 and '已删除' in out, '维护工具 drop', f'退出码 {rc}')
            c, o = gets(G)
            check(c == 200 and o['fixes'][G1]['n'] == n_before - 1, '删除之后 GET /fixes 立即反映', f"{c} n={o['fixes'][G1]['n']}")
            rc, out = tool_run('drop', G1, '99'); check(rc == 1 and '没有序号' in out, '维护工具 drop 不存在的序号', f'退出码 {rc}')
            rc, out = tool_run('drop', 'FFFF00000000000F', '0'); check(rc == 1 and '没有' in out, '维护工具 drop 不存在的桩', f'退出码 {rc}')
            rc, out = tool_run('list', 'FFFF00000000000F'); check(rc == 1 and '没有' in out, '维护工具 list 不存在的桩', f'退出码 {rc}')
            rc, out = tool_run(); check(rc == 1 and 'list' in out and 'drop' in out, '维护工具 不带参数时打印用法', f'退出码 {rc}')
            rc, out = tool_run('list')
            check(rc == 0 and all(g in out for g in (G1, G2, G3, G4, G5)) and '第二多的一组 2 条' in out, '维护工具 list 全部', f'退出码 {rc}')

            # 20 个请求同时上传: 一条不丢, 而且每次上传看到的条数各不相同(说明是排队处理的)
            results, ths = [], []
            for i in range(20):
                def one(i=i):
                    results.append(post(F, G6, P_LAT + i * 1e-6, P_LNG - i * 1e-6, 6, '同时%d' % i))
                ths.append(threading.Thread(target=one))
            for t in ths:
                t.start()
            for t in ths:
                t.join()
            c, o = gets(G)
            counts = sorted(x[1].get('n', -1) for x in results)
            check(all(x[0] == 200 for x in results) and counts == list(range(1, 21)) and len(read_file()['records'][G6]) == 20
                  and o['fixes'][G6]['n'] == 20 and len(o['fixes'][G6]['names']) == 20,
                  '20 个请求同时上传: 一条不丢, 条数连续', f"状态码 {sorted(set(x[0] for x in results))} 文件里 {len(read_file()['records'].get(G6, []))} 条")

            # 与另一份独立计算逐项比对(记录直接写进文件, 省去几百次上传)
            rng = random.Random(20261125)
            sets = {}
            for s in range(20):
                while True:
                    centres = [(P_LAT + rng.uniform(-0.0012, 0.0012), P_LNG + rng.uniform(-0.0015, 0.0015))
                               for _ in range(rng.randint(1, 3))]
                    far = lambda a, b: math.hypot((b[0] - a[0]) * 111320, (b[1] - a[1]) * 85380)
                    if all(far(a, b) >= 60 for i, a in enumerate(centres) for b in centres[i + 1:]):
                        break
                pts, t = [], 1700000000000 + s * 1000000
                for cl in centres:
                    for _ in range(rng.randint(1, 6)):
                        t += rng.randint(1, 900)
                        pts.append([t, cl[0] + rng.uniform(-6, 6) / 111320, cl[1] + rng.uniform(-6, 6) / 85380,
                                    rng.uniform(4, 30), ''])
                rng.shuffle(pts)
                sets['FFFF0000000000%02d' % s] = pts
            d = read_file()
            d['records'].update(sets)
            write_file(d)
            c, o = gets(G)
            mism, total_groups = [], 0
            for g, pts in sets.items():
                groups = ref_groups(pts)
                top, rest = groups[0], [j for x in groups[1:] for j in x]
                exp_lat, exp_lng = sum(pts[j][1] for j in top) / len(top), sum(pts[j][2] for j in top) / len(top)
                exp_far = max([math.hypot((pts[j][1] - exp_lat) * 111320, (pts[j][2] - exp_lng) * 85380) for j in rest] or [0.0])
                total_groups += len(groups)
                got = o['fixes'].get(g, {})
                ok = (got.get('n') == len(top) and got.get('second') == (len(groups[1]) if len(groups) > 1 else 0)
                      and got.get('others') == len(rest) and got.get('names') == []
                      and abs(got.get('lat', 0) - exp_lat) < 2e-6 and abs(got.get('lng', 0) - exp_lng) < 2e-6
                      and abs(got.get('farM', -99) - exp_far) < 5)
                if not ok:
                    mism.append((g, len(top), got.get('n'), len(groups), got.get('second'), got.get('others')))
            check(c == 200 and not mism, '与独立计算逐项比对(20 组随机的 1 到 3 簇, 共 %d 组)' % total_groups,
                  f'不一致 {len(mism)} 组 {mism[:3]}')
            d = read_file()
            for g in sets:
                d['records'].pop(g, None)
            write_file(d)
            c, o = gets(G); snap = o
            check(c == 200 and not set(sets) & set(o['fixes']), '比对用的记录已从文件里拿掉', f"{len(o['fixes'])} 台")

            # 重启之后数据还在, 结果相同
            base = restart('/fix 第三部分: 服务重启一次')
            c, b = http('GET', base + '/fixes?key=' + KEY)
            check(c == 200 and json.loads(b) == snap, '服务重启之后记录还在, 结果相同', str(c))

            # 限速对新接口也生效: 连同启动时的那一次 ping, 第 60 个请求起应答 429
            base = restart('/fix 第四部分: 新的服务实例')
            codes = [http('GET', base + '/fixes')[0] for _ in range(61)]
            check(codes.count(403) == 59 and codes[59:] == [429, 429], '限速: /fixes 同样按每分钟 60 个请求计',
                  f'403 有 {codes.count(403)} 个, 429 有 {codes.count(429)} 个')
            codes = [http('POST', base + '/fix?key=' + KEY, b'{}')[0] for _ in range(2)]
            check(codes == [429, 429], '限速: 超过之后 /fix 也被挡住', str(codes))
            codes = [http('GET', base + '/app/latest?key=' + KEY)[0], http('GET', base + '/app/apk?key=' + KEY)[0]]
            check(codes == [429, 429], '限速: 超过之后 /app/latest 和 /app/apk 也被挡住', str(codes))

            # ============ App 更新: /app/latest 与 /app/apk ============
            def hget(path, headers=None):
                """带响应头的请求(http() 只返回状态码和正文)。返回 (状态码, 响应头(名字小写), 正文)"""
                c = httpclient.HTTPConnection('127.0.0.1', svc.port, timeout=10)
                try:
                    c.request('GET', path, headers=headers or {})
                    r = c.getresponse()
                    return r.status, {x.lower(): v for x, v in r.getheaders()}, r.read()
                finally:
                    c.close()

            def release(*args):
                """运行发布工具 app_release.py(目录换成临时的)。返回 (退出码, 输出)"""
                r = subprocess.run([PY, '-I', os.path.join(HERE, 'app_release.py'), '--dir', app_dir] + list(args),
                                   capture_output=True)
                return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip().replace('\r', '').replace('\n', ' | ')

            def upload(name, seed):
                """把一个假安装包(随机内容)放进 incoming, 相当于上传完了。返回 (内容, SHA-256)"""
                os.makedirs(app_dir + '/incoming', exist_ok=True)
                data = bytes(random.Random(seed).randrange(256) for _ in range(300000))
                open(app_dir + '/incoming/' + name, 'wb').write(data)
                return data, hashlib.sha256(data).hexdigest()

            def latest():
                c, h, b = hget(L + '?key=' + KEY)
                o = json.loads(b) if c == 200 and b[:1] == b'{' else {}
                return c, o.get('release')

            SIGNER = 'ab' * 32
            rel_file, prev_file = app_dir + '/release.json', app_dir + '/release.prev.json'
            L, A = '/app/latest', '/app/apk'        # hget 要的是路径(不带 http://主机:端口)
            base = restart('App 更新: 新的服务实例')
            c, rel = latest(); check(c == 200 and rel is None, 'App 更新: 还没发布过, release 为 null', str(c))
            c, h, b = hget(A + '?key=' + KEY)
            check(c == 404 and '还没有发布' in b.decode('utf-8', 'replace'), 'App 更新: 还没发布过, /app/apk 应答 404',
                  f'{c} {b.decode("utf-8", "replace")[:40]}')
            c, h, b = hget(L); check(c == 403, '/app/latest 无密钥', str(c))
            c, h, b = hget(A); check(c == 403, '/app/apk 无密钥', str(c))
            c, h, b = hget(A + '?key=wrong'); check(c == 403, '/app/apk 错密钥', str(c))
            rc, out = release('rollback'); check(rc == 1 and '不能回退' in out, '发布工具 rollback: 没有上一版时拒绝', f'退出码 {rc}')

            # ---- 发布第一版 ----
            data1, sha1 = upload('upload-1.apk', 1)
            rc, out = release('publish', '--file', 'upload-1.apk', '--version-code', '3', '--version-name', '1.2-rc',
                              '--size', str(len(data1)), '--sha256', sha1, '--signer', SIGNER)
            check(rc == 0 and '已发布' in out, '发布工具 publish 第一版', f'退出码 {rc} {out[:40]}')
            c, rel = latest()
            check(c == 200 and isinstance(rel, dict) and rel.get('versionCode') == 3 and rel.get('versionName') == '1.2-rc'
                  and rel.get('size') == len(data1) and rel.get('sha256') == sha1 and rel.get('signer') == SIGNER
                  and rel.get('file') == 'evcharge-3.apk' and rel.get('notes') == '' and rel.get('published'),
                  'App 更新: 发布之后 /app/latest 带着各项信息', f"{c} {rel if not isinstance(rel, dict) else (rel.get('versionName'), rel.get('size'))}")
            check(os.path.isfile(app_dir + '/evcharge-3.apk') and not os.listdir(app_dir + '/incoming')
                  and not os.path.exists(rel_file + '.tmp'), '发布工具: 文件改名放进目录, incoming 清空, 没有留下临时文件', '')
            c, h, b = hget(A + '?key=' + KEY)
            check(c == 200 and b == data1 and h.get('content-type', '').startswith('application/vnd.android.package-archive')
                  and h.get('content-length') == str(len(data1)) and h.get('accept-ranges') == 'bytes' and h.get('etag') == '"%s"' % sha1,
                  'App 更新: 整包下载, 与发布的文件逐字节一致', f'{c} {len(b)} 字节 类型={h.get("content-type")}')
            c, h, b = hget(A + '?key=' + KEY, {'Range': 'bytes=0-99'})
            check(c == 206 and b == data1[:100] and h.get('content-range') == 'bytes 0-99/%d' % len(data1) and h.get('content-length') == '100',
                  'App 更新: Range 开头 100 个字节', f"{c} {h.get('content-range')}")
            c, h, b = hget(A + '?key=' + KEY, {'Range': 'bytes=100000-'})
            check(c == 206 and b == data1[100000:] and h.get('content-range') == 'bytes 100000-%d/%d' % (len(data1) - 1, len(data1)),
                  'App 更新: Range 从中间到末尾(断点续传)', f'{c} {len(b)} 字节')
            c, h, b = hget(A + '?key=' + KEY, {'Range': 'bytes=-500'})
            check(c == 206 and b == data1[-500:] and h.get('content-range') == 'bytes %d-%d/%d' % (len(data1) - 500, len(data1) - 1, len(data1)),
                  'App 更新: Range 最后 500 个字节', f'{c} {len(b)} 字节')
            c, h, b = hget(A + '?key=' + KEY, {'Range': 'bytes=%d-' % len(data1)})
            check(c == 416 and h.get('content-range') == 'bytes */%d' % len(data1) and b == b'', 'App 更新: Range 起点等于文件长度, 416',
                  f"{c} {h.get('content-range')}")
            c, h, b = hget(A + '?key=' + KEY, {'Range': 'bytes=99999999-'})
            check(c == 416 and h.get('content-range') == 'bytes */%d' % len(data1), 'App 更新: Range 起点远超出文件, 416',
                  f"{c} {h.get('content-range')}")
            for rng in ('bytes=abc', 'bytes=5-2', 'bytes=0-99,200-299', 'items=0-99'):
                c, h, b = hget(A + '?key=' + KEY, {'Range': rng})
                check(c == 200 and b == data1 and 'content-range' not in h, 'App 更新: Range 写得不对(%s), 回完整的 200' % rng, f'{c} {len(b)} 字节')

            # ---- 版本信息或安装包坏了 ----
            good = open(rel_file, 'rb').read()
            open(rel_file, 'wb').write(b'{"versionCode": "')
            c, h, b = hget(L + '?key=' + KEY)
            check(c == 503 and '读不出来' in b.decode('utf-8', 'replace'), 'App 更新: 版本信息不是有效的 JSON, /app/latest 应答 503',
                  f'{c} {b.decode("utf-8", "replace")[:40]}')
            c, h, b = hget(A + '?key=' + KEY)
            check(c == 503 and '读不出来' in b.decode('utf-8', 'replace'), 'App 更新: 版本信息坏了, /app/apk 应答 503', str(c))
            badrel = dict(json.loads(good), file='../evcharge-3.apk')
            open(rel_file, 'w', encoding='utf-8').write(json.dumps(badrel))
            c, h, b = hget(A + '?key=' + KEY); check(c == 503, 'App 更新: 版本信息里的文件名带着路径, 应答 503', str(c))
            badrel = dict(json.loads(good), sha256='zz')
            open(rel_file, 'w', encoding='utf-8').write(json.dumps(badrel))
            c, h, b = hget(L + '?key=' + KEY); check(c == 503, 'App 更新: 版本信息里的校验值不对, 应答 503', str(c))
            open(rel_file, 'wb').write(good)
            os.rename(app_dir + '/evcharge-3.apk', app_dir + '/evcharge-3.apk.away')
            c, h, b = hget(A + '?key=' + KEY)
            check(c == 503 and '不在服务器上' in b.decode('utf-8', 'replace'), 'App 更新: 版本信息在, 安装包不在, 应答 503',
                  f'{c} {b.decode("utf-8", "replace")[:40]}')
            c, rel = latest(); check(c == 200 and rel and rel.get('versionCode') == 3, 'App 更新: 安装包不在时 /app/latest 照常', str(c))
            open(app_dir + '/evcharge-3.apk.away', 'r+b').truncate(len(data1) - 1)      # 文件比版本信息里说的短
            os.rename(app_dir + '/evcharge-3.apk.away', app_dir + '/evcharge-3.apk')
            c, h, b = hget(A + '?key=' + KEY)
            check(c == 503 and '对不上' in b.decode('utf-8', 'replace'), 'App 更新: 安装包的大小和版本信息对不上, 应答 503',
                  f'{c} {b.decode("utf-8", "replace")[:40]}')
            open(app_dir + '/evcharge-3.apk', 'wb').write(data1)
            c, h, b = hget(A + '?key=' + KEY, {'Range': 'bytes=100000-'})
            check(c == 206 and b == data1[100000:], 'App 更新: 恢复之后正常', f'{c} {len(b)} 字节')
            c, b = http('GET', base + '/ping'); check(c == 200, '这些请求之后服务仍正常', str(c))

            # ---- 发布第二、三版: 只留当前版和上一版; 回退 ----
            notes_file = app_dir + '/incoming/notes.txt'
            data2, sha2 = upload('upload-2.apk', 2)
            open(notes_file, 'w', encoding='utf-8').write('1. 修复了……\n2. 新增……\n')
            rc, out = release('publish', '--file', 'upload-2.apk', '--version-code', '4', '--version-name', '1.2',
                              '--size', str(len(data2)), '--sha256', sha2, '--signer', SIGNER, '--notes-file', notes_file)
            check(rc == 0 and '已发布' in out, '发布工具 publish 第二版(带更新内容)', f'退出码 {rc} {out[:40]}')
            c, rel = latest()
            check(c == 200 and rel and rel.get('versionCode') == 4 and rel.get('notes') == '1. 修复了……\n2. 新增……',
                  'App 更新: 第二版成为当前版本, 带着更新内容', f"{c} {rel.get('notes', '').replace(chr(10), ' | ') if rel else None}")
            c, h, b = hget(A + '?key=' + KEY); check(c == 200 and b == data2, 'App 更新: /app/apk 给的是第二版', f'{c} {len(b)} 字节')
            prev = json.load(open(prev_file, encoding='utf-8'))
            check(prev.get('versionCode') == 3 and os.path.isfile(app_dir + '/evcharge-3.apk'), '发布工具: 第一版存成上一版, 文件留着', '')
            data3, sha3 = upload('upload-3.apk', 3)
            rc, out = release('publish', '--file', 'upload-3.apk', '--version-code', '5', '--version-name', '1.3',
                              '--size', str(len(data3)), '--sha256', sha3, '--signer', SIGNER)
            check(rc == 0 and 'evcharge-3.apk' in out, '发布工具 publish 第三版, 删掉不再用的第一版', f'退出码 {rc} {out[-40:]}')
            check(not os.path.exists(app_dir + '/evcharge-3.apk') and sorted(os.listdir(app_dir + '/incoming')) == ['notes.txt'],
                  '发布工具: 目录里只剩当前版和上一版的安装包', str([n for n in os.listdir(app_dir) if n.endswith('.apk')]))
            c, rel = latest(); check(c == 200 and rel and rel.get('versionCode') == 5, 'App 更新: 第三版成为当前版本', str(c))
            rc, out = release('rollback'); check(rc == 0 and '1.2' in out, '发布工具 rollback', f'退出码 {rc} {out[:40]}')
            c, rel = latest()
            check(c == 200 and rel and rel.get('versionCode') == 4 and not os.path.exists(prev_file), '发布工具 rollback 之后: 当前是第二版, 没有上一版了', str(c))
            c, h, b = hget(A + '?key=' + KEY); check(c == 200 and b == data2, 'App 更新: 回退之后 /app/apk 给的是第二版', f'{c} {len(b)} 字节')
            rc, out = release('rollback'); check(rc == 1 and '不能回退' in out, '发布工具 rollback: 只能回退一次', f'退出码 {rc}')

            # ---- 不合格的发布都被拒绝, 当前发布不变 ----
            def refused(name, words, args):
                rc, out = release(*args)
                check(rc == 1 and all(w in out for w in words) and '已发布' not in out, name, f'退出码 {rc} {out[:40]}')

            d, s = upload('upload-x.apk', 4)
            base_args = ['publish', '--file', 'upload-x.apk', '--version-name', '9.9', '--size', str(len(d)), '--sha256', s, '--signer', SIGNER]
            refused('发布工具: 版本号比当前的小, 拒绝', ['不比当前发布'], base_args + ['--version-code', '3'])
            refused('发布工具: 版本号和当前的一样, 拒绝', ['不比当前发布'], base_args + ['--version-code', '4'])
            refused('发布工具: 校验值对不上(上传没有传完), 拒绝', ['SHA-256'], base_args + ['--version-code', '6', '--sha256', 'cd' * 32])
            refused('发布工具: 大小对不上, 拒绝', ['字节'], base_args + ['--version-code', '6', '--size', str(len(d) - 1)])
            refused('发布工具: incoming 里没有这个文件, 拒绝', ['没有这个文件'], base_args + ['--version-code', '6', '--file', 'nope.apk'])
            refused('发布工具: 签名证书和当前发布的不一样, 拒绝', ['签名证书'], base_args + ['--version-code', '6', '--signer', 'cd' * 32])
            refused('发布工具: 文件名带着路径, 拒绝', ['文件名不对'], base_args + ['--version-code', '6', '--file', '../x.apk'])
            refused('发布工具: 版本名是空的, 拒绝', ['参数不合格'], base_args + ['--version-code', '6', '--version-name', ' '])
            c, rel = latest()
            check(c == 200 and rel and rel.get('versionCode') == 4 and os.path.isfile(app_dir + '/incoming/upload-x.apk'),
                  '这些都没有发布: 当前版本不变, 上传的文件还留在 incoming 里', f"{c} {rel.get('versionCode') if rel else None}")
            good2 = open(rel_file, 'rb').read()
            open(rel_file, 'wb').write(b'{"versionCode": "')
            rc, out = release('publish', *base_args[1:], '--version-code', '6')
            check(rc == 1 and '读不出来' in out, '发布工具: 当前的版本信息坏了, 不发布', f'退出码 {rc} {out[:40]}')
            open(rel_file, 'wb').write(good2)
            rc, out = release('show'); check(rc == 0 and '当前' in out and '1.2' in out and 'incoming 里: notes.txt, upload-x.apk' in out,
                  '发布工具 show', f'退出码 {rc} {out[:40]}')
            rc, out = release('clear'); check(rc == 0 and '已删除' in out, '发布工具 clear', f'退出码 {rc} {out[:40]}')
            c, rel = latest(); check(c == 200 and rel is None, '发布工具 clear 之后: 回到没有发布', str(c))
            c, h, b = hget(A + '?key=' + KEY); check(c == 404, '发布工具 clear 之后: /app/apk 应答 404', str(c))
            check(not [n for n in os.listdir(app_dir) if n.endswith('.apk')] and not os.path.exists(prev_file), '发布工具 clear: 版本信息和安装包都删掉了', '')

            # ---- 发布之后重启服务, 发布还在 ----
            data4, sha4 = upload('upload-4.apk', 5)
            rc, out = release('publish', '--file', 'upload-4.apk', '--version-code', '10', '--version-name', '2.0',
                              '--size', str(len(data4)), '--sha256', sha4, '--signer', SIGNER)
            check(rc == 0, '发布工具 clear 之后再发布', f'退出码 {rc} {out[:40]}')
            base = restart('App 更新: 服务重启一次')
            c, rel = latest(); check(c == 200 and rel and rel.get('versionCode') == 10, 'App 更新: 服务重启之后发布还在', str(c))
            c, h, b = hget(A + '?key=' + KEY, {'Range': 'bytes=-1000'})
            check(c == 206 and b == data4[-1000:], 'App 更新: 服务重启之后还能下载', f'{c} {len(b)} 字节')

        # ============ 保持连接与代理接口: 换一个新的实例(带模拟的平台、短的缓存时间、短的超时) ============
        mock = MockServer()
        threading.Thread(target=mock.serve_forever, daemon=True).start()
        conf = tmp + '/platform.json'
        open(conf, 'w', encoding='utf-8').write(json.dumps({'api_base': mock.base + '/'}))
        log_file = tmp + '/service.log'
        edits = [('timeout = 65', 'timeout = 3'), ('"/opt/mitm"', '"%s"' % HERE.replace('\\', '/')),
                 ('PROXY_CACHE_SEC = 10.0', 'PROXY_CACHE_SEC = 2.0'), ('PROXY_TIMEOUT = 10.0', 'PROXY_TIMEOUT = 2.0')]
        if NO_PROXY:
            edits = edits[:1]                   # 没有代理接口时, 文件里没有后面这三项
        run2 = run
        for a, b in edits:
            check(run.count(a) == 1, '新补丁的设置在文件里恰好出现一次', a)
            run2 = run2.replace(a, b)

        def restart2(title, env):
            nonlocal svc
            if svc is not None:
                svc.stop()
            svc = Service(run2, tmp, env=env, log=log_file)
            check(svc.up, title, svc.why_down())
            return svc.base

        def form(**kw):
            return urllib.parse.urlencode(kw).encode()

        def pj(method, url, body=None):
            """发一个请求, 返回 (状态码, 解析后的 JSON; 解析不了时是 {"raw": ...})"""
            c, b = http(method, url, body)
            try:
                return c, json.loads(b)
            except ValueError:
                return c, {'raw': b.decode('utf-8', 'replace')[:60]}

        base = restart2('代理: 带模拟平台的服务能启动', {'EV_PLATFORM_CONF': conf})
        k = '?key=' + KEY
        PC, PQ, PO, PS = (base + p for p in ('/platform/chargingBike.do', '/platform/getChargingBikeByQrCode.do',
                                             '/platform/getNearDevice.do', '/platform/stats'))
        U = base + '/update?key=' + KEY
        http('POST', U, json.dumps({'openId': 'o1', 'authorization': 'a1'}).encode())
        mock.token = ('o1', 'a1')

        # ---- 保持连接 ----
        conn = httpclient.HTTPConnection('127.0.0.1', svc.port, timeout=5)
        sock0 = []

        def keep(method, path, body=None):
            """在同一条连接上发一个请求(path 是路径, 不是完整 URL)。返回 (状态码, 应答体, Content-Length, Connection 头, 应答的 HTTP 版本);
            连接已经被对方关掉时状态码是 0"""
            try:
                conn.request(method, path, body=body)
                r = conn.getresponse()
                data = r.read()
                if not sock0:
                    sock0.append(conn.sock)
                return r.status, data, r.getheader('Content-Length'), r.getheader('Connection'), r.version
            except (httpclient.HTTPException, OSError) as e:
                return 0, repr(e).encode(), None, None, None

        seq = [('GET', '/ping', None, 200), ('GET', '/devices', None, 403), ('GET', '/fixes?key=' + KEY, None, 200),
               ('GET', '/app/latest?key=' + KEY, None, 200), ('GET', '/app/apk?key=' + KEY, None, 200),
               ('POST', '/fix?key=' + KEY, b'{}', 400),
               ('POST', '/update?key=' + KEY, json.dumps({'openId': 'o1', 'authorization': 'a1'}).encode(), 200),
               ('GET', '/token?key=' + KEY, None, 200), ('GET', '/nope', None, 404),
               ('POST', '/platform/other.do?key=' + KEY, form(a=1), 404),     # 这两种应答没有读请求体
               ('POST', '/fix', form(gid=G1), 403),                          # (没开放的接口; 没带密钥)
               ('GET', '/ping', None, 200),
               ('POST', '/platform/chargingBike.do?key=' + KEY, form(operatorId='100664', GID=G1), 200),
               ('GET', '/ping', None, 200)]
        if NO_PROXY:                            # 没有代理接口时去掉那两个请求; 末尾两个请求仍是"没读请求体的 403"和"/ping"
            seq = [s for s in seq if not s[1].startswith('/platform/')]
        res = [keep(*s[:3]) for s in seq]
        def logtail():
            svc.log.flush()
            return open(log_file, 'rb').read().decode('utf-8', 'replace')[-700:]
        check([r[0] for r in res] == [s[3] for s in seq], '保持连接: 同一条连接上连发 %d 个请求, 状态码都对' % len(seq),
              str([r[0] for r in res]) if [r[0] for r in res] == [s[3] for s in seq] else str([r[0] for r in res]) + '\n' + logtail())
        check(all(r[2] is not None and int(r[2]) == len(r[1]) for r in res), '保持连接: 每个应答的 Content-Length 和实际长度一致',
              str([(r[2], len(r[1])) for r in res]))
        check(all(r[3] is None and r[4] == 11 for r in res), '保持连接: 每个应答都是 HTTP/1.1, 没有要求关闭连接', str([(r[3], r[4]) for r in res]))
        check(bool(sock0) and conn.sock is sock0[0], '保持连接: %d 个请求用的是同一个套接字, 中间没有重新建连接' % len(seq), '')
        tail = [r[0] for r in res[-3:]] if not NO_PROXY else [r[0] for r in res[-2:]]
        check(all(c == 200 for c in tail),
              '保持连接: 前一个请求没读请求体就应答了(404、403), 下一个请求照常被正确解析(剩余的请求体被读完丢掉)', str([r[0] for r in res[10:]]))
        time.sleep(3.5)
        r = keep('GET', '/ping')
        check(r[0] == 0, '保持连接: 空闲超过 3 秒(测试值, 线上是 65 秒)后服务器关掉连接', r[1].decode('utf-8', 'replace')[:60])
        conn.close()

        def raw(bytes_sent):
            """用一个裸套接字发一段字节, 读到对方关连接为止"""
            s = socket.create_connection(('127.0.0.1', svc.port), timeout=5)
            s.sendall(bytes_sent)
            data = b''
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
            s.close()
            return data

        data = raw(b'GET /ping HTTP/1.0\r\n\r\n')
        check(data.startswith(b'HTTP/1.1 200') and data.endswith(b'}') and b'tokenAge' in data,
              'HTTP/1.0 的客户端: 照常得到应答, 应答后连接被关掉', data[:40])
        data = raw(b'POST /fix?key=' + KEY.encode() + b' HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n')
        check(data.startswith(b'HTTP/1.1 400') and data.endswith(b'}'), '请求体是分块传输的: 照常应答, 应答后连接被关掉', data[:40])
        data = raw(b'not a request\r\n\r\n')
        check(data.startswith(b'<!DOCTYPE HTML'), '写坏的请求行(三个词): 标准库按 HTTP/0.9 的规矩只回一段错误正文(不带状态行), 连接被关掉', data[:40])
        data = raw(b'PUT /ping HTTP/1.1\r\nHost: x\r\n\r\n')
        check(data.startswith(b'HTTP/1.1 501'), '不支持的方法(PUT): 回 501, 连接被关掉', data[:40])

        if not NO_PROXY:          # 单独部署"保持连接"补丁时线上的文件没有代理接口, 这一段不测
            # ---- 代理接口: 没开放的接口、密钥、字段 ----
            c, o = pj('POST', base + '/platform/other.do' + k, form(a=1))
            check(c == 404 and '没有这个接口' in o.get('msg', ''), '代理: 没有开放的接口回 404', f'{c} {o}')
            errors = 0        # 到现在为止, 预期回 502 或 503 的请求的个数(/platform/stats 里的 errors 应当等于它)

            def rejected(url, body, want, name, words=''):
                """发一个预期被拒绝的请求: 核对状态码和原因"""
                c, o = pj('POST', url, body)
                check(c == want and o.get('ok') is False and words in o.get('msg', ''), '代理: ' + name, f'{c} {o.get("msg", o)}')

            rejected(PC, form(operatorId='100664', GID=G1), 403, '没带密钥回 403')
            rejected(PC + '?key=wrong', form(operatorId='100664', GID=G1), 403, '密钥不对回 403')
            rejected(PC + k, form(operatorId='100664'), 400, '缺 GID 回 400, 说明原因', 'GID')
            rejected(PC + k, form(operatorId='100664', GID='xyz'), 400, 'GID 不是 16 位回 400', 'GID')
            rejected(PC + k, form(operatorId='abc', GID=G1), 400, 'operatorId 不是数字回 400', 'operatorId')
            rejected(PC + k, b'', 400, '请求体是空的回 400', 'operatorId')
            rejected(PQ + k, form(qrCodeType='url', qrCode=QR), 400, 'qrCodeType 不是 device 或 channel 回 400', 'qrCodeType')
            rejected(PQ + k, form(qrCodeType='device', qrCode='12'), 400, 'qrCode 不是 16 位数字回 400', 'qrCode')
            rejected(PO + k, b'', 400, '概况没有给 gids 回 400', 'gids')
            rejected(PO + k, form(gids=G1 + ',XYZ'), 400, 'gids 里有不合格的编号回 400', 'gids')
            rejected(PC + k, b'x' * 5000, 413, '请求体超过 4096 字节回 413', '太大')

            # ---- 代理接口: 正常的查询 ----
            mock.calls.clear()
            c, o = pj('POST', PC + k, form(operatorId='100664', GID=G1.lower(), openId='evil', authorization='evil'))
            api, f, auth = mock.calls[-1] if mock.calls else (None, {}, None)
            check(c == 200 and o.get('ok') is True and o.get('cached') is None and o['platform'] == STATUS_OK,
                  '代理: 单桩状态 200, 平台的回答原样放在 platform 里', f'{c} {str(o)[:160]}')
            check(api == 'chargingBike.do' and f.get('openId') == 'o1' and f.get('GID') == G1 and f.get('operatorId') == '100664'
                  and str(f.get('timestamp', '')).isdigit() and auth == 'a1' and set(f) == {'openId', 'operatorId', 'GID', 'timestamp'},
                  '代理: 平台收到的是服务器自己的 openId 和令牌, GID 转成大写, timestamp 由服务器填; App 传的 openId、authorization 没有转发',
                  str((api, f, auth))[:120])
            check(isinstance(o.get('tokenAge'), int) and 0 <= o['tokenAge'] <= 5, '代理: tokenAge 是令牌换完到现在的秒数(和 /ping 一样)', str(o.get('tokenAge')))
            c, o = pj('POST', PQ + k, form(qrCodeType='device', qrCode=QR))
            check(c == 200 and o['platform'] == {'code': '00', 'msg': '成功', 'data': {'GID': G1, 'operatorId': '100664', 'deviceModel': 'dpc'}}
                  and mock.calls[-1][0] == 'getChargingBikeByQrCode.do' and set(mock.calls[-1][1]) == {'openId', 'qrCodeType', 'qrCode'}
                  and mock.calls[-1][2] == 'a1',
                  '代理: 扫码查设备 200, 回答原样; 平台收到的字段只有 openId、qrCodeType、qrCode', f'{c} {str(o)[:140]} || 平台收到: {mock.calls[-1]}')
            c, o = pj('POST', PC + k, form(operatorId='100664', GID=G_BAD))
            check(c == 200 and o['platform']['code'] == '400' and o['platform']['msg'] == '用户不存在或已注销',
                  '代理: 平台回业务错误码: HTTP 200, 回答原样', str(o.get('platform')))

            # ---- 代理接口: 平台说令牌不能用 ----
            mock.token = ('o1', 'a2')        # 平台认可的令牌换成了 a2, 令牌服务里还是 a1: 相当于令牌服务里的令牌已经作废
            mock.calls.clear()
            c, o = pj('POST', PC + k, form(operatorId='100664', GID=G1))
            check(c == 200 and o['platform']['code'] == '02' and o['platform']['msg'] == '用户令牌校验失败' and len(mock.calls) == 1,
                  '代理: 平台说令牌不能用、令牌服务里的令牌没有换: 原样转回, 不重发', str(o.get('platform')))
            mock.token = ('o1', 'a3')
            mock.on_call = lambda: http('POST', U, json.dumps({'openId': 'o1', 'authorization': 'a3'}).encode())   # 平台回答的同时, 令牌服务里换进了新令牌
            mock.calls.clear()
            c, o = pj('POST', PC + k, form(operatorId='100664', GID=G1))
            check(c == 200 and o['platform']['code'] == '00' and [x[2] for x in mock.calls] == ['a1', 'a3'],
                  '代理: 平台说令牌不能用、令牌服务里的令牌这期间换了: 用新令牌重发一次', str([x[2] for x in mock.calls]))

            # ---- 代理接口: 服务器没有问成平台 ----
            for name, attr in (('平台断开连接', 'fail'), ('平台回 HTTP 500', 'http500'), ('平台回的不是 JSON', 'garbage')):
                mock.calls.clear()
                setattr(mock, attr, 1)
                c, o = pj('POST', PC + k, form(operatorId='100664', GID=G1))
                check(c == 200 and o['platform']['code'] == '00' and len(mock.calls) == 2 and [x[2] for x in mock.calls] == ['a3', 'a3'],
                      '代理: 第一次%s: 立刻用同一个令牌重发一次, 第二次成功' % name, str([x[2] for x in mock.calls]))
            for name, attr, n in (('平台两次都断开连接', 'fail', 2), ('平台两次都回 HTTP 500', 'http500', 2),
                                  ('平台两次回的都不是 JSON', 'garbage', 2), ('平台两次都不回应(超时)', 'delay', 3.0)):
                mock.calls.clear()
                setattr(mock, attr, n)
                errors += 1
                c, o = pj('POST', PC + k, form(operatorId='100664', GID=G1))
                mock.delay = 0.0
                check(c == 502 and '重试一次' in o.get('msg', '') and len(mock.calls) == 2,
                      '代理: %s: 502, 原因里写明已经重试过一次' % name, f'{c} {o.get("msg")}')

            # ---- 代理接口: 全校页概况 ----
            mock.calls.clear()
            c, o = pj('POST', PO + k, form(gids=G1 + ',' + G2.lower() + ',' + G1))        # 有重复的、有小写的
            got = o.get('platform', {}).get('data', {}).get('deviceList', [])
            check(c == 200 and o.get('cached') == 0.0 and [e['GID'] for e in got] == [G1, G2] and o['platform']['code'] == '00'
                  and o['platform']['msg'] == '查询成功' and o['platform']['data'].get('total') == 5,
                  '代理: 概况只返回名单里的设备(去重、不分大小写), 平台回答里别的字段原样保留', str(got)[:80])
            f = mock.calls[0][1]
            check(mock.calls[0][0] == 'getNearDevice.do' and f['latitudeAndLongitude'] == '116.316,39.960' and f['distance'] == '1500'
                  and f['offSet'] == '0' and f['pageSize'] == '500' and f['operatorId'] == '100664' and f['openId'] == 'o1'
                  and str(f.get('timestamp', '')).isdigit() and len(f) == 7,
                  '代理: 概况向平台查的参数是服务器里写死的那一组(学校中心 1.5 公里), 加上 openId 和 timestamp', str(f))
            c, o2 = pj('POST', PO + k, form(gids=G3))
            check(c == 200 and [e['GID'] for e in o2['platform']['data']['deviceList']] == [G3] and 0 <= o2['cached'] <= 2
                  and len(mock.calls) == 1, '代理: 缓存时间内(测试里 2 秒)再问概况: 不问平台, 用同一份回答, 只返回这次要的设备; cached 是几秒前取的',
                  f"{o2.get('cached')} 平台被问 {len(mock.calls)} 次")
            time.sleep(2.2)
            c, o3 = pj('POST', PO + k, form(gids=G1))
            check(c == 200 and o3['cached'] == 0.0 and len(mock.calls) == 2, '代理: 过了缓存时间再问: 重新问平台', f"{o3.get('cached')} {len(mock.calls)}")
            time.sleep(2.2)               # 等缓存过期, 下面的请求才会真的去问平台
            mock.token = ('o1', 'a9')
            mock.calls.clear()
            c, o = pj('POST', PO + k, form(gids=G1))
            check(c == 200 and o['platform']['code'] == '02' and o.get('cached') is None, '代理: 概况--平台说令牌不能用(令牌没换): 原样转回, 不缓存', str(o))
            c, o = pj('POST', PO + k, form(gids=G1))
            check(len(mock.calls) == 2, '代理: 概况--上一次的回答没有被缓存, 这一次又问了平台', str(len(mock.calls)))
            mock.token = ('o1', 'a3')
            mock.calls.clear()
            mock.delay = 0.6
            results = []

            def one():
                results.append(pj('POST', PO + k, form(gids=G1))[0])

            ts = [threading.Thread(target=one) for _ in range(5)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            mock.delay = 0.0
            check(results == [200] * 5 and len(mock.calls) == 1, '代理: 5 个请求同时问概况, 平台只被问了一次, 5 个都拿到回答', str(results))

            # ---- 代理接口: 服务器自己的问题 ----
            os.remove(state_file)          # 新实例启动时会从状态文件读回令牌; 这次要的是"还没有令牌", 先删掉它
            base = restart2('代理: 换一个新实例(令牌服务里还没有令牌)', {'EV_PLATFORM_CONF': conf})
            PCk = base + '/platform/chargingBike.do' + k
            errors += 1
            c, o = pj('POST', PCk, form(operatorId='100664', GID=G1))
            check(c == 503 and '还没有令牌' in o.get('msg', ''), '代理: 令牌服务里还没有令牌: 503, 说明原因', f'{c} {o}')
            http('POST', base + '/update?key=' + KEY, json.dumps({'openId': 'o1', 'authorization': 'a3'}).encode())
            base = restart2('代理: 换一个新实例(平台的接口地址读不到)', {'EV_PLATFORM_CONF': tmp + '/no-such-platform.json'})
            errors += 1
            c, o = pj('POST', base + '/platform/chargingBike.do' + k, form(operatorId='100664', GID=G1))
            check(c == 503 and '平台的接口地址' in o.get('msg', ''), '代理: 服务器读不到平台的接口地址(配置文件不在): 503, 说明原因', f'{c} {o.get("msg")}')

            # ---- 代理接口: 计数、日志、限速(新的实例, 计数从头开始) ----
            base = restart2('代理: 换一个新实例(查计数和日志)', {'EV_PLATFORM_CONF': conf})
            k = '?key=' + KEY
            PC, PO, PS = base + '/platform/chargingBike.do', base + '/platform/getNearDevice.do', base + '/platform/stats'
            http('POST', base + '/update?key=' + KEY, json.dumps({'openId': 'o1', 'authorization': 'a3'}).encode())
            http('GET', base + '/ping')
            mock.calls.clear()
            for _ in range(3):
                pj('POST', PC + k, form(operatorId='100664', GID=G1))
            pj('POST', PO + k, form(gids=G1))
            pj('POST', PO + k, form(gids=G2))          # 在缓存时间内, 不问平台
            mock.fail = 2
            c, o = pj('POST', PC + k, form(operatorId='100664', GID=G1))
            check(c == 502, '代理: (给计数测试用)平台两次都断开连接, 502', str(c))
            c, o = pj('GET', PS + k)
            st = o.get('stats', {})
            check(c == 200 and st.get('chargingBike.do') == 4 and st.get('getNearDevice.do') == 2
                  and st.get('platform_calls') == len(mock.calls) == 3 + 1 + 2 and st.get('errors') == 1,
                  '代理: /platform/stats 的计数: 每个接口的次数、向平台问的次数(等于模拟平台收到的次数)、没问成的次数', str(st))
            c, o = pj('GET', PS)
            check(c == 403, '代理: /platform/stats 没带密钥回 403', str(c))
            # 密钥的位置: 不在第一个参数位置(部署脚本的验证段这样发过, 2026-12-02 之前会原样进日志)、在第一个位置但后面还有参数
            http('GET', base + '/devices?gids=' + G1 + '&key=' + KEY)
            http('GET', base + '/fixes?key=' + KEY + '&x=1')
            svc.stop()                                   # 让日志写盘
            log = open(log_file, 'rb').read().decode('utf-8', 'replace')
            check('/platform/' not in log, '代理: 日志里没有代理接口的请求(不记来源地址和时间)', log[-300:] if '/platform/' in log else '')
            check('GET /token' in log and 'GET /ping' in log, '其他接口照旧逐条记日志', '')
            check(KEY not in log and '/devices?gids=' + G1 + '&key=***' in log and '/fixes?key=***' in log,
                  '日志: 密钥不在第一个参数位置时也打码(路径和别的参数照旧记); 整个过程记下的日志里没有密钥',
                  '' if KEY not in log else '日志里有密钥: ' + str([l[:80] for l in log.splitlines() if KEY in l][:2]))
            check('Request timed out' not in log, '空闲的保持连接被关掉时不记日志', '')
            svc = Service(run2, tmp, env={'EV_PLATFORM_CONF': conf}, log=log_file)
            check(svc.up, '代理: 再换一个新实例(查限速)', svc.why_down())
            base = svc.base          # 新的实例: 到现在为止只收到过启动检查的那 1 个 /ping
            codes = [pj('POST', base + '/platform/chargingBike.do' + k, form(operatorId='x', GID=G1))[0] for _ in range(60)]
            with open(svc.err_file, 'rb') as f:
                err_tail = f.read().decode('utf-8', 'replace')[-400:]
            check(codes == [400] * 59 + [429], '代理: 限速同样按每个地址每分钟 60 个请求计',
                  str([i for i, x in enumerate(codes) if x != 400][:5]) + ' ' + str(codes[-3:]) + ('' if 0 not in codes else ' 服务错误输出末尾: ' + err_tail))
            # ============ 全校充电桩的名单 GET /piles(名单在服务器上维护; 规则文件 piles_rules.py 和自检在同一个目录) ============
            empty_dir = tmp + '/no_rules'
            os.makedirs(empty_dir, exist_ok=True)
            run3 = run.replace('"/opt/mitm"', '"%s"' % empty_dir)          # 这个实例找不到 piles_rules.py
            check(run3 != run, '全校名单: 能做出一个找不到规则文件的实例', '')
            P1 = [{'gid': 'FFFF000102116557', 'name': '北京理工大学5号教学楼1号机', 'lat': 39.957565, 'lng': 116.32295, 'address': '甲'},
                  {'gid': 'FFFF000102075629', 'name': '理工大学光电院教学楼北侧', 'lat': 39.96, 'lng': 116.316, 'address': ''}]
            P3 = dict(P1[0], gid='FFFF000102042270', name='理工大学京工风味食堂西侧', lat=39.96, lng=116.316, address='')
            raw1 = json.dumps(P1, ensure_ascii=False, indent=1).encode()
            sha = lambda raw: hashlib.sha256(raw).hexdigest()

            PLP = '/piles'          # pget 要的是路径, 不能带 http://主机(带了的话请求行里是整个地址, 服务不认, 回 404)

            def pget(conn, path, headers=None):
                """在一条连接上发一个 GET 并读完正文。返回 (状态码, 正文字节, 应答头里的 ETag)"""
                conn.request('GET', path, headers=headers or {})
                r = conn.getresponse()
                b = r.read()
                return r.status, b, r.getheader('ETag')

            base = restart2('全校名单: 换一个新实例', {'EV_PLATFORM_CONF': conf})
            PL = base + '/piles'
            if os.path.exists(piles_file):
                os.remove(piles_file)
            c, b = http('GET', PL); check(c == 403, '全校名单: 没带密钥 403', str(c))
            c, b = http('GET', PL + '?key=wrong'); check(c == 403, '全校名单: 错密钥 403', str(c))
            c, b = http('GET', PL + k); o = json.loads(b)
            check(c == 503 and o.get('ok') is False and 'school_piles.json' in o.get('msg', ''),
                  '全校名单: 名单文件还不存在时 503, 写明是哪个文件读不出来', f'{c} {str(o)[:100]}')
            open(piles_file, 'wb').write(raw1)
            c, b = http('GET', PL + k); o = json.loads(b)
            check(c == 200 and o.get('ok') is True and o['count'] == 2 and o['piles'] == P1 and o['version'] == sha(raw1),
                  '全校名单: 文件放进去之后(没有重启)下一个请求就是 200: 名单、数量、版本(文件内容的 SHA-256)都对', f'{c} {str(o)[:120]}')
            conn = httpclient.HTTPConnection('127.0.0.1', svc.port, timeout=10)
            c1, b1, etag = pget(conn, PLP + k)
            c2, b2, _ = pget(conn, PLP + k, {'If-None-Match': etag})
            c3, b3, _ = pget(conn, PLP + k, {'If-None-Match': '"0000"'})
            c4, b4, _ = pget(conn, '/ping')
            conn.close()
            check(c1 == 200 and etag == '"%s"' % sha(raw1), '全校名单: 200 的应答头 ETag 是加了引号的版本', f'{c1} {etag}')
            check(c2 == 304 and b2 == b'', '全校名单: 带一样的 If-None-Match 回 304, 没有正文', f'{c2} {len(b2)} 字节')
            check(c3 == 200 and json.loads(b3)['count'] == 2, '全校名单: 带的版本不对(名单变过了)回完整的名单', f'{c3} {len(b3)} 字节')
            check(c4 == 200, '全校名单: 304 之后这条连接还能接着用(保持连接没有被 304 破坏)', str(c4))
            BAD = [
                (b'not json', '不是合法的 JSON'),
                (b'\xff\xfe[]', '不是 UTF-8'),
                (b'[]', '至少'),
                (b'{"a": 1}', '数组'),
                (json.dumps([dict(P1[0], gid='FFFF00010211655g')], ensure_ascii=False).encode(), '16 位'),
                (json.dumps([P1[0], dict(P1[1], gid=P1[0]['gid'])], ensure_ascii=False).encode(), '重复'),
                (json.dumps([dict(P1[0], name='')], ensure_ascii=False).encode(), '名称'),
                (json.dumps([dict(P1[0], name=' 前后有空格 ')], ensure_ascii=False).encode(), '名称'),
                # 京工风味食堂西侧在平台上登记的坐标(学校以北约 10 公里): 不能原样放进名单
                (json.dumps([dict(P1[0], gid=P3['gid'], name=P3['name'], lat=40.03701, lng=116.35211)], ensure_ascii=False).encode(), '校园范围'),
                (json.dumps([dict(P1[0], lng='116.32')], ensure_ascii=False).encode(), '不是数字'),
                (json.dumps([dict(P1[0], extra=1)], ensure_ascii=False).encode(), '字段'),
                (json.dumps([P1[1], P1[0]], ensure_ascii=False).encode(), '排序'),
                (json.dumps([dict(P1[0], address='x' * 201)], ensure_ascii=False).encode(), '地址'),
                (json.dumps([P1[0]] * 301, ensure_ascii=False).encode(), '上限'),
            ]
            for n, (raw, word) in enumerate(BAD):
                open(piles_file, 'wb').write(raw)
                os.utime(piles_file, None)
                c, b = http('GET', PL + k); o = json.loads(b)
                check(c == 503 and o.get('ok') is False and word in o.get('msg', ''),
                      '全校名单: 不合格的名单(%d) -> 503, 原因里写明"%s"' % (n + 1, word), f'{c} {o.get("msg", "")[:90]}')
            open(piles_file, 'wb').write(raw1)
            t = time.time()
            os.utime(piles_file, (t, t + 5))                      # 内容没变, 修改时间变了: 版本只看内容
            conn = httpclient.HTTPConnection('127.0.0.1', svc.port, timeout=10)
            c1, b1, etag = pget(conn, PLP + k)
            c2, b2, _ = pget(conn, PLP + k, {'If-None-Match': '"%s"' % sha(raw1)})
            conn.close()
            check(c1 == 200 and etag == '"%s"' % sha(raw1) and c2 == 304, '全校名单: 文件重写了一遍但内容没变: 版本不变, 照样 304', f'{c1} {c2}')
            raw2 = json.dumps([P1[0], P3, P1[1]], ensure_ascii=False, indent=1).encode()      # 按名称排好序的三台
            open(piles_file, 'wb').write(raw2)
            conn = httpclient.HTTPConnection('127.0.0.1', svc.port, timeout=10)
            c1, b1, etag2 = pget(conn, PLP + k)
            c2, b2, _ = pget(conn, PLP + k, {'If-None-Match': etag})          # 还拿着上一版的版本: 应回完整的新名单
            conn.close()
            o = json.loads(b1) if c1 == 200 else {}
            check(c1 == 200 and o.get('count') == 3 and o.get('piles') == [P1[0], P3, P1[1]] and o.get('version') == sha(raw2)
                  and c2 == 200 and json.loads(b2).get('count') == 3,
                  '全校名单: 发布了新名单(替换文件, 没有重启): 下一个请求就是新的; 带旧版本来的也拿到新的', f'{c1} {o.get("count")} {c2}')
            log_file3 = tmp + '/service_piles.log'
            svc.stop()
            svc = Service(run2, tmp, env={'EV_PLATFORM_CONF': conf}, log=log_file3)
            check(svc.up, '全校名单: 再换一个新实例(查日志)', svc.why_down())
            http('GET', svc.base + '/piles' + k)
            http('GET', svc.base + '/ping')
            http('GET', svc.base + '/piles' + k)
            with open(log_file3, 'rb') as f:
                log = f.read().decode('utf-8', 'replace')
            # /ping 有两行: 启动时探测的那一次和上面这一次
            check('/piles' not in log and log.count('GET /ping') == 2, '全校名单: 日志里没有 /piles 的请求(不逐条记日志), 其他接口照旧', log[-200:])
            svc.stop()
            svc = Service(run3, tmp, env={'EV_PLATFORM_CONF': conf})
            check(svc.up, '全校名单: 规则文件找不到的实例也能启动(只在有人问名单时才去读规则)', svc.why_down())
            c, b = http('GET', svc.base + '/piles' + k); o = json.loads(b)
            check(c == 503 and 'piles_rules' in o.get('msg', ''), '全校名单: 规则文件(piles_rules.py)找不到时 503, 写明原因',
                  f'{c} {o.get("msg", "")[:100]}')
            c, b = http('GET', svc.base + '/ping'); check(c == 200, '全校名单: 规则文件找不到不影响别的接口(/ping 照常)', str(c))

            # ============ 概况补查、扫码接口接受插口码(patch_token_store_byid.py) ============
            GA, GB, GC = 'FFFF000102075629', 'FFFF000102042270', 'FFFF000102116557'     # 名单 raw2 里的三台: 模拟平台的附近回答里都没有它们
            base = restart2('补查: 换一个新实例(名单三台, 都不在附近设备的回答里)', {'EV_PLATFORM_CONF': conf})
            k = '?key=' + KEY
            PC, PQ, PO, PS = (base + p for p in ('/platform/chargingBike.do', '/platform/getChargingBikeByQrCode.do',
                                                 '/platform/getNearDevice.do', '/platform/stats'))
            http('POST', base + '/update?key=' + KEY, json.dumps({'openId': 'o1', 'authorization': 'a3'}).encode())
            mock.token = ('o1', 'a3')
            STATUS_BY_GID.clear()
            STATUS_BY_GID[GA] = {"code": "00", "msg": "查询成功", "data": {"deviceName": "甲", "channelMap": {
                "1": {"channelStatus": "I", "userId": 6098554}, "2": {"channelStatus": "C", "userId": 5453426},
                "3": {"channelStatus": "I"}, "4": {"channelStatus": "O"}, "5": {"channelStatus": "D"}}}}
            STATUS_BY_GID[GB] = {"code": "400", "msg": "设备处于离线状态!"}
            STATUS_BY_GID[GC] = {"code": "400", "msg": "请到归属运营商下消费!"}

            def overview(url, gids):
                """问一次概况。返回 (状态码, 回答, 设备列表, 平台收到的请求)"""
                mock.calls.clear()
                c, o = pj('POST', url, form(gids=gids))
                p = o.get('platform') if isinstance(o.get('platform'), dict) else {}
                return c, o, p.get('data', {}).get('deviceList', []), list(mock.calls)

            c, o, got, calls = overview(PO + k, ','.join([GA, GB, GC, G1, G_BAD]))
            ent = {e.get('GID'): e for e in got}
            check(c == 200 and o.get('cached') == 0.0 and sorted(ent) == sorted([G1, GA, GB]),
                  '补查: 概况 = 附近回答里的设备 + 补查到的设备; 平台回别的错误的(GC)、不在名单上的(G_BAD)不并进去', f'{c} {sorted(ent)}')
            check(ent.get(GA) == {'GID': GA, 'deviceName': '甲', 'allChannel': 5, 'freeChannel': 2, 'deviceStatus': '在线', 'byId': True},
                  '补查: 在线的设备换算成空闲数(只数状态 I 的插口)、总数、在线, 带 byId=true', str(ent.get(GA)))
            check(ent.get(GB) == {'GID': GB, 'deviceStatus': '离线', 'byId': True}, '补查: 平台说"设备处于离线状态": 记为离线, 没有插口数', str(ent.get(GB)))
            check('byId' not in ent[G1] and 'userId' not in json.dumps(o), '补查: 附近回答里的设备不带 byId; 应答里没有平台回答里的用户编号', '')
            one = [x for x in calls if x[0] == 'chargingBike.do']
            check(len(calls) == 4 and sum(1 for x in calls if x[0] == 'getNearDevice.do') == 1 and sorted(x[1]['GID'] for x in one) == sorted([GA, GB, GC])
                  and all(x[1].get('operatorId') == '100664' and x[1].get('openId') == 'o1' and str(x[1].get('timestamp', '')).isdigit()
                          and set(x[1]) == {'openId', 'operatorId', 'GID', 'timestamp'} and x[2] == 'a3' for x in one),
                  '补查: 平台收到 1 次附近查询 + 名单里缺的 3 台各 1 次单桩状态(运营商 100664, 服务器自己的 openId、令牌、timestamp)',
                  str([(x[0], x[1].get('GID')) for x in calls]))
            c, o, got, calls = overview(PO + k, GB)
            check(c == 200 and [e['GID'] for e in got] == [GB] and 0 <= o.get('cached', -1) <= 2 and calls == [],
                  '补查: 缓存时间内再问: 不问平台, 只返回这次要的设备(补查的结果也共用)', f"{o.get('cached')} 平台被问 {len(calls)} 次")
            c, o, got, calls = overview(PO + k, G1)
            check(c == 200 and [e['GID'] for e in got] == [G1] and calls == [], '补查: 只要附近回答里有的设备时, 补查到的不并进来', str([e['GID'] for e in got]))
            time.sleep(2.2)
            STATUS_BY_GID[GC] = {"code": "00", "msg": "查询成功", "data": {"deviceName": "乙", "channelMap": {}}}       # 成功, 但没有插口数据
            STATUS_BY_GID[GB] = {"code": "00", "msg": "查询成功", "data": {"deviceName": "丙", "channelMap": {"1": {"channelStatus": "C"}}}}
            c, o, got, calls = overview(PO + k, ','.join([GA, GB, GC]))
            ent = {e.get('GID'): e for e in got}
            check(c == 200 and o.get('cached') == 0.0 and sorted(ent) == sorted([GA, GB])
                  and (ent[GB]['freeChannel'], ent[GB]['allChannel'], ent[GB]['deviceStatus'], ent[GB]['deviceName']) == (0, 1, '在线', '丙'),
                  '补查: 过了缓存时间再问: 重新问附近和单桩状态, 按这次的回答来; 成功但没有插口数据的(GC)不并进去', str(sorted(ent)))
            time.sleep(2.2)
            mock.fault_api, mock.fail = 'chargingBike.do', 6            # 3 台各两次都不回应(立刻重试的那一次也不回应); 附近查询不受影响
            c, o, got, calls = overview(PO + k, ','.join([GA, GB, GC, G1]))
            mock.fault_api = None
            n_one = sum(1 for x in calls if x[0] == 'chargingBike.do')
            check(c == 200 and o.get('cached') == 0.0 and [e['GID'] for e in got] == [G1] and mock.fail == 0 and n_one == 6,
                  '补查: 单桩状态两次都没问成: 概况照常 200, 附近的设备照常返回, 补查的 3 台这一次不并进去(不拿旧的顶替)',
                  f'{c} {[e.get("GID") for e in got]} 单桩状态被问 {n_one} 次')
            c, o = pj('GET', PS + k)
            st = o.get('stats', {})
            check(c == 200 and st.get('byid_calls') == 9 and st.get('byid_failed') == 5 and st.get('getNearDevice.do') == 5
                  and st.get('platform_calls') == 15 and st.get('errors', 0) == 0,      # 没有 502/503 时 errors 这个键根本不会出现
                  '补查: 计数: 补查问平台 9 次(3 轮 x 3 台), 没并进去 5 次(别的错误 1、没有插口数据 1、没问成 3), 向平台一共 15 次(附近 3 次 + 补查 9 次 + 没问成后立刻重试 3 次), 概况被问 5 次, 没有 502/503', str(st))
            # 上限: 换一个 BYID_MAX = 2 的实例(名单三台, 只补查名单顺序的前两台)
            check(run2.count('BYID_MAX = 20') == 1, '补查: 上限 BYID_MAX 在文件里恰好出现一次', '')
            svc.stop()
            svc = Service(run2.replace('BYID_MAX = 20', 'BYID_MAX = 2'), tmp, env={'EV_PLATFORM_CONF': conf})
            check(svc.up, '补查: 换一个上限是 2 台的实例', svc.why_down())
            base = svc.base
            http('POST', base + '/update?key=' + KEY, json.dumps({'openId': 'o1', 'authorization': 'a3'}).encode())
            PO2 = base + '/platform/getNearDevice.do' + k
            c, o, got, calls = overview(PO2, ','.join([GA, GB, GC]))
            one = sorted(x[1]['GID'] for x in calls if x[0] == 'chargingBike.do')
            check(c == 200 and one == sorted([GC, GB]) and [e['GID'] for e in got] == [GB],
                  '补查: 一次最多补查上限台(名单顺序的前两台): 第三台这次没有问、也不在回答里', f'{one} {[e["GID"] for e in got]}')
            open(piles_file, 'wb').write(b'not json')
            time.sleep(2.2)
            c, o, got, calls = overview(PO2, ','.join([GA, GB, GC]))
            check(c == 200 and got == [] and [x[0] for x in calls] == ['getNearDevice.do'],
                  '补查: 名单读不出来时不补查, 附近的设备照常返回(这里没有要的设备, 所以是空的)', f'{c} {[x[0] for x in calls]}')
            raw4 = json.dumps([P1[0], P3, {'gid': G1, 'name': '附近回答里有的那台', 'lat': 39.957, 'lng': 116.319, 'address': ''}],
                              ensure_ascii=False, indent=1).encode()
            open(piles_file, 'wb').write(raw4)                         # 名单里放上附近回答里有的一台(G1), 按名称排在最后
            time.sleep(2.2)
            c, o, got, calls = overview(PO2, ','.join([GA, GB, GC, G1]))
            one = sorted(x[1]['GID'] for x in calls if x[0] == 'chargingBike.do')
            check(c == 200 and one == sorted([GB, GC]) and G1 not in one and sorted(e['GID'] for e in got) == [GB, G1] and sum(1 for e in got if e['GID'] == G1) == 1
                  and 'byId' not in next(e for e in got if e['GID'] == G1),
                  '补查: 名单上、附近回答里也有的设备(G1)不再按编号查, 回答里只有附近的那一条', f'{one} {[e["GID"] for e in got]}')
            open(piles_file, 'wb').write(raw2)
            # ---- 扫码接口接受插口码 ----
            PQ = base + '/platform/getChargingBikeByQrCode.do'      # 现在用的是上限是 2 台的那个实例
            c, o = pj('POST', PQ + k, form(qrCodeType='channel', qrCode=QR_C))
            check(c == 200 and o['platform'] == {'code': '00', 'msg': '查询成功', 'data': {'GID': G3, 'channelNo': '2', 'deviceModel': 'dpc', 'operatorId': '100664'}}
                  and mock.calls[-1][0] == 'getChargingBikeByQrCode.do' and mock.calls[-1][1] == {'openId': 'o1', 'qrCodeType': 'channel', 'qrCode': QR_C},
                  '扫码: 插口码(qrCodeType=channel) 200, 平台的回答原样转回; 平台收到的类型是 channel', f'{c} {str(o)[:120]}')
            rejected(PQ + k, form(qrCodeType='CHANNEL', qrCode=QR_C), 400, 'qrCodeType 大写的 CHANNEL 回 400(只认小写)', 'qrCodeType')
            rejected(PQ + k, form(qrCodeType='device channel', qrCode=QR_C), 400, 'qrCodeType 里夹着别的字回 400', 'qrCodeType')
            rejected(PQ + k, form(qrCodeType='channel', qrCode='12'), 400, '插口码不是 16 位数字回 400', 'qrCode')
            c, o = pj('POST', PQ + k, form(qrCodeType='device', qrCode=QR_C))
            check(c == 200 and o['platform'] == {'code': '400', 'msg': '设备未注册'},
                  '扫码: 把插口码当设备码去查: 字段合格所以转给平台, 平台说设备未注册, 原样转回', str(o.get('platform')))
            c, o = pj('POST', PQ + k, form(qrCodeType='device', qrCode=QR))
            check(c == 200 and o['platform']['data']['GID'] == G1, '扫码: 设备码照旧', str(o.get('platform')))
        mock.shutdown()
        mock.server_close()
    finally:
        if svc is not None:
            svc.stop()
        errs = ''
        for n in sorted(os.listdir(tmp)):
            if n.startswith('err_') and os.path.getsize(os.path.join(tmp, n)):
                with open(os.path.join(tmp, n), 'rb') as f:
                    errs += '%s: %s\n' % (n, f.read().decode('utf-8', 'replace')[-300:])
        check(not errs, '服务运行期间没有异常输出(各个实例的错误输出都是空的)', errs[-600:])
        # 启动探测以外的每一个请求都应当连得上。失败一次都算不过, 即使别的检查项碰巧没受影响
        check(not CONN_ERR, '整个过程中没有连不上的请求(共 %d 次失败)' % len(CONN_ERR), '\n'.join(CONN_ERR)[:1500])
        shutil.rmtree(tmp, ignore_errors=True)
    print('FAILED_CASES', bad)
    sys.exit(1 if bad else 0)


main()
