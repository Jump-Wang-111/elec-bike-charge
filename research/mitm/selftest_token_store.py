"""本地演练(不连服务器): 用服务器版 token_store.py 的一份拷贝, 验证
  1. 两个补丁脚本能依次打上: 先增加 GET /devices 接口(patch_token_store.py),
     再给它增加按设备编号过滤(patch_token_store_gids.py)。
     每个补丁都只新增行, 不删除也不改动原有任何一行; 重复执行是幂等的
  2. 打完补丁的服务: /devices 的行为(整张表、按编号过滤、各种错误情况), 以及原有接口没有被改坏
用法: python -I mitm/selftest_token_store.py [源文件]
     源文件默认是 mitm/_server_token_store.py(两个补丁都没打的版本, 含密钥, 仅本地使用)。
     也可以给一份线上文件的拷贝(已带 /devices): 此时第一个补丁应报告 already patched, 第二个正常打上。
     在服务器上部署之前, 就是用线上文件的副本来跑一遍。
"""
import difflib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '_server_token_store.py')
KEY = 'selftest-key-0123456789'
# 每个补丁预期新增的行数
ADDED = {'patch_token_store.py': 18, 'patch_token_store_gids.py': 20}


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


def main():
    bad = 0

    def check(ok, name, detail=''):
        nonlocal bad
        bad += (not ok)
        print(('PASS' if ok else 'FAIL'), name.ljust(30), detail)

    src = open(SRC, encoding='utf-8').read()
    tmp = tempfile.mkdtemp().replace('\\', '/')
    srv = tmp + '/token_store.py'
    open(srv, 'w', encoding='utf-8').write(src)

    # 1. 依次打两个补丁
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

    p1_first = 'DEVICES_FILE' not in src
    p2_first = 'def _query' not in src
    apply('patch_token_store.py', p1_first)
    apply('patch_token_store_gids.py', p2_first)
    new = open(srv, encoding='utf-8').read()
    apply('patch_token_store.py', False)            # 再执行一遍: 幂等
    apply('patch_token_store_gids.py', False)
    check(open(srv, encoding='utf-8').read() == new, '两个补丁重复执行后内容不变', '')

    # 2. 启动打完补丁的服务(换成临时端口、临时路径、测试密钥)
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    dev_file, state_file = tmp + '/devices.json', tmp + '/state.json'
    run = re.sub(r'^ACCESS_KEY = .*$', f'ACCESS_KEY = "{KEY}"', new, flags=re.M)
    run = run.replace('PORT = 8734', f'PORT = {port}')
    run = run.replace('"/opt/mitm/data/devices.json"', f'"{dev_file}"').replace('"/opt/evcharge/token.json"', f'"{state_file}"')
    run_file = tmp + '/run.py'
    open(run_file, 'w', encoding='utf-8').write(run)
    p = subprocess.Popen([PY, '-I', run_file], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f'http://127.0.0.1:{port}'
    up = False
    for _ in range(60):
        if p.poll() is not None:
            break
        if http('GET', base + '/ping')[0] == 200:
            up = True
            break
        time.sleep(0.1)
    try:
        check(up, '服务能启动', '' if up else '子进程已退出: ' + p.stderr.read().decode('utf-8', 'replace')[-200:])
        if up:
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
            c, b = http('GET', D + k + '&gids=FFFF000102108484')
            check(c == 200 and json.loads(b).get('devices') == {'FFFF000102108484': E['FFFF000102108484']},
                  'gids 最后再查一次', str(c))
    finally:
        p.terminate(); p.wait(5)
    for f in os.listdir(tmp):
        os.remove(tmp + '/' + f)
    os.rmdir(tmp)
    print('FAILED_CASES', bad)
    sys.exit(1 if bad else 0)


main()
