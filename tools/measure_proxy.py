#!/usr/bin/env python3
"""从本机经公网网关实测令牌服务的代理接口(2026-11-30): App 以后就是这样查询的。只做只读查询(单桩实时状态、全校页概况), 不写任何东西。

每一轮: 问 3 台桩的实时状态, 再问两次全校页概况(第二次多半在服务器 10 秒缓存之内)。
记录每个请求的用时、HTTP 状态码、平台的 code、概况返回了几台。最后核对概况返回的正好是名单(server/school_piles.json)里的全部那些台:
放在默认位置的那几台是服务器按编号补查来的(回答里带 byId=true, 见下面 AT_DEFAULT 的说明), 其余来自平台的"附近设备"查询。
密钥从本机不入库的 config/secrets.json 里读(tools/local_config.py), 不打印、不写进任何输出;
环境变量 EVCHARGE_KEY 指定了密钥时用它(对着本机测试服务测量时, 密钥是测试密钥)。
请求走同一条连接(服务器支持保持连接), 建连接和等应答的超时和 App 一样(5 秒 / 15 秒)。

用法: python -I tools/measure_proxy.py [主机 端口] [轮数=5]      主机和端口不带时用 config 里的公网中转地址
退出码: 0 全部符合预期; 1 有不符合的; 2 读不到配置、密钥或名单
"""
import http.client
import json
import os
import socket
import sys
import time
import urllib.parse
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import local_config                          # noqa: E402

try:
    cfg = local_config.load()
except local_config.ConfigError as e:
    print(e)
    sys.exit(2)
u = urlparse(local_config.relay_base(cfg))
HOST, PORT = u.hostname, u.port or 80
args = sys.argv[1:]
if len(args) > 1:                               # 带了"主机 端口"两个参数时用它们
    HOST, PORT = args[0], int(args[1])
    args = args[2:]
ROUNDS = int(args[0]) if args else 5
K = os.environ.get('EVCHARGE_KEY') or cfg['token_key']
if not K:
    print('读不到密钥: config/secrets.json 的 token_key 是空的')
    sys.exit(2)
PILES = json.load(open(os.path.join(ROOT, 'server', 'school_piles.json'), encoding='utf-8'))
GIDS = [p['gid'] for p in PILES]
assert GIDS and len(set(GIDS)) == len(GIDS), len(GIDS)      # 名单在服务器上维护(1.3.1 起), 台数以 server/school_piles.json 为准
# 服务器取概况用的是平台的"附近设备"查询(校园中心 1.5 公里)。名单里放在默认位置的学校中心的那几台, 平台登记的坐标不在校园里,
# 这个查询不返回它们(2026-12-02 实测: 55 台里缺 3 台, 正是这几台)。2026-12-02 起服务器按编号补查它们(令牌服务里的 _byid_* 函数,
# 回答里带 byId=true), 所以概况应当返回名单上的全部
AT_DEFAULT = [p for p in PILES if (p['lat'], p['lng']) == (39.960, 116.316)]
EXPECT_GIDS = sorted(GIDS)


class Conn:
    """一条保持连接, 断了就重建。建连接最多 5 秒, 等应答最多 15 秒"""

    def __init__(self):
        self.c = None
        self.connects = 0

    def post(self, path, **fields):
        """返回 (用时毫秒, HTTP 状态码, 解析后的 JSON 或 None, 说明)"""
        return self._request('POST', path, urllib.parse.urlencode(fields).encode())

    def get(self, path):
        """同上, 但发 GET(计数接口是 GET)"""
        return self._request('GET', path)

    def _request(self, method, path, body=None):
        t0 = time.perf_counter()
        try:
            if self.c is None:
                self.c = http.client.HTTPConnection(HOST, PORT, timeout=15)
                self.c.connect()
                self.c.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.c.sock.settimeout(15)
                self.connects += 1
            self.c.request(method, path + '?key=' + K, body=body,
                           headers={'Content-Type': 'application/x-www-form-urlencoded'} if body else {})
            r = self.c.getresponse()
            raw = r.read()
            ms = (time.perf_counter() - t0) * 1000
            try:
                return ms, r.status, json.loads(raw), ''
            except ValueError:
                return ms, r.status, None, raw[:60].decode('utf-8', 'replace')
        except (OSError, http.client.HTTPException) as e:
            self.c = None
            return (time.perf_counter() - t0) * 1000, 0, None, '%s: %s' % (type(e).__name__, e)


conn = Conn()
bad = 0
print('服务器 %s:%d  (%s)  轮数 %d' % (HOST, PORT, time.strftime('%Y-%m-%d %H:%M:%S'), ROUNDS))
ms, code, o, note = conn.get("/platform/stats")
start_stats = (o or {}).get('stats', {}) if code == 200 else {}
print('每个请求: 用时(毫秒)  HTTP  平台code  说明')
for rnd in range(1, ROUNDS + 1):
    for gid in GIDS[:3]:
        ms, code, o, note = conn.post('/platform/chargingBike.do', operatorId='100664', GID=gid)
        pc = (o or {}).get('platform', {}).get('code') if o else None
        ok = code == 200 and pc == '00' and bool((o or {}).get('platform', {}).get('data'))
        bad += not ok
        ch = (o or {}).get('platform', {}).get('data', {}).get('channelMap') if o else None
        print('第 %d 轮 单桩状态 %s  %6.0f  %3d  %4s  %s%s' % (
            rnd, gid[-6:], ms, code, pc, '插口 %d 个' % len(ch) if isinstance(ch, dict) else note, '' if ok else '   <- 不符合预期'))
    got = None
    for again in (1, 2):
        ms, code, o, note = conn.post('/platform/getNearDevice.do', gids=','.join(GIDS))
        if o and code == 200:
            rows = o['platform'].get('data', {}).get('deviceList', [])
            got = sorted(e.get('GID') for e in rows)
            pc = o['platform'].get('code')
            lack = [p['name'] for p in PILES if p['gid'] not in got]
            n_byid = sum(1 for e in rows if e.get('byId'))
            desc = '返回 %d 台(其中按编号补查 %d 台)%s%s' % (
                len(got), n_byid, '' if o.get('cached') is None else ', 服务器 %s 秒前取的回答' % o.get('cached'),
                '' if not lack else ', 没返回 %d 台: %s' % (len(lack), '、'.join(lack)))
            ok = pc == '00' and got == EXPECT_GIDS and n_byid == len(AT_DEFAULT)
        else:
            pc, desc, ok = None, note, False
        bad += not ok
        print('第 %d 轮 全校概况%s %6.0f  %3d  %4s  %s%s' % (rnd, '      ' if again == 1 else '(再问)', ms, code, pc, desc, '' if ok else '   <- 不符合预期'))
        if not ok:
            break
        if again == 1:
            time.sleep(0.5)
ms, code, o, note = conn.get("/platform/stats")
end_stats = (o or {}).get('stats', {}) if code == 200 else {}
d = {k: end_stats.get(k, 0) - start_stats.get(k, 0) for k in set(end_stats) | set(start_stats)}
print('服务器的计数(这期间的增加): %s' % d)
expect_calls = ROUNDS * 3 + sum(1 for _ in range(ROUNDS))        # 每轮 3 次单桩 + 至少 1 次概况真的问平台
print('一共用了 %d 条连接' % conn.connects)
sys.exit(1 if bad else 0)
