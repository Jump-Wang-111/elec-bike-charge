"""每台桩(平台坐标, GCJ-02)到 OpenStreetMap 上有名字的建筑轮廓(换算成 GCJ-02)的最近距离, 列出最近的几栋。
用法: python -I osm_piles.py <osm.json> <school_piles.json>"""
import json, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from osm_campus import wgs2gcj, rings, inside

K = 111320.0


def dist(a, b):
    """两点 (纬度, 经度) 间的米数"""
    return math.hypot((a[1]-b[1])*K*math.cos(math.radians(a[0])), (a[0]-b[0])*K)


def seg_d(p, a, b):
    ax, ay = (a[1]-p[1])*K*math.cos(math.radians(p[1])), (a[0]-p[0])*K
    bx, by = (b[1]-p[1])*K*math.cos(math.radians(p[1])), (b[0]-p[0])*K
    dx, dy = bx-ax, by-ay
    L = dx*dx+dy*dy
    s = 0.0 if L == 0 else max(0.0, min(1.0, -(ax*dx+ay*dy)/L))
    return math.hypot(ax+s*dx, ay+s*dy)


def poly_d(p, rs):
    if any(inside(p[0], p[1], r) for r in rs):
        return 0.0
    return min(seg_d(p, r[i], r[(i+1) % len(r)]) for r in rs for i in range(len(r)-1))


def area_m2(rs):
    s = 0.0
    for r in rs:
        for a, b in zip(r, r[1:]):
            s += (a[1]-r[0][1])*K*math.cos(math.radians(a[0]))*(b[0]-r[0][0])*K - (b[1]-r[0][1])*K*math.cos(math.radians(a[0]))*(a[0]-r[0][0])*K
    return abs(s)/2


def main():
    d = json.load(open(sys.argv[1], encoding='utf-8'))
    piles = json.load(open(sys.argv[2], encoding='utf-8'))
    feats = []
    for e in d['elements']:
        t = e.get('tags', {})
        rs = rings(e)
        if not rs or not t.get('name') or t.get('highway'):
            continue
        rs = [[wgs2gcj(p[0], p[1]) for p in r] for r in rs]
        pts = [p for r in rs for p in r]
        c = (sum(p[0] for p in pts)/len(pts), sum(p[1] for p in pts)/len(pts))
        feats.append({'name': t['name'], 'id': '%s %s' % (e['type'], e['id']), 'kind': t.get('building') or t.get('amenity') or t.get('leisure') or t.get('landuse') or '',
                      'rings': rs, 'center': c, 'area': area_m2(rs)})
    for p in sorted(piles, key=lambda p: (p['lat'], p['lng'])):
        here = (p['lat'], p['lng'])
        near = sorted(((poly_d(here, f['rings']), f) for f in feats), key=lambda x: x[0])[:4]
        print('%-32s %.6f %.6f' % (p['name'], p['lat'], p['lng']))
        for dd, f in near:
            print('      %5.0f 米  %-26s %s (%s, 约 %.0f 平方米)' % (dd, f['name'], f['id'], f['kind'] or '无类型', f['area']))


if __name__ == '__main__':
    main()
