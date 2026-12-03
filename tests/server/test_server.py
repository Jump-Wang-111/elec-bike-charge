#!/usr/bin/env python3
"""本机的测试用令牌服务: 把仓库 server/ 里的令牌服务原样摆进系统临时目录的一个"服务器目录"(结构和服务器的 /opt/evcharge 相同),
换成测试密钥和测试端口(18734), 在本机前台运行; 同一个进程里还带着一个模拟的充电桩平台(同目录的 mock_platform.py, 端口 18736)。
模拟器里的 App 把服务器地址设成 http://10.0.2.2:18734/?key=selftest-key-0123456789 之后, 它的查询和上传都落在这个服务上,
不会碰真实服务器, 也不会碰真实的平台: App 的查询经这个服务的代理接口转到模拟的平台。
服务启动后自动放进一个测试用的令牌(openId o-test, authorization a-test), 模拟的平台对任何令牌都放行(除非用控制文件改它)。
App 更新用的安装包放在同一个服务器目录的 app/ 里, 用 server/app_release.py --dir <那个目录> publish 发布(见 tests/app/release.py)。

运行目录是系统临时目录的 evcharge_test_service/, 其中 server/ 相当于服务器上的 /opt/evcharge:
  token_store.py、access_key.py、piles_rules.py、platform_addr.py   仓库 server/ 里的原样拷贝(只有 token_store.py 的端口换成了 18734)
  secrets.json        测试密钥
  platform.json       指向模拟的平台
  school_piles.json   仓库里名单的拷贝(测试要换名单就改这一份)
  token.json、fixes.json、data/devices.json、app/   运行中产生的数据
这里没有任何真实的密钥: 仓库 server/ 的源码里本来就没有密钥, 真实的密钥在本机不入库的 config/secrets.json 里, 这个服务不读它。

用法(开一个单独的终端, 在项目根目录): python -I tests/server/test_server.py [--fresh]
  --fresh  先清掉运行中产生的数据和模拟平台的日志(令牌、现场记录、位置表、测试用的安装包发布)。Ctrl+C 停止。
退出码: 0 正常停止; 2 摆不好服务器目录
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SERVER = os.path.join(ROOT, 'server')
PORT = 18734
MOCK_PORT = 18736
TEST_KEY = 'selftest-key-0123456789'
WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service').replace('\\', '/')
SDIR = WORK + '/server'                  # 相当于服务器上的 /opt/evcharge
COPIES = ('access_key.py', 'piles_rules.py', 'platform_addr.py')     # 令牌服务运行时要用到的同目录文件
LIST = os.path.join(SERVER, 'school_piles.json')        # 全校名单: 仓库里的正本, 启动时抄一份到运行目录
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


def prepare(fresh):
    """摆好服务器目录。返回 None 表示摆好了, 否则是原因"""
    os.makedirs(SDIR + '/data', exist_ok=True)
    if fresh:
        for rel in ('token.json', 'fixes.json', 'fixes.lock'):
            if os.path.exists(SDIR + '/' + rel):
                os.remove(SDIR + '/' + rel)
        for rel in ('data', 'app'):
            shutil.rmtree(SDIR + '/' + rel, ignore_errors=True)
            os.makedirs(SDIR + '/' + rel, exist_ok=True)
        for n in ('mock_platform.log', 'mock_platform.control'):
            if os.path.exists(WORK + '/' + n):
                os.remove(WORK + '/' + n)
        print('已清掉之前的数据')
    for f in COPIES:
        shutil.copyfile(os.path.join(SERVER, f), SDIR + '/' + f)
    s = open(os.path.join(SERVER, 'token_store.py'), encoding='utf-8').read()
    if s.count('PORT = 8734') != 1:
        return 'server/token_store.py 里 "PORT = 8734" 出现了 %d 次(应当 1 次)' % s.count('PORT = 8734')
    open(SDIR + '/token_store.py', 'w', encoding='utf-8', newline='\n').write(s.replace('PORT = 8734', 'PORT = %d' % PORT))
    open(SDIR + '/secrets.json', 'w', encoding='utf-8').write(json.dumps({'token_key': TEST_KEY}))
    # 模拟的平台的接口地址: 代理接口每次使用时现读
    open(SDIR + '/platform.json', 'w', encoding='utf-8').write(json.dumps({'api_base': 'http://127.0.0.1:%d/' % MOCK_PORT}))
    shutil.copyfile(LIST, SDIR + '/school_piles.json')
    print('全校名单: %d 台(抄自 server/school_piles.json)' % len(json.load(open(LIST, encoding='utf-8'))))
    return None


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    os.makedirs(WORK, exist_ok=True)
    why = prepare('--fresh' in sys.argv)
    if why:
        print('摆不好服务器目录:', why)
        return 2
    sys.path.insert(0, HERE)
    import mock_platform
    threading.Thread(target=mock_platform.main, daemon=True).start()
    threading.Thread(target=seed_token, daemon=True).start()
    print('测试用的令牌服务: http://127.0.0.1:%d  (App 里填 http://10.0.2.2:%d/?key=%s)' % (PORT, PORT, TEST_KEY))
    print('服务器目录在 %s 。Ctrl+C 停止' % SDIR)
    return subprocess.call([sys.executable, '-I', SDIR + '/token_store.py'])


if __name__ == '__main__':
    sys.exit(main())
