"""列出 OpenStreetMap 校园多边形里面有名字的地物(换算成 GCJ-02 后的坐标), 以及范围里所有建筑轮廓的数量。
用法: python -I osm_campus.py <osm.json>"""
import json, math, sys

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


def wgs2gcj(lat, lng):
    """与 App 里 Geo.wgs84ToGcj02 相同的公式(之前与两个独立实现逐点比对过)"""
    if lng < 72.004 or lng > 137.8347 or lat < 0.8293 or lat > 55.8271:
        return lat, lng
    dlat, dlng = tlat(lng-105.0, lat-35.0), tlng(lng-105.0, lat-35.0)
    rad = lat/180.0*math.pi
    magic = 1 - EE*math.sin(rad)**2
    sq = math.sqrt(magic)
    dlat = dlat*180.0/((A*(1-EE))/(magic*sq)*math.pi)
    dlng = dlng*180.0/(A/sq*math.cos(rad)*math.pi)
    return lat+dlat, lng+dlng


def rings(e):
    """地物的轮廓, 每个轮廓是 [(纬度, 经度), ...] (WGS-84)"""
    if e['type'] == 'way' and 'geometry' in e:
        return [[(p['lat'], p['lon']) for p in e['geometry']]]
    if e['type'] == 'relation':
        return [[(p['lat'], p['lon']) for p in m['geometry']] for m in e.get('members', []) if m.get('type') == 'way' and 'geometry' in m]
    return []


def inside(lat, lng, ring):
    c = False
    for i in range(len(ring)):
        y1, x1 = ring[i]
        y2, x2 = ring[(i+1) % len(ring)]
        if (y1 > lat) != (y2 > lat) and lng < (x2-x1)*(lat-y1)/(y2-y1)+x1:
            c = not c
    return c


def main():
    d = json.load(open(sys.argv[1], encoding='utf-8'))
    els = d['elements']
    campus = [(e.get('tags', {}).get('name'), r) for e in els for r in rings(e) if e.get('tags', {}).get('name') in ('北京理工大学', '北京理工大学中关村校区')]
    print('校园多边形:', [(n, len(r)) for n, r in campus])
    rows = []
    n_b = 0
    for e in els:
        t = e.get('tags', {})
        rs = rings(e)
        if rs and (t.get('building') or t.get('amenity') in ('parking', 'bicycle_parking', 'shelter')):
            n_b += 1
        name = t.get('name')
        if not name:
            continue
        if rs:
            pts = [p for r in rs for p in r]
            lat, lng = sum(p[0] for p in pts)/len(pts), sum(p[1] for p in pts)/len(pts)
            kind = t.get('building') or t.get('amenity') or t.get('landuse') or t.get('leisure') or ''
            if t.get('highway'):
                continue
        elif 'center' in e:
            lat, lng, kind = e['center']['lat'], e['center']['lon'], 'relation-center'
        elif 'lat' in e:
            lat, lng, kind = e['lat'], e['lon'], t.get('amenity') or t.get('shop') or t.get('office') or t.get('public_transport') or t.get('highway') or 'node'
            if t.get('highway') == 'bus_stop' or t.get('public_transport') in ('stop_position', 'platform'):
                continue
        else:
            continue
        inc = any(inside(lat, lng, r) for _, r in campus)
        g = wgs2gcj(lat, lng)
        rows.append((inc, name, e['type'], str(e['id']), kind, lat, lng, g[0], g[1]))
    print('范围里的建筑轮廓(含有停车棚标签的)共 %d 个; 有名字的地物 %d 个, 其中在校园多边形内 %d 个' % (n_b, len(rows), sum(1 for r in rows if r[0])))
    want_in = len(sys.argv) > 2 and sys.argv[2] == 'in'
    for inc, name, typ, id_, kind, lat, lng, glat, glng in sorted(rows, key=lambda r: (not r[0], -r[5])):
        if want_in and not inc:
            continue
        print('%s %-30s %-8s %-11s %-14s WGS84 %.6f %.6f  GCJ02 %.6f %.6f' % ('校' if inc else '外', name, typ, id_, kind, lat, lng, glat, glng))


if __name__ == '__main__':
    main()
