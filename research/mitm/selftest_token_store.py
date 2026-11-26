"""本地演练(不连服务器): 用服务器版 token_store.py 的一份拷贝, 验证
  1. 四个补丁脚本能依次打上: 先增加 GET /devices 接口(patch_token_store.py), 再给它增加按设备编号过滤
     (patch_token_store_gids.py), 再增加现场记录的桩位置 POST /fix 和 GET /fixes(patch_token_store_fixes.py),
     再增加 App 更新的 GET /app/latest 和 GET /app/apk(patch_token_store_app.py)。
     每个补丁都只新增行, 不删除也不改动原有任何一行; 重复执行是幂等的
  2. 打完补丁的服务: /devices 的行为(整张表、按编号过滤、各种错误情况), 以及原有接口没有被改坏
  3. /fix 与 /fixes: 检查(编号、范围、精度、名字、请求体大小)、分组(一组、两组、并列取先记录的、与上传先后无关)、
     名字的整理和排列、文件(临时文件不残留、损坏、写盘失败、100 条上限)、维护工具 fixes_tool.py、
     20 个请求同时上传、与另一份独立计算的分组结果逐项比对、服务重启后数据还在、限速对新接口也生效
  4. App 更新: 没发布、发布(app_release.py)、/app/latest 的各项信息、/app/apk 整包下载逐字节一致、
     各种 Range(开头、中间到末尾、末尾一段、起点超出、写得不对)、版本信息损坏、安装包不在或大小对不上、
     发布三版只留两版、回退、七种不合格的发布都被拒绝、撤掉发布、服务重启后还在、限速
用法: python -I mitm/selftest_token_store.py [源文件]
     源文件默认是 mitm/_server_token_store.py(四个补丁都没打的版本, 含密钥, 仅本地使用)。
     也可以给一份线上文件的拷贝(已带前几个补丁): 此时那几个补丁应报告 already patched, 其余正常打上。
     在服务器上部署之前, 就是用线上文件的副本来跑一遍。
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
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '_server_token_store.py')
KEY = 'selftest-key-0123456789'
# 每个补丁预期新增的行数
ADDED = {'patch_token_store.py': 18, 'patch_token_store_gids.py': 20, 'patch_token_store_fixes.py': 212,
         'patch_token_store_app.py': 133}
# 每个补丁打上之后, 文件里一定有、打之前一定没有的一串字符(用来判断是不是已经打过)
SENTINEL = {'patch_token_store.py': 'DEVICES_FILE', 'patch_token_store_gids.py': 'def _query',
            'patch_token_store_fixes.py': 'FIXES_FILE', 'patch_token_store_app.py': 'APP_DIR'}
# 上传类检查用的桩编号(都是预置名单里真实的编号); 基准点在信息科技实验楼南侧
G1, G2, G3 = 'FFFF000102078890', 'FFFF000102079310', 'FFFF000102108484'
G4, G5, G6, G0 = 'FFFF000102075629', 'FFFF000102079077', 'FFFF000102124018', 'FFFF000000000000'
P_LAT, P_LNG = 39.95710, 116.31920
N5, E5 = 5 / 111320, 5 / 85380              # 向北 5 米、向东 5 米对应的度数
S300 = 300 / 111320


def http(method, url, body=None):
    """返回 (状态码, 响应体)。连不上时状态码为 0"""
    req = urllib.request.Request(url, data=body, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError as e:
        return 0, repr(e).encode()


class Service:
    """打完补丁的服务的一个运行实例(临时端口, 临时文件, 测试密钥)"""

    def __init__(self, run_text, tmp):
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        self.port = s.getsockname()[1]
        s.close()
        self.file = '%s/run_%d.py' % (tmp, self.port)
        open(self.file, 'w', encoding='utf-8').write(run_text.replace('PORT = 8734', 'PORT = %d' % self.port))
        self.proc = subprocess.Popen([PY, '-I', self.file], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.base = 'http://127.0.0.1:%d' % self.port
        self.up = False
        for _ in range(60):
            if self.proc.poll() is not None:
                break
            if http('GET', self.base + '/ping')[0] == 200:
                self.up = True
                break
            time.sleep(0.1)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)

    def why_down(self):
        """没有起来时, 子进程的最后一段输出"""
        return '' if self.up else '子进程已退出: ' + self.proc.stderr.read().decode('utf-8', 'replace')[-200:]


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

    # 1. 依次打四个补丁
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

    patches = list(ADDED)
    for script in patches:
        apply(script, SENTINEL[script] not in src)
    new = open(srv, encoding='utf-8').read()
    for script in patches:                      # 再执行一遍: 幂等
        apply(script, False)
    check(open(srv, encoding='utf-8').read() == new, '四个补丁重复执行后内容不变', '')

    # 2. 启动打完补丁的服务(换成临时端口、临时路径、测试密钥)
    dev_file, state_file = tmp + '/devices.json', tmp + '/state.json'
    fix_file, fix_lock = tmp + '/fixes.json', tmp + '/fixes.lock'
    app_dir = tmp + '/app'
    run = re.sub(r'^ACCESS_KEY = .*$', f'ACCESS_KEY = "{KEY}"', new, flags=re.M)
    for a, b in (('"/opt/mitm/data/devices.json"', dev_file), ('"/opt/evcharge/token.json"', state_file),
                 ('"/opt/evcharge/fixes.json"', fix_file), ('"/opt/evcharge/fixes.lock"', fix_lock),
                 ('"/opt/evcharge/app"', app_dir)):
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
            c, b = http('GET', base + '/ping'); check(c == 200 and json.loads(b)['ok'], '/ping', str(c))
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
    finally:
        if svc is not None:
            svc.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    print('FAILED_CASES', bad)
    sys.exit(1 if bad else 0)


main()
