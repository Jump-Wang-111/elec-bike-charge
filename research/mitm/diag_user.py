#!/usr/bin/env python3
"""诊断小号在平台的状态: 依次调用登录相关的几个接口, 每步之后查一次充电桩。
令牌取自代理最近一次捕获(/opt/mitm/data/last_token.json)。手机号打码输出。"""
import json
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, '/opt/mitm')
import platform_addr

d = json.load(open('/opt/mitm/data/last_token.json'))
OID, TOK = d['openId'], d['authorization']
API = platform_addr.api_base()
DEV = '0400000000013703'       # App 在用的充电桩(运营商 100664)
GID = 'FFFF000102078890'
OP = '100664'
print(f"token captured {(time.time() * 1000 - d['ts']) / 1000:.0f}s ago, openId={OID[:8]}...")


def call(api, **params):
    body = {'openId': OID, 'timestamp': int(time.time() * 1000)}
    body.update(params)
    data = urllib.parse.urlencode(body).encode()
    req = urllib.request.Request(API + api, data=data, headers={
        'authorization': TOK, 'Content-Type': 'application/x-www-form-urlencoded'})
    try:
        raw = urllib.request.urlopen(req, timeout=10).read().decode('utf-8', 'replace')
        return json.loads(raw)
    except Exception as e:
        return {'EXC': repr(e)[:150]}


def mask(v):
    return {k: (str(x)[:3] + '****' + str(x)[-2:] if 'phone' in k.lower() or 'tel' in k.lower() or 'mobile' in k.lower() else x)
            for k, x in v.items()} if isinstance(v, dict) else v


def show(step, api, r, full=False):
    data = r.get('data')
    if isinstance(data, dict):
        cm = data.get('channelMap')
        brief = {'channelMap': f'{len(cm)} channels'} if cm else mask(data)
    else:
        brief = data
    print(f"[{step}] {api} -> code={r.get('code')!r} msg={r.get('msg')!r} data={json.dumps(brief, ensure_ascii=False)[:300] if full else json.dumps(brief, ensure_ascii=False)[:160]}")


pile = lambda tag: show(tag, 'chargingBike.do', call('chargingBike.do', operatorId=OP, GID=GID))   # noqa: E731

pile('1 基线: 直接查充电桩')
show('2 账户中心"登录"按钮的做法', 'userMainPage.do', call('userMainPage.do'))
show('3 该微信关联的运营商列表', 'getUserOperatorList.do', call('getUserOperatorList.do'), full=True)
show('4 登录, 带运营商不带设备', 'userMainPage.do', call('userMainPage.do', operatorId=OP))
pile('5 之后查充电桩')
show('6 登录, 带运营商和设备编号(扫码路径)', 'userMainPage.do', call('userMainPage.do', operatorId=OP, wechatNo=DEV), full=True)
pile('7 之后查充电桩')
show('8 再查运营商列表', 'getUserOperatorList.do', call('getUserOperatorList.do'), full=True)
show('9 不带运营商登录(账户中心按钮)', 'userMainPage.do', call('userMainPage.do'), full=True)
