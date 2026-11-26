#!/usr/bin/env python3
"""测试用: 把模拟器里 App 的服务器地址改成真实服务器的公网地址(含密钥), 用来做"真实服务器的端到端"测试。
密钥和公网地址从本机不入库的文件里读(research/mitm/_server_token_store.py 的 ACCESS_KEY、research/token_pusher.py 的 SERVER),
这里不显示、不保存。改地址用的是 research/_fix/prefs.py set-relay(它会先强制停止 App)。
用法(在项目根目录): python -I research/_upd/set_real_relay.py
退出码: 0 改好了; 2 读不到密钥或地址
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    store = open(os.path.join(ROOT, 'research', 'mitm', '_server_token_store.py'), encoding='utf-8').read()
    pusher = open(os.path.join(ROOT, 'research', 'token_pusher.py'), encoding='utf-8').read()
    key = re.search(r'^ACCESS_KEY\s*=\s*"([^"]+)"', store, re.M)
    server = re.search(r'^SERVER\s*=\s*"(https?://[^"]+)"', pusher, re.M)
    if not key or not server:
        print('读不到密钥或服务器地址')
        return 2
    url = '%s/?key=%s' % (server.group(1).rstrip('/'), key.group(1))
    r = subprocess.run([sys.executable, '-I', os.path.join(ROOT, 'research', '_fix', 'prefs.py'), 'set-relay', url],
                       capture_output=True)
    out = (r.stdout + r.stderr).decode('utf-8', 'replace')
    # 只打印与地址有关的、已经打过码的那一行(密钥不在输出里)
    for line in out.splitlines():
        if '服务器地址' in line or 'relayUrl' in line:
            print(line.strip())
    print('已指向真实服务器: %s/… (密钥 %d 位, 不显示)' % (server.group(1).rstrip('/'), len(key.group(1))) if key.group(1) not in out
          else '输出里出现了密钥, 不显示')
    return 0


sys.exit(main())
