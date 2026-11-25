#!/usr/bin/env python3
"""测试用: 独立计算"全校页按距离排序"应有的结果——每台桩到某个位置的距离。
有现场记录的桩用本机测试服务(test_server.py)给的记录位置, 其余用平台登记的位置; 输入的位置是 WGS-84(模拟定位推的)。
换算和距离公式照 App 里的(Geo.kt)另写一遍(Python 版); 之前与两个第三方实现逐点比对过(见 _sort/check_gcj.py)。
用法(在项目根目录): python -I research/_fix/expect_fix.py <纬度 WGS-84> <经度 WGS-84> > <输出文件>
输出每行: 名次、距离、名称、来源(记录/平台)、用的坐标, 用制表符分开。再交给 cmp_sort.py 与 App 里读到的比对。"""
import json
import math
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # research/_fix -> 项目根目录
SERVICE = 'http://127.0.0.1:18734/fixes?key=selftest-key-0123456789'                     # 本机的测试服务
A, EE = 6378245.0, 0.00669342162296594323


def tl(x, y):
    r = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    r += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return r


def tn(x, y):
    r = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    r += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return r


def gcj(lat, lng):
    """WGS-84 -> GCJ-02(与 App 的 Geo.wgs84ToGcj02 同一组公式)"""
    dlat, dlng = tl(lng - 105.0, lat - 35.0), tn(lng - 105.0, lat - 35.0)
    rad = lat / 180.0 * math.pi
    magic = 1 - EE * math.sin(rad) ** 2
    sq = math.sqrt(magic)
    return lat + dlat * 180.0 / ((A * (1 - EE)) / (magic * sq) * math.pi), lng + dlng * 180.0 / (A / sq * math.cos(rad) * math.pi)


def dist(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def main():
    me = gcj(float(sys.argv[1]), float(sys.argv[2]))
    piles = json.load(open(os.path.join(ROOT, 'android', 'app', 'src', 'main', 'assets', 'school_piles.json'), encoding='utf-8'))
    try:
        fixes = json.loads(urllib.request.urlopen(SERVICE, timeout=5).read())['fixes']
    except OSError as e:
        print('读不到本机测试服务的记录(%s): 先运行 research/_fix/test_server.py' % e)
        return 2
    rows = []
    for p in piles:
        f = fixes.get(p['gid'])
        pos = (f['lat'], f['lng']) if f else (p['lat'], p['lng'])
        rows.append((dist(me, pos), p['name'], '记录' if f else '平台', pos))
    rows.sort(key=lambda r: (r[0], r[1]))            # 与 App 相同: 距离相同的按名称
    for i, (d, name, src, pos) in enumerate(rows, 1):
        text = ('%d 米' % round(d)) if d < 1000 else ('%.1f 公里' % (d / 1000))
        print('\t'.join((str(i), text, name, src, '%.6f,%.6f' % pos)))
    return 0


sys.exit(main())
