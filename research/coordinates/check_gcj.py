"""1) 我准备写进 App 的换算(Python 版) 与两个独立实现逐点比对; 2) 桩坐标按 GCJ-02 / 按 WGS-84 两种解释, 分别看落在校园里的台数
   和离名称对应建筑的距离。用法: python -I check_gcj.py <osm_geometry.json> <school_piles.json> <lib目录>"""
# 注意: osm 目录里的 bit_geom.osm.json 是学校周边的 OpenStreetMap 地物, 没有保留, 需要时重新下载
import json, math, random, sys
lib = sys.argv[3]
sys.path.insert(0, lib + '/et/eviltransform-0.1.1')
sys.path.insert(0, lib + '/cc')
import eviltransform as ET
import coord_convert.transform as CC

# ---- 我准备写进 App 的换算(App 里用 Kotlin 写同一组公式) ----
A, EE = 6378245.0, 0.00669342162296594323
def tlat(x, y):
    r = -100.0 + 2.0*x + 3.0*y + 0.2*y*y + 0.1*x*y + 0.2*math.sqrt(abs(x))
    r += (20.0*math.sin(6.0*x*math.pi) + 20.0*math.sin(2.0*x*math.pi)) * 2.0/3.0
    r += (20.0*math.sin(y*math.pi) + 40.0*math.sin(y/3.0*math.pi)) * 2.0/3.0
    r += (160.0*math.sin(y/12.0*math.pi) + 320.0*math.sin(y*math.pi/30.0)) * 2.0/3.0
    return r
def tlng(x, y):
    r = 300.0 + x + 2.0*y + 0.1*x*x + 0.1*x*y + 0.1*math.sqrt(abs(x))
    r += (20.0*math.sin(6.0*x*math.pi) + 20.0*math.sin(2.0*x*math.pi)) * 2.0/3.0
    r += (20.0*math.sin(x*math.pi) + 40.0*math.sin(x/3.0*math.pi)) * 2.0/3.0
    r += (150.0*math.sin(x/12.0*math.pi) + 300.0*math.sin(x/30.0*math.pi)) * 2.0/3.0
    return r
def mine(lat, lng):
    if lng < 72.004 or lng > 137.8347 or lat < 0.8293 or lat > 55.8271:
        return lat, lng
    dlat, dlng = tlat(lng-105.0, lat-35.0), tlng(lng-105.0, lat-35.0)
    rad = lat/180.0*math.pi
    magic = 1 - EE*math.sin(rad)**2
    sq = math.sqrt(magic)
    dlat = dlat*180.0/((A*(1-EE))/(magic*sq)*math.pi)
    dlng = dlng*180.0/(A/sq*math.cos(rad)*math.pi)
    return lat+dlat, lng+dlng

random.seed(20261124)
pts = [(random.uniform(18.0, 53.5), random.uniform(73.5, 134.5)) for _ in range(200000)]
pts += [(39.95 + random.uniform(-0.02, 0.02), 116.31 + random.uniform(-0.02, 0.02)) for _ in range(200000)]
de = dc = 0.0
for lat, lng in pts:
    m = mine(lat, lng)
    de = max(de, max(abs(m[0]-ET.wgs2gcj(lat, lng)[0]), abs(m[1]-ET.wgs2gcj(lat, lng)[1])))
    c = CC.wgs2gcj(lng, lat)
    dc = max(dc, max(abs(m[0]-c[1]), abs(m[1]-c[0])))
print('比对点数 %d: 与 eviltransform 最大差 %.3e 度, 与 coord_convert 最大差 %.3e 度 (1e-7 度约 1 厘米)' % (len(pts), de, dc))

# ---- OSM 几何 ----
geo = json.load(open(sys.argv[1], encoding='utf-8'))
def rings(e):
    if e['type'] == 'way':
        return [[(p['lat'], p['lon']) for p in e['geometry']]]
    if e['type'] == 'relation':
        out = []
        for m in e.get('members', []):
            if m.get('type') == 'way' and 'geometry' in m:
                out.append([(p['lat'], p['lon']) for p in m['geometry']])
        return out
    return []
feats = []
for e in geo['elements']:
    t = e.get('tags', {})
    rs = rings(e)
    if rs and t.get('name'):
        feats.append((t['name'], rs))
def inside(lat, lng, ring):
    # 射线法: 点(lat, lng) 向东引一条水平线, 穿过多边形边界的次数是奇数则在内部
    c = False
    for i in range(len(ring)):
        y1, x1 = ring[i]; y2, x2 = ring[(i+1) % len(ring)]
        if (y1 > lat) != (y2 > lat) and lng < (x2-x1)*(lat-y1)/(y2-y1)+x1:
            c = not c
    return c
def seg_d(lat, lng, a, b):
    # 平面近似(范围只有几公里): 把经纬度差换成米
    k = 111320.0
    ax, ay = (a[1]-lng)*k*math.cos(math.radians(lng)), (a[0]-lat)*k
    bx, by = (b[1]-lng)*k*math.cos(math.radians(lng)), (b[0]-lat)*k
    dx, dy = bx-ax, by-ay
    L = dx*dx+dy*dy
    s = 0.0 if L == 0 else max(0.0, min(1.0, -(ax*dx+ay*dy)/L))
    return math.hypot(ax+s*dx, ay+s*dy)
def poly_d(lat, lng, rs):
    if any(inside(lat, lng, r) for r in rs):
        return 0.0
    return min(seg_d(lat, lng, r[i], r[(i+1) % len(r)]) for r in rs for i in range(len(r)-1))
def gcj(rs):
    return [[mine(p[0], p[1]) for p in r] for r in rs]

campus = [(n, rs) for n, rs in feats if n in ('北京理工大学', '北京理工大学中关村校区')]
print('校园多边形:', [(n, len(rs), sum(len(r) for r in rs)) for n, rs in campus])
piles = json.load(open(sys.argv[2], encoding='utf-8'))
for label, conv in (('按 GCJ-02(不换算)', lambda p: (p['lat'], p['lng'])), ('按 WGS-84(换算成 GCJ-02)', lambda p: mine(p['lat'], p['lng']))):
    n_in = 0; out = []
    for p in piles:
        lat, lng = conv(p)
        if any(inside(lat, lng, r) for _, rs in campus for r in gcj(rs)):
            n_in += 1
        else:
            d = min(poly_d(lat, lng, gcj(rs)) for _, rs in campus)
            out.append((round(d), p['name']))
    print('%s: 52 台里落在 OSM 校园多边形内的 %d 台' % (label, n_in))
    for d, n in sorted(out):
        print('    校园外 %4d 米  %s' % (d, n))
print('---- 名称对应建筑(OSM 的 WGS-84 换算成 GCJ-02 后的中心)与桩坐标')
bld = {}
for n, rs in feats:
    pts_ = [p for r in rs for p in r]
    bld[n] = (sum(p[0] for p in pts_)/len(pts_), sum(p[1] for p in pts_)/len(pts_))
def dist(a, b):
    k = 111320.0
    return math.hypot((a[1]-b[1])*k*math.cos(math.radians(a[0])), (a[0]-b[0])*k)
pairs = [('理工大学信息科学实验楼南侧', '信息科技实验楼'), ('北京理工大学5号教学楼1号机', '5#教学楼'),
         ('北京理工大学5号教学楼2号机', '5#教学楼'), ('理工大学主楼尾楼西侧', '主楼'), ('理工大学求是楼南侧', '中心教学楼'),
         ('理工大学求是楼南侧', '图书馆'), ('理工大学研究生1号公寓楼东南侧', '学生公寓1号楼')]
for pn, bn in pairs:
    p = next(x for x in piles if x['name'] == pn)
    same = [mine(*c) for n, c in bld.items() if n == bn]
    g = min(same, key=lambda c: dist((p['lat'], p['lng']), c))
    print('%-30s 桩(%.6f,%.6f)  %s 中心换算后(%.6f,%.6f)  相距 %.0f 米; 若把桩当 WGS-84 换算则相距 %.0f 米' % (
        pn, p['lat'], p['lng'], bn, g[0], g[1], dist((p['lat'], p['lng']), g), dist(mine(p['lat'], p['lng']), g)))
print('北京处的换算量: 纬度 %+.6f 经度 %+.6f' % (mine(39.960, 116.316)[0]-39.960, mine(39.960, 116.316)[1]-116.316))
