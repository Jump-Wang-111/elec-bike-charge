#!/usr/bin/env python3
"""本机的测试用令牌服务: 用四个补丁把令牌服务打成一份可运行的版本, 在本机前台运行(端口 18734, 测试密钥)。
模拟器里的 App 把服务器地址设成 http://10.0.2.2:18734/?key=selftest-key-0123456789 之后, 上传类的测试都落在这个服务上,
不会往真实服务器的数据里写东西。它没有平台令牌, 所以 App 的状态查询会报"尚无令牌": 这是测试环境造成的, 不是故障。
App 更新用的安装包放在同一个临时目录的 app/ 里, 用 research/mitm/app_release.py --dir <那个目录> publish 发布(见 research/_upd/release.py)。

用法(开一个单独的终端, 在项目根目录): python -I research/_fix/test_server.py [--fresh]
  --fresh  先清掉之前的记录文件、令牌文件和测试用的安装包(保留 run.py)。Ctrl+C 停止。
运行用的文件写进系统临时目录的 evcharge_test_service/ 里, 那一份的密钥已经换成测试密钥。
原始文件(research/mitm/_server_token_store.py, 含真实密钥)只在打补丁的那一小会儿以副本的形式出现在那里, 打完立刻删掉。
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # research/_fix -> 项目根目录
MITM = os.path.join(ROOT, 'research', 'mitm')
PORT = 18734
TEST_KEY = 'selftest-key-0123456789'
WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service').replace('\\', '/')


def main():
    os.makedirs(WORK, exist_ok=True)
    if '--fresh' in sys.argv:
        for f in os.listdir(WORK):
            p = os.path.join(WORK, f)
            if f == 'run.py':
                continue
            if os.path.isdir(p):       # 比如 app/(测试用的安装包发布)
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
        print('已清掉之前的记录')
    src = os.path.join(MITM, '_server_token_store.py')
    if not os.path.exists(src):
        print('没有 %s: 它不入库, 只在原作者的电脑上有一份' % src)
        return 2
    work_src = os.path.join(WORK, 'src.py')
    try:
        shutil.copyfile(src, work_src)
        for p in ('patch_token_store.py', 'patch_token_store_gids.py', 'patch_token_store_fixes.py', 'patch_token_store_app.py'):
            r = subprocess.run([sys.executable, '-I', os.path.join(MITM, p), work_src], capture_output=True)
            out = (r.stdout + r.stderr).decode('utf-8', 'replace').strip()
            if r.returncode != 0:
                print('%s 没有成功: %s' % (p, out))
                return 2
        s = open(work_src, encoding='utf-8').read()
    finally:
        # 副本和补丁留下的备份都含真实密钥: 不论成败立刻删掉
        for f in os.listdir(WORK):
            if f.startswith('src.py'):
                os.remove(os.path.join(WORK, f))
    s = re.sub(r'^ACCESS_KEY = .*$', 'ACCESS_KEY = "%s"' % TEST_KEY, s, flags=re.M)
    s = s.replace('PORT = 8734', 'PORT = %d' % PORT)
    for a, b in (('"/opt/mitm/data/devices.json"', '/devices.json'), ('"/opt/evcharge/token.json"', '/state.json'),
                 ('"/opt/evcharge/fixes.json"', '/fixes.json'), ('"/opt/evcharge/fixes.lock"', '/fixes.lock'),
                 ('"/opt/evcharge/app"', '/app')):
        if s.count(a) != 1:
            print('补丁之后的文件里 %s 出现了 %d 次(应当 1 次)' % (a, s.count(a)))
            return 2
        s = s.replace(a, '"' + WORK + b + '"')
    run = os.path.join(WORK, 'run.py')
    open(run, 'w', encoding='utf-8', newline='\n').write(s)
    print('测试用的令牌服务: http://127.0.0.1:%d  (App 里填 http://10.0.2.2:%d/?key=%s)' % (PORT, PORT, TEST_KEY))
    print('文件在 %s 。Ctrl+C 停止' % WORK)
    return subprocess.call([sys.executable, '-I', run])


sys.exit(main())
