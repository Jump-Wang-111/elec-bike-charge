#!/usr/bin/env python3
"""测试用: 把模拟器里 App 的服务器地址改成真实服务器的公网地址(含密钥), 用来做"真实服务器的端到端"测试。
地址和密钥从本机不入库的 config/secrets.json 里读(tools/local_config.py), 这里不显示、不保存。
改地址用的是同目录的 prefs.py set-relay(它会先强制停止 App)。
用法(在项目根目录): python -I tests/app/set_real_relay.py
退出码: 0 改好了; 2 读不到配置
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import local_config                          # noqa: E402


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        cfg = local_config.load()
    except local_config.ConfigError as e:
        print(e)
        return 2
    url = local_config.app_server_url(cfg)
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'prefs.py'), 'set-relay', url], capture_output=True)
    out = (r.stdout + r.stderr).decode('utf-8', 'replace')
    # 只打印与地址有关的、已经打过码的那一行(密钥不在输出里)
    for line in out.splitlines():
        if '服务器地址' in line or 'relayUrl' in line:
            print(line.strip())
    leaked = cfg['token_key'] in out
    print('输出里出现了密钥, 不显示' if leaked else
          '已指向真实服务器: %s/… (密钥 %d 位, 不显示)' % (local_config.relay_base(cfg), len(cfg['token_key'])))
    return 0


if __name__ == '__main__':
    sys.exit(main())
