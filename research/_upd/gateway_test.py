#!/usr/bin/env python3
"""测试用: 经公网入口下载服务器上的安装包, 量它稳不稳、快不快。
  1. 整包下载 N 次(默认 5 次), 每次是一次连接、不重试: 记录状态码、用时、字节数、SHA-256 是否与服务器发布的一致
  2. 小段续传: Range: bytes=0-999, 应当 206
  3. 下到一半断开, 再从断点续传: 拼起来应当与发布的文件一致
密钥和公网地址从本机不入库的文件里读(research/mitm/_server_token_store.py、research/token_pusher.py), 不显示。
用法(在项目根目录): python -I research/_upd/gateway_test.py [次数]
退出码: 0 全部通过; 1 有没通过的
"""
import hashlib
import http.client
import json
import os
import re
import sys
import time
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CUT = 5_000_000            # 第 3 项: 先下这么多字节再断开


def server():
    store = open(os.path.join(ROOT, 'research', 'mitm', '_server_token_store.py'), encoding='utf-8').read()
    pusher = open(os.path.join(ROOT, 'research', 'token_pusher.py'), encoding='utf-8').read()
    key = re.search(r'^ACCESS_KEY\s*=\s*"([^"]+)"', store, re.M)
    server_ = re.search(r'^SERVER\s*=\s*"(https?://[^"]+)"', pusher, re.M)
    if not key or not server_:
        print('读不到密钥或服务器地址')
        sys.exit(2)
    u = urlparse(server_.group(1))
    return u.hostname, u.port or 80, key.group(1)


def fetch(host, port, path, headers=None, stop_after=None, timeout=60):
    """一次请求。stop_after: 收到这么多字节后主动断开。返回 (状态码, 响应头(小写), 正文, 用时秒, 错误)"""
    t0 = time.time()
    c = http.client.HTTPConnection(host, port, timeout=timeout)
    h, chunks = {}, []
    try:
        c.request('GET', path, headers=headers or {})
        r = c.getresponse()
        h = {x.lower(): v for x, v in r.getheaders()}
        got, err = 0, ''
        try:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                got += len(chunk)
                if stop_after is not None and got >= stop_after:
                    err = '按计划在 %d 字节处断开' % got
                    break
        except OSError as e:
            err = '读到 %d 字节时连接出错: %s: %s' % (got, type(e).__name__, e)
        return r.status, h, b''.join(chunks), time.time() - t0, err
    except OSError as e:
        return 0, h, b'', time.time() - t0, '%s: %s' % (type(e).__name__, e)
    finally:
        c.close()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    host, port, key = server()
    path = '/app/apk?key=' + key
    bad = 0

    def line(ok, name, detail=''):
        nonlocal bad
        bad += (not ok)
        print(('  ok  ' if ok else '  失败 ') + name, detail)

    print('服务器: %s:%d (经公网入口)' % (host, port))
    c, h, b, dt, err = fetch(host, port, '/app/latest?key=' + key)
    rel = json.loads(b).get('release') if c == 200 else None
    print('最新版本: %s' % ('读不到(%s %s)' % (c, err) if not rel else '%s (版本号 %s), %d 字节, SHA-256 %s…' % (
        rel['versionName'], rel['versionCode'], rel['size'], rel['sha256'][:16])))
    if not rel:
        return 1
    size, sha = rel['size'], rel['sha256']

    print('\n1. 整包下载 %d 次(每次一个连接, 不重试):' % n)
    done = 0
    for i in range(1, n + 1):
        c, h, b, dt, err = fetch(host, port, path)
        got_sha = hashlib.sha256(b).hexdigest()
        ok = c == 200 and got_sha == sha and not err
        done += ok
        line(ok, '第 %d 次' % i, 'HTTP %s, %d 字节, %.1f 秒, %.2f MB/秒, 校验%s%s%s' % (
            c, len(b), dt, len(b) / 1e6 / dt if dt else 0, '一致' if got_sha == sha else '不一致',
            '; ' + err if err else '', '; Content-Length=' + h['content-length'] if 'content-length' in h else ''))
    print('   %d 次里 %d 次完整下完且校验一致' % (n, done))

    print('\n2. 小段续传 Range: bytes=0-999:')
    c, h, b, dt, err = fetch(host, port, path, {'Range': 'bytes=0-999'})
    line(c == 206 and len(b) == 1000 and h.get('content-range') == 'bytes 0-999/%d' % size, '前 1000 个字节',
         'HTTP %s, %d 字节, Content-Range=%s' % (c, len(b), h.get('content-range')))

    print('\n3. 下到 %d 字节处断开, 再续传:' % CUT)
    c, h, b1, dt, err = fetch(host, port, path, stop_after=CUT)
    line(c == 200 and len(b1) >= CUT, '前半段', 'HTTP %s, %d 字节, %.1f 秒, %s' % (c, len(b1), dt, err))
    c, h, b2, dt, err = fetch(host, port, path, {'Range': 'bytes=%d-' % len(b1)})
    got_sha = hashlib.sha256(b1 + b2).hexdigest()
    line(c == 206 and h.get('content-range', '').startswith('bytes %d-' % len(b1)), '续传的后半段',
         'HTTP %s, %d 字节, %.1f 秒, Content-Range=%s%s' % (c, len(b2), dt, h.get('content-range'), '; ' + err if err else ''))
    line(got_sha == sha and len(b1) + len(b2) == size, '拼起来与发布的文件一致',
         '%d 字节, 校验%s' % (len(b1) + len(b2), '一致' if got_sha == sha else '不一致'))
    print('\n结果: %s' % ('全部通过' if not bad else '有 %d 项没通过' % bad))
    return 1 if bad else 0


sys.exit(main())
