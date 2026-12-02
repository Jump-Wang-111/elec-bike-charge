#!/usr/bin/env python3
"""本机的测试用令牌服务: 用十个补丁把令牌服务打成一份可运行的版本, 在本机前台运行(端口 18734, 测试密钥),
并在同一个进程里带上一个模拟的充电桩平台(research/_fix/mock_platform.py, 端口 18736)。
模拟器里的 App 把服务器地址设成 http://10.0.2.2:18734/?key=selftest-key-0123456789 之后, 它的查询和上传都落在这个服务上,
不会碰真实服务器, 也不会碰真实的平台: App 的查询经这个服务的代理接口转到模拟的平台。
服务启动后自动放进一个测试用的令牌(openId o-test, authorization a-test), 模拟的平台对任何令牌都放行(除非用控制文件改它)。
App 更新用的安装包放在同一个临时目录的 app/ 里, 用 research/mitm/app_release.py --dir <那个目录> publish 发布(见 research/_upd/release.py)。

用法(开一个单独的终端, 在项目根目录): python -I research/_fix/test_server.py [--fresh]
  --fresh  先清掉之前的记录文件、令牌文件、模拟平台的日志和测试用的安装包(保留 run.py)。Ctrl+C 停止。
运行用的文件写进系统临时目录的 evcharge_test_service/ 里, 那一份的密钥已经换成测试密钥。
原始文件(research/mitm/_server_token_store.py, 含真实密钥)只在打补丁的那一小会儿以副本的形式出现在那里, 打完立刻删掉。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # research/_fix -> 项目根目录
MITM = os.path.join(ROOT, 'research', 'mitm').replace('\\', '/')
PORT = 18734
MOCK_PORT = 18736
TEST_KEY = 'selftest-key-0123456789'
WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service').replace('\\', '/')
PATCHES = ('patch_token_store.py', 'patch_token_store_gids.py', 'patch_token_store_fixes.py', 'patch_token_store_app.py',
           'patch_token_store_keepalive.py', 'patch_token_store_nodelay.py', 'patch_token_store_proxy.py', 'patch_token_store_piles.py',
           'patch_token_store_byid.py', 'patch_token_store_logmask.py')
LIST = os.path.join(ROOT, 'research', 'school_piles.json')        # 全校名单: 仓库里的正本, 启动时抄一份到运行目录
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # 一律直连, 不看代理设置


def post(path, obj):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (PORT, path), data=json.dumps(obj).encode(), method='POST')
    with DIRECT.open(req, timeout=5) as r:
        return r.status, r.read().decode('utf-8', 'replace')


def seed_token():
    """等服务起来, 放进测试用的令牌(代理接口要用)"""
    for _ in range(100):
        try:
            c, b = post('/update?key=' + TEST_KEY, {'openId': 'o-test', 'authorization': 'a-test'})
            print('已放进测试用的令牌: HTTP %d %s' % (c, b[:80]))
            return
        except OSError:
            time.sleep(0.2)
    print('服务 20 秒内没有起来, 没有放进令牌')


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
    # 全校名单接口读的文件: 启动时抄一份仓库里的正本(测试要换名单就改运行目录里这一份)
    shutil.copyfile(LIST, os.path.join(WORK, 'school_piles.json'))
    print('全校名单: %d 台(抄自 %s)' % (len(json.load(open(LIST, encoding='utf-8'))), LIST))
    src = os.path.join(MITM, '_server_token_store.py')
    if not os.path.exists(src):
        print('没有 %s: 它不入库, 只在原作者的电脑上有一份' % src)
        return 2
    work_src = os.path.join(WORK, 'src.py')
    try:
        shutil.copyfile(src, work_src)
        for p in PATCHES:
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
    conf = os.path.join(WORK, 'platform.json')          # 模拟的平台的接口地址: 代理接口每次使用时现读
    open(conf, 'w', encoding='utf-8').write(json.dumps({'api_base': 'http://127.0.0.1:%d/' % MOCK_PORT}))
    for a, b in (('"/opt/mitm/data/devices.json"', WORK + '/devices.json'), ('"/opt/evcharge/token.json"', WORK + '/state.json'),
                 ('"/opt/evcharge/fixes.json"', WORK + '/fixes.json'), ('"/opt/evcharge/fixes.lock"', WORK + '/fixes.lock'),
                 ('"/opt/evcharge/app"', WORK + '/app'), ('"/opt/evcharge/school_piles.json"', WORK + '/school_piles.json'),
                 ('"/opt/mitm"', MITM)):
        if s.count(a) != 1:
            print('补丁之后的文件里 %s 出现了 %d 次(应当 1 次)' % (a, s.count(a)))
            return 2
        s = s.replace(a, '"' + b + '"')
    run = os.path.join(WORK, 'run.py')
    open(run, 'w', encoding='utf-8', newline='\n').write(s)
    os.environ['EV_PLATFORM_CONF'] = conf                # 子进程(服务)继承
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import mock_platform
    threading.Thread(target=mock_platform.main, daemon=True).start()
    threading.Thread(target=seed_token, daemon=True).start()
    print('测试用的令牌服务: http://127.0.0.1:%d  (App 里填 http://10.0.2.2:%d/?key=%s)' % (PORT, PORT, TEST_KEY))
    print('文件在 %s 。Ctrl+C 停止' % WORK)
    return subprocess.call([sys.executable, '-I', run])


sys.exit(main())
