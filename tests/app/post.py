#!/usr/bin/env python3
"""测试用: 直接往本机的测试服务(test_server.py)传一条现场记录, 不经过 App。用来造出分组、并列、未署名等情况。
用法(在项目根目录): python -I research/_fix/post.py <桩编号> <纬度 GCJ-02> <经度 GCJ-02> <精度米> [名字]
打印服务器分组之后这台桩的结果。名字留空就是未署名。"""
import json
import sys
import urllib.error
import urllib.request

URL = 'http://127.0.0.1:18734/fix?key=selftest-key-0123456789'


def main():
    gid, lat, lng, acc = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
    name = sys.argv[5] if len(sys.argv) > 5 else ''
    body = json.dumps({'gid': gid, 'lat': lat, 'lng': lng, 'acc': acc, 'name': name}, ensure_ascii=False).encode('utf-8')
    try:
        with urllib.request.urlopen(urllib.request.Request(URL, data=body, method='POST'), timeout=5) as r:
            print(json.dumps(json.loads(r.read()), ensure_ascii=False))
    except urllib.error.HTTPError as e:
        print('HTTP %d: %s' % (e.code, e.read().decode('utf-8', 'replace')))
        return 1
    except OSError as e:
        print('连不上本机测试服务: %s (先运行 research/_fix/test_server.py)' % e)
        return 2
    return 0


sys.exit(main())
