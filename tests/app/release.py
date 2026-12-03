#!/usr/bin/env python3
"""测试用: 管理本机测试用令牌服务(tests/server/test_server.py)上的"App 更新"发布。
用法(在项目根目录):
  python -I tests/app/release.py show
  python -I tests/app/release.py set <安装包> [--version-name X] [--notes "更新内容"]
        复制进 incoming 并发布。版本号、版本名、签名证书的指纹从安装包里读(aapt、apksigner); --version-name 可以改显示用的版本名
  python -I tests/app/release.py corrupt     把当前发布的安装包换成同样大小的随机内容(测 App 的"校验值不对")
  python -I tests/app/release.py rollback
  python -I tests/app/release.py clear
发布用的是 server/app_release.py(和服务器上同一个), 目录是系统临时目录下的 evcharge_test_service/server/app,
和 test_server.py 用的是同一个。要先运行 test_server.py。
每次改动之后问一遍正在运行的测试服务(/app/latest): 它报的版本必须和发布目录里的一致, 不一致按"没有做成"处理、退出码 1
(2026-12-03: 目录调整后这里的 APP 少写了一层 server/, 发布进了测试服务不读的目录, 每条命令却都报告成功)。
退出码: 0 做成了; 1 没有做成(例如服务器上已有另一个签名发布的版本, 先 clear)
"""
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SERVER = os.path.join(ROOT, 'server')
APP = os.path.join(tempfile.gettempdir(), 'evcharge_test_service', 'server', 'app')      # = tests/server/test_server.py 里的 SDIR + '/app'
LATEST = 'http://127.0.0.1:18734/app/latest?key=selftest-key-0123456789'                  # 问正在运行的测试服务
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # 一律直连, 不看代理设置


def tool(*args):
    r = subprocess.run([sys.executable, '-I', os.path.join(SERVER, 'app_release.py'), '--dir', APP] + list(args),
                       capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def on_disk():
    """发布目录里现在的版本 (版本号, 校验值); 还没发布过返回 None"""
    p = os.path.join(APP, 'release.json')
    if not os.path.exists(p):
        return None
    d = json.load(open(p, encoding='utf-8'))
    return d['versionCode'], d['sha256']


def served():
    """测试服务在 /app/latest 里报的版本 (版本号, 校验值); 还没发布过返回 None"""
    with DIRECT.open(LATEST, timeout=5) as r:
        d = json.load(r)
    rel = d.get('release')
    return (rel['versionCode'], rel['sha256']) if d.get('ok') and rel else None


def agree():
    """改动之后问一遍测试服务: 它报的必须和发布目录里的一致。返回 0(一致) 或 1(不一致、问不到、读不懂)"""
    try:
        disk, net = on_disk(), served()
    except OSError as e:                      # 连不上, 或者服务器回了 403/503
        print('测试服务(18734)问不到: %s' % e)
        return 1
    except (ValueError, KeyError, TypeError) as e:
        print('版本信息文件或测试服务的应答读不懂: %s' % e)
        return 1
    if disk != net:
        print('不一致: 发布目录 %s 里是 %s, 测试服务(18734)报的是 %s' % (APP, disk, net))
        return 1
    print('测试服务(18734)报的版本和发布目录里的一致: %s' % (
        '还没发布过' if disk is None else '版本号 %d, 校验值 %s…' % (disk[0], disk[1][:16])))
    return 0


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    a = sys.argv[1:]
    if not a or a[0] not in ('show', 'set', 'corrupt', 'rollback', 'clear'):
        print(__doc__)
        return 1
    if not os.path.isdir(os.path.dirname(APP)):
        print('还没有 %s: 先运行 tests/server/test_server.py' % os.path.dirname(APP))
        return 1
    if a[0] == 'show':
        rc, out = tool('show')
        print(out)
        return rc
    if a[0] == 'set':
        apk = os.path.abspath(a[1])
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import publish_apk
        pkg, code, name, signer = publish_apk.apk_info(apk)
        version_name = a[a.index('--version-name') + 1] if '--version-name' in a else name
        notes = a[a.index('--notes') + 1] if '--notes' in a else ''
        os.makedirs(os.path.join(APP, 'incoming'), exist_ok=True)
        up = os.path.join(APP, 'incoming', 'test-%d.apk' % code)
        shutil.copyfile(apk, up)
        notes_file = os.path.join(APP, 'incoming', 'test-notes.txt')
        open(notes_file, 'w', encoding='utf-8', newline='\n').write(notes)
        size, sha = os.path.getsize(up), hashlib.sha256(open(up, 'rb').read()).hexdigest()
        print('安装包: %s %s (版本号 %d), %d 字节, 签名 %s…' % (pkg, name, code, size, signer[:16]))
        rc, out = tool('publish', '--file', os.path.basename(up), '--version-code', str(code), '--version-name', version_name,
                       '--size', str(size), '--sha256', sha, '--signer', signer, '--notes-file', notes_file)
        print(out)
        return rc or agree()
    if a[0] == 'corrupt':
        rel = json.load(open(os.path.join(APP, 'release.json'), encoding='utf-8'))
        path = os.path.join(APP, rel['file'])
        size = os.path.getsize(path)
        open(path, 'wb').write(bytes(random.Random(7).randrange(256) for _ in range(size)))
        print('已经把 %s 换成同样大小(%d 字节)的随机内容' % (rel['file'], size))
        return agree()
    rc, out = tool(a[0])
    print(out)
    return rc or agree()


sys.exit(main())
