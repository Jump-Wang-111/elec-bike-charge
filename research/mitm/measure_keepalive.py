#!/usr/bin/env python3
"""从本机经公网网关实测令牌服务的"保持连接"(2026-11-30)。只请求 GET /ping(不需要密钥), 不改服务器上的任何东西。

量三件事:
  1. 一条连接上两次请求之间隔多久, 连接还在不在: 依次隔 2、10、30、60 秒各发一个请求(服务器空闲 65 秒才关连接)
  2. 按 App 的用法连续测一段时间: 每隔 interval 秒发一个请求, 每隔 burst_every 秒连发 burst 个请求(App"全部刷新"一次就是连着发几个);
     记录每个请求的用时、失败(分"建连接 / 发送 / 等应答"三步)、一共用了几条 TCP 连接、中间有没有被对方关掉连接
  3. 应答的 HTTP 版本和 Connection 头(HTTP/1.1 且没有 close 才可能保持连接)
超时和 App 一样: 建连接 8 秒, 等应答 15 秒。失败的请求不自动重试(这里量的是失败率, 不是重试)。

用法: python -I research/mitm/measure_keepalive.py <主机> <端口> --minutes 30 [--interval 5] [--burst-every 300 --burst 6] [--log 文件]
退出码: 0 全部请求成功; 1 有失败的请求(明细见输出); 2 参数或连接信息不对
"""
import argparse
import http.client
import json
import os
import socket
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')
CONNECT_TIMEOUT, READ_TIMEOUT = 8.0, 15.0
ap = argparse.ArgumentParser()
ap.add_argument('host')
ap.add_argument('port', type=int)
ap.add_argument('--minutes', type=float, default=30.0)
ap.add_argument('--interval', type=float, default=5.0)
ap.add_argument('--burst-every', type=float, default=300.0)
ap.add_argument('--burst', type=int, default=6)
ap.add_argument('--gaps', default='2,10,30,60', help='第 1 部分两次请求之间隔的秒数, 用逗号分开')
ap.add_argument('--log', default='')
a = ap.parse_args()
GAPS = [float(x) for x in a.gaps.split(',') if x.strip()]

rows = []            # 每个请求一行: 时刻、哪一步、用时(毫秒)、状态码、HTTP 版本、Connection 头、是不是新建的连接
socks = []           # 用过的套接字对象(数一共用了几条连接)


class Client:
    """一条可以复用的连接。失败后下一次请求重新建连接"""

    def __init__(self):
        self.conn = http.client.HTTPConnection(a.host, a.port, timeout=READ_TIMEOUT)
        self.conn.connect_timeout = CONNECT_TIMEOUT

    def ping(self, tag):
        """发一个 GET /ping。返回一行记录"""
        c = self.conn
        r = {'t': round(time.monotonic(), 3), 'tag': tag, 'stage': '', 'ms': None, 'status': None, 'version': None,
             'connection': None, 'new': False, 'err': ''}
        t0 = time.monotonic()
        try:
            if c.sock is None:
                r['new'] = True
                r['stage'] = '建连接'
                c.sock = socket.create_connection((a.host, a.port), timeout=CONNECT_TIMEOUT)
                c.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                c.sock.settimeout(READ_TIMEOUT)
                socks.append(c.sock)
                r['connect_ms'] = round((time.monotonic() - t0) * 1000)
            r['stage'] = '发送'
            c.request('GET', '/ping')
            r['stage'] = '等应答'
            resp = c.getresponse()
            body = resp.read()
            r.update(status=resp.status, version=resp.version, connection=resp.getheader('Connection'),
                     ms=round((time.monotonic() - t0) * 1000), stage='')
            if resp.status != 200 or not body.endswith(b'}'):
                r.update(stage='应答内容不对', err=repr(body[:60]))
        except (OSError, http.client.HTTPException) as e:
            r.update(ms=round((time.monotonic() - t0) * 1000), err='%s: %r' % (type(e).__name__, e))
            c.close()
        return r


def show(r):
    extra = (' 新建连接 %.0f 毫秒' % r['connect_ms']) if 'connect_ms' in r else ''     # 建连接就失败时没有 connect_ms
    if r['err']:
        return '%6.1f 秒  %-8s 失败于"%s" 用时 %d 毫秒%s: %s' % (r['t'] - T0, r['tag'], r['stage'], r['ms'], extra, r['err'][:150])
    return '%6.1f 秒  %-8s %d  HTTP/%s%s  %d 毫秒%s' % (
        r['t'] - T0, r['tag'], r['status'], '1.%d' % (r['version'] - 10), '' if r['connection'] is None else ' Connection: %s' % r['connection'],
        r['ms'], extra)


T0 = time.monotonic()
print('服务器 %s:%d  (%s)' % (a.host, a.port, time.strftime('%Y-%m-%d %H:%M:%S')))
print('== 1. 同一条连接, 两次请求之间隔一段时间')
cl = Client()
r = cl.ping('第一个'); rows.append(r); print(show(r))
for gap in GAPS:
    time.sleep(gap)
    r = cl.ping('隔 %g 秒' % gap); rows.append(r); print(show(r))
    if not r['err']:
        print('       ' + ('这次新建了连接: 上一个请求之后连接被关掉了' if r['new'] else '还是原来那条连接'))
idle_ok = [x for x in rows if not x['err'] and not x['new']]
print('   第 1 部分: %d 个请求成功, 其中 %d 个是在原来那条连接上发的' % (sum(1 for x in rows if not x['err']), len(idle_ok)))

print('== 2. 连续测 %g 分钟: 每 %g 秒一个请求, 每 %g 秒连发 %d 个' % (a.minutes, a.interval, a.burst_every, a.burst))
cl = Client()
n_before = len(rows)
fail_lines = []
t_end = time.monotonic() + a.minutes * 60
next_burst = time.monotonic() + a.burst_every
last_report = time.monotonic()
i = 0
while time.monotonic() < t_end:
    i += 1
    now = time.monotonic()
    batch = 1
    if now >= next_burst:
        batch = a.burst
        next_burst += a.burst_every
    for b in range(batch):
        r = cl.ping('连发' if batch > 1 else '定时')
        rows.append(r)
        if r['err'] or r['new'] and not r['err'] and len(socks) > 1:
            fail_lines.append(show(r) if r['err'] else show(r) + '   <- 上一个请求之后连接被关掉了')
        if b + 1 < batch:
            time.sleep(0.1)
    if time.monotonic() - last_report >= 60:
        last_report = time.monotonic()
        print('   %5.1f 分钟: 已发 %d 个, 失败 %d 个, 用了 %d 条连接' % (
            (time.monotonic() - T0) / 60, len(rows) - n_before, sum(1 for x in rows[n_before:] if x['err']), len(socks)))
    time.sleep(max(0.0, a.interval - (time.monotonic() - now)))
cl.conn.close()

print('== 结果(第 1、2 两部分的全部请求)')
part = rows
ok = [x for x in part if not x['err']]
bad = [x for x in part if x['err']]
ms = sorted(x['ms'] for x in ok)
q = lambda p: ms[min(len(ms) - 1, int(p * len(ms)))]
print('请求 %d 个: 成功 %d, 失败 %d' % (len(part), len(ok), len(bad)))
if ms:
    print('用时(成功过的请求, 从开始发到读完应答): 中位数 %d 毫秒, 90%% %d 毫秒, 99%% %d 毫秒, 最大 %d 毫秒' % (q(0.5), q(0.9), q(0.99), ms[-1]))
new = [x for x in ok if x['new']]
if new:
    cm = sorted(x['connect_ms'] for x in new)
    print('新建的连接 %d 条, 建连接用时: 中位数 %d 毫秒, 最大 %d 毫秒' % (len(new), cm[len(cm) // 2], cm[-1]))
print('应答的 HTTP 版本: %s; 带 Connection 头的应答 %d 个' % (
    sorted(set('1.%d' % (x['version'] - 10) for x in ok)) or '无', sum(1 for x in ok if x['connection'])))
reused = sum(1 for x in ok if not x['new'])
print('在已有的连接上发出的请求 %d 个(说明连接被保持着), 新建连接后发出的 %d 个' % (reused, len(new)))
if bad:
    from collections import Counter
    print('失败按步骤分:', dict(Counter(x['stage'] for x in bad)))
    for l in fail_lines[:40]:
        print('   ' + l)
else:
    print('没有失败的请求')
if a.log:
    json.dump(rows, open(a.log, 'w', encoding='utf-8'), ensure_ascii=False)
    print('明细已写入', a.log)
sys.exit(1 if bad else 0)
