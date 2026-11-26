#!/usr/bin/env python3
"""测试用: 管理本机测试用令牌服务(research/_fix/test_server.py)上的"App 更新"发布。
用法(在项目根目录):
  python -I research/_upd/release.py show
  python -I research/_upd/release.py set <安装包> [--version-name X] [--notes "更新内容"]
        复制进 incoming 并发布。版本号、版本名、签名证书的指纹从安装包里读(aapt、apksigner); --version-name 可以改显示用的版本名
  python -I research/_upd/release.py corrupt     把当前发布的安装包换成同样大小的随机内容(测 App 的"校验值不对")
  python -I research/_upd/release.py rollback
  python -I research/_upd/release.py clear
发布用的是 research/mitm/app_release.py(和服务器上同一个), 目录是系统临时目录下的 evcharge_test_service/app,
和 test_server.py 用的是同一个。要先运行 test_server.py。
退出码: 0 做成了; 1 没有做成(例如服务器上已有另一个签名发布的版本, 先 clear)
"""
import hashlib
import os
import random
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MITM = os.path.join(ROOT, 'research', 'mitm')
APP = os.path.join(tempfile.gettempdir(), 'evcharge_test_service', 'app')


def tool(*args):
    r = subprocess.run([sys.executable, '-I', os.path.join(MITM, 'app_release.py'), '--dir', APP] + list(args),
                       capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    a = sys.argv[1:]
    if not a or a[0] not in ('show', 'set', 'corrupt', 'rollback', 'clear'):
        print(__doc__)
        return 1
    if not os.path.isdir(os.path.dirname(APP)):
        print('还没有 %s: 先运行 research/_fix/test_server.py' % os.path.dirname(APP))
        return 1
    if a[0] == 'show':
        rc, out = tool('show')
        print(out)
        return rc
    if a[0] == 'set':
        apk = os.path.abspath(a[1])
        sys.path.insert(0, MITM)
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
        return rc
    if a[0] == 'corrupt':
        import json
        rel = json.load(open(os.path.join(APP, 'release.json'), encoding='utf-8'))
        path = os.path.join(APP, rel['file'])
        size = os.path.getsize(path)
        open(path, 'wb').write(bytes(random.Random(7).randrange(256) for _ in range(size)))
        print('已经把 %s 换成同样大小(%d 字节)的随机内容' % (rel['file'], size))
        return 0
    rc, out = tool(a[0])
    print(out)
    return rc


sys.exit(main())
