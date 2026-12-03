#!/usr/bin/env python3
"""验证捕获的令牌: 用它实际查询充电桩状态, 并确认 token_store 里就是这一对。输出打码。
平台的接口地址从同目录的 platform.json 读, 密钥从同目录的 secrets.json 读(push_token.KEY), 这个脚本里都不写死。"""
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

if not push_token.KEY:
    print('读不到令牌服务的密钥(同目录的 secrets.json 里没有 token_key, 或者这个文件不在)')
    sys.exit(1)


d = json.load(open(os.path.join(HERE, 'data', 'last_token.json')))
age = (time.time() * 1000 - d['ts']) / 1000
print(f"captured {age:.0f}s ago, openId={d['openId'][:8]}... token len={len(d['authorization'])} mask={d['authorization'][:4]}...{d['authorization'][-4:]}")

body = urllib.parse.urlencode({
    'openId': d['openId'], 'operatorId': '100664',
    'timestamp': str(int(time.time() * 1000)), 'GID': 'FFFF000102078890'}).encode()
req = urllib.request.Request(platform_addr.api_base() + 'chargingBike.do',
                             data=body, headers={'authorization': d['authorization']})
r = json.loads(urllib.request.urlopen(req, timeout=10).read())
data = r.get('data') or {}
cm = data.get('channelMap') or {}
print(f"chargingBike.do -> code={r.get('code')} msg={r.get('msg')} device={data.get('deviceName')!r} "
      f"channels={len(cm)} status={dict(Counter(c.get('channelStatus') for c in cm.values()))}")

s = json.loads(urllib.request.urlopen(
    'http://127.0.0.1:8734/token?key=' + urllib.parse.quote(push_token.KEY), timeout=5).read())
same = s.get('openId') == d['openId'] and s.get('authorization') == d['authorization']
print(f"token_store holds captured pair: {same} (store openId={str(s.get('openId'))[:8]}...)")
