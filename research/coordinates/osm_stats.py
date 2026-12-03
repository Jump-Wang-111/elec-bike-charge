"""统计预置名单里 52 台桩的平台坐标(GCJ-02)各落在哪里: 北京理工大学校园多边形内 / 北京外国语大学内 / 其它有名字的区域;
名称能与 OpenStreetMap 建筑对上的, 给出平台坐标到该建筑轮廓的距离。
用法: python -I osm_stats.py <osm.json> <school_piles.json>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from osm_campus import wgs2gcj, rings, inside
from osm_piles import poly_d, dist

AREAS = [  # (OpenStreetMap 里的对象, 显示用的名字)
    (('way', '30748230'), '北京理工大学(校园主体, 魏公村路以北、校园北路以南)'),
    (('relation', '13045609'), '北京外国语大学'),
    (('way', '1039830674'), '三义庙社区东区(北三环西路以北)'),
    (('way', '1039830673'), '三义庙社区西区(北三环西路以北)'),
    (('way', '46031082'), '北京友谊宾馆'),
    (('way', '940385055'), '海淀区西颐小学(北三环西路以北)'),
    (('way', '1567966571'), '魏公·芳华里(魏公村路以南)'),
]
# 名称能与 OpenStreetMap 建筑对上的桩 (桩名, OpenStreetMap 里的名字, 对象类型, 对象编号)
PAIRS = [
    ('北京理工大学5号教学楼1号机', '5#教学楼', 'way', '107039550'),
    ('北京理工大学5号教学楼2号机', '5#教学楼', 'way', '107039550'),
    ('北京理工大学5号教学楼3号机', '5#教学楼', 'way', '107039550'),
    ('北京理工大学5号教学楼4号机', '5#教学楼', 'way', '107039550'),
    ('理工大学信息科学实验楼南侧', '信息科技实验楼', 'way', '229077205'),
    ('海淀区北京理工大学学生公寓11号楼1号机', '11#学生宿舍', 'way', '107087114'),
    ('海淀区北京理工大学学生公寓11号楼2号机', '11#学生宿舍', 'way', '107087114'),
    ('理工大学新1学生公寓', '新一号宿舍', 'way', '107087249'),
    ('理工大学研究生2号公寓楼北侧西部设备二', '2号研究生公寓', 'way', '107087294'),
    ('理工研究生公寓2号楼', '2号研究生公寓', 'way', '107087294'),
    ('理工大学家属区4号教职工公寓北门东侧', '4号教职工公寓', 'way', '107087228'),
    ('理工大学家属区2教工公寓', '2号教职工公寓', 'way', '107087304'),
    ('理工大学主楼尾楼西侧', '主楼', 'way', '107039546'),
    ('理工大学北院6号教学楼东南侧', '六号教学楼', 'way', '631706384'),
    ('北京理工大学7号学生公寓1号机', '七号教学楼', 'way', '107087313'),
]


def main():
    d = json.load(open(sys.argv[1], encoding='utf-8'))
    piles = json.load(open(sys.argv[2], encoding='utf-8'))
    obj = {(e['type'], str(e['id'])): e for e in d['elements']}
    areas = []
    for key, label in AREAS:
        rs = [[wgs2gcj(p[0], p[1]) for p in r] for r in rings(obj[key])]
        areas.append((label, rs))
    count = {}
    print('---- 52 台桩的平台坐标落在哪里')
    for p in sorted(piles, key=lambda p: (p['lat'], p['lng'])):
        hit = [label for label, rs in areas if any(inside(p['lat'], p['lng'], r) for r in rs)]
        label = hit[0] if hit else '其它(不在上面任何区域的多边形里)'
        count.setdefault(label, []).append(p['name'])
    for label, names in sorted(count.items(), key=lambda x: -len(x[1])):
        print('  %2d 台  %s' % (len(names), label))
        for n in names:
            print('          %s' % n)
    print('---- 名称能与 OpenStreetMap 建筑对上的: 平台坐标到该建筑轮廓的距离')
    for pn, bn, typ, id_ in PAIRS:
        p = next(x for x in piles if x['name'] == pn)
        e = obj[(typ, id_)]
        rs = [[wgs2gcj(q[0], q[1]) for q in r] for r in rings(e)]
        print('  %-30s %-14s %4.0f 米' % (pn, bn, poly_d((p['lat'], p['lng']), rs)))


main()
