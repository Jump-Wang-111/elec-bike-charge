"""名称里带建筑的桩, 与 OpenStreetMap 上同名建筑(OSM 是 WGS-84, 先换算成 GCJ-02)的中心比距离。
两种解释各算一次。用法: python -I pairs.py <osm_geometry.json> <school_piles.json>"""
# 注意: osm 目录里的 bit_geom.osm.json 是学校周边的 OpenStreetMap 地物, 没有保留, 需要时重新下载
import json, math, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
# 第三方实现解压在本目录的 pylib 里(下载方法见 expect.py)
sys.path.insert(0, os.path.join(HERE, 'pylib', 'cc'))
import coord_convert.transform as CC
geo = json.load(open(sys.argv[1], encoding='utf-8'))
piles = json.load(open(sys.argv[2], encoding='utf-8'))
cent = {}
for e in geo['elements']:
    n = e.get('tags', {}).get('name')
    if not n or e['type'] != 'way' or 'geometry' not in e:
        continue
    pts = [(p['lat'], p['lon']) for p in e['geometry']]
    if len(pts) < 3:
        continue
    # 任一条边不超过 300 米的才算建筑(OSM 的经纬度是 WGS-84, 这里只用来量大小)
    far = max(math.hypot((b[1]-a[1])*85000, (b[0]-a[0])*111000) for a, b in zip(pts, pts[1:]))
    if far > 300:
        continue
    cent.setdefault(n, []).append((sum(p[0] for p in pts)/len(pts), sum(p[1] for p in pts)/len(pts)))
PAIRS = [
    ('理工大学信息科学实验楼南侧', '信息科技实验楼'),
    ('北京理工大学5号教学楼1号机', '5#教学楼'), ('北京理工大学5号教学楼2号机', '5#教学楼'),
    ('理工大学主楼尾楼西侧', '主楼'), ('理工大学研究生2号公寓楼北侧西部设备二', '2号研究生公寓'),
    ('海淀区北京理工大学学生公寓5号楼1号机', '学生公寓5号楼'),
    ('脱机北京理工大学大学生1号公寓楼西南侧', '学生公寓1号楼'),
    ('理工大学北院6号教学楼东南侧', '六号教学楼'),
]
def d(a, b):
    return math.hypot((a[1]-b[1])*85000, (a[0]-b[0])*111320)
for pn, bn in PAIRS:
    p = next(x for x in piles if x['name'] == pn)
    row = []
    # OSM 是 WGS-84, 建筑一律换算成 GCJ-02; 桩坐标按两种解释各算一次
    bl = [CC.wgs2gcj(c[1], c[0]) for c in cent[bn]]            # (经度, 纬度)
    bl = [(c[1], c[0]) for c in bl]
    a = min(d((p['lat'], p['lng']), b) for b in bl)
    w = CC.wgs2gcj(p['lng'], p['lat'])
    b = min(d((w[1], w[0]), c) for c in bl)
    print('%-26s ↔ %-10s  桩按 GCJ-02: %4.0f 米   桩按 WGS-84: %4.0f 米   (该名称在 OSM 里有 %d 处)' % (
        pn, bn, a, b, len(cent[bn])))
