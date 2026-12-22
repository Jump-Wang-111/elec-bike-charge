#!/usr/bin/env python3
"""验证捕获的令牌: 按代理程序(capture.py)用的同一条规则给出结论(token_probe.probe), 再显示第一台桩的原始回答,
并确认令牌服务里就是这一对。输出里不带帐号和令牌本身: 只写它们的长度。
平台的接口地址从同目录的 platform.json 读, 密钥从同目录的 secrets.json 读(push_token.KEY), 这个脚本里都不写死。
用法: python3 /opt/evcharge/verify_capture.py      退出码: 0 令牌可用, 并且令牌服务里就是这一对; 1 不是, 或者读不到东西"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import platform_addr   # noqa: E402
import push_token   # noqa: E402
from token_probe import GIDS, probe   # noqa: E402

if not push_token.KEY:
    print('读不到令牌服务的密钥(同目录的 secrets.json 里没有 token_key, 或者这个文件不在)')
    sys.exit(1)

with open(os.path.join(HERE, 'data', 'last_token.json'), encoding='utf-8') as f:
    d = json.load(f)
age = (time.time() * 1000 - d['ts']) / 1000
print(f"captured {age:.0f}s ago, openId len={len(d['openId'])}, token len={len(d['authorization'])}; "
      f"截获时的验证结果: code={d.get('probe_code')} {d.get('probe_msg')}")

code, msg = probe(d['openId'], d['authorization'])
print(f"现在按代理程序的规则验证: code={code} {msg}")

body = urllib.parse.urlencode({
    'openId': d['openId'], 'operatorId': '100664',
    'timestamp': str(int(time.time() * 1000)), 'GID': GIDS[0]}).encode()
req = urllib.request.Request(platform_addr.api_base() + 'chargingBike.do',
                             data=body, headers={'authorization': d['authorization']})
try:
    r = json.loads(urllib.request.urlopen(req, timeout=10).read())
except Exception as e:
    print(f"第一台桩({GIDS[0]})没有问成: {type(e).__name__}")
else:
    data = r.get('data') or {}
    cm = data.get('channelMap') or {}
    print(f"第一台桩({GIDS[0]})的原始回答: code={r.get('code')} msg={r.get('msg')} device={data.get('deviceName')!r} "
          f"channels={len(cm)} status={dict(Counter(c.get('channelStatus') for c in cm.values()))}")

s = json.loads(urllib.request.urlopen(
    'http://127.0.0.1:8734/token?key=' + urllib.parse.quote(push_token.KEY), timeout=5).read())
same = s.get('openId') == d['openId'] and s.get('authorization') == d['authorization']
print(f"令牌服务里是这一对: {same}")
sys.exit(0 if code == '00' and same else 1)
