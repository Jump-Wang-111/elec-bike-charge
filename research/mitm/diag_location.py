#!/usr/bin/env python3
"""用正确的参数格式(经度,纬度) 拉取学校周边 10km 内的全部设备, 核对 App 已添加的桩是否有坐标。
注意: 平台的 latitudeAndLongitude 参数实际是 "经度,纬度"(2026-11-23 对照实验确认), 与参数名相反。
输出不含令牌。"""
import json
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter

sys.path.insert(0, '/opt/mitm')
import platform_addr

d = json.load(open('/opt/mitm/data/last_token.json'))
OID, TOK = d['openId'], d['authorization']
API = platform_addr.api_base()
print(f"token captured {(time.time() * 1000 - d['ts']) / 1000:.0f}s ago")


def call(api, **params):
    body = {'openId': OID, 'operatorId': '100664', 'timestamp': str(int(time.time() * 1000))}
    body.update(params)
    req = urllib.request.Request(API + api, data=urllib.parse.urlencode(body).encode(), headers={
        'authorization': TOK, 'Content-Type': 'application/x-www-form-urlencoded'})
    return json.loads(urllib.request.urlopen(req, timeout=15).read().decode('utf-8', 'replace'))


CENTER = '116.313,39.949'      # 北京理工大学中关村校区 (经度,纬度)
PAGE = 100
devs, off = [], 0
while True:
    r = call('getNearDevice.do', latitudeAndLongitude=CENTER, distance='10000', offSet=str(off), pageSize=str(PAGE))
    if r.get('code') != '00':
        print('offSet=%d -> code=%s msg=%s' % (off, r.get('code'), r.get('msg')))
        break
    batch = (r.get('data') or {}).get('deviceList') or []
    devs += batch
    if len(batch) < PAGE:
        break
    off += PAGE
    if off > 2000:
        break
print(f'共 {len(devs)} 台 (offSet 到 {off})')
if devs:
    print('字段:', sorted(devs[0].keys()))
    print('按运营商:', dict(Counter(str(e.get('operatorId')) for e in devs)))
    print('有坐标(lat 与 lng 都非空)的:', sum(1 for e in devs if e.get('lat') not in (None, '', 0, '0') and e.get('lng') not in (None, '', 0, '0')))

KNOWN = ['FFFF000102108484', 'FFFF000102079310', 'FFFF000102075629', 'FFFF000102078890']
by_gid = {e.get('GID'): e for e in devs}
print('\n=== App 已添加的桩 ===')
for g in KNOWN:
    e = by_gid.get(g)
    if e:
        print('  %s  lat=%s lng=%s  %s\n      %s' % (g, e.get('lat'), e.get('lng'), e.get('deviceName'), e.get('address')))
    else:
        print('  %s  不在 10km 列表里' % g)

print('\n=== 运营商 100664 (本校) 的全部设备 ===')
mine = sorted((e for e in devs if str(e.get('operatorId')) == '100664'), key=lambda e: e.get('distance') or 0)
for e in mine:
    print('  %s  %5sm  lat=%s lng=%s  %s' % (e.get('GID'), e.get('distance'), e.get('lat'), e.get('lng'), e.get('deviceName')))
    print('        %s' % (e.get('address'),))
