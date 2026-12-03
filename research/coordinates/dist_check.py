"""App 准备用的球面距离公式(haversine, 平均半径 6371008.8 米)与精确的椭球面大地线距离(GeographicLib)比较。
范围取校园内外约 2 公里。用法: python -I dist_check.py <school_piles.json> <lib目录>"""
# 注意: 第三个参数是 pylib 目录: 里面解压了 geographiclib(下载方法见 expect.py)
import json, math, random, sys
sys.path.insert(0, sys.argv[2] + '/geo')
from geographiclib.geodesic import Geodesic
G = Geodesic.WGS84
R = 6371008.8
def hav(lat1, lng1, lat2, lng2, r=R):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2-p1)/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(math.radians(lng2-lng1)/2)**2
    return 2*r*math.asin(math.sqrt(a))
piles = json.load(open(sys.argv[1], encoding='utf-8'))
pts = sorted({(e['lat'], e['lng']) for e in piles})
random.seed(7)
pts += [(39.960 + random.uniform(-0.012, 0.012), 116.316 + random.uniform(-0.015, 0.015)) for _ in range(40)]
worst = (0, None); rel = 0.0; maxd = 0
north = []; east = []
for a in pts:
    for b in pts:
        if a == b:
            continue
        h = hav(*a, *b)
        g = G.Inverse(*a, *b)['s12']
        e = h - g
        if abs(e) > worst[0]:
            worst = (abs(e), (a, b, h, g))
        rel = max(rel, abs(e)/g)
        maxd = max(maxd, g)
        dlat = b[0]-a[0]; dlng = b[1]-a[1]
        if abs(dlng) < 1e-7:
            north.append((g, e))
        if abs(dlat) < 1e-7:
            east.append((g, e))
print('点数 %d, 最远一对 %.0f 米' % (len(pts), maxd))
print('haversine 与精确值相差最大 %.2f 米(球面 %.3f 米, 精确 %.3f 米), 最大相对误差 %.3f%%' % (worst[0], worst[1][2], worst[1][3], rel*100))
for name, L in (('正南正北', north), ('正东正西', east)):
    if L:
        g, e = max(L, key=lambda t: t[0])
        print('  %s方向最远一对 %.0f 米: 相差 %+.2f 米 (%+.3f%%)' % (name, g, e, e/g*100))
# 同一条经线上取两点, 用两种半径各算一次
print('参考: 1 度纬度的椭球面距离 %.2f 米; 在北纬 40 度 1 度经度 %.2f 米' % (G.Inverse(39.9, 116.3, 40.9, 116.3)['s12'], G.Inverse(40.0, 116.0, 40.0, 117.0)['s12']))
