"""列出 OpenStreetMap 数据里指定范围内的有名字的地物(WGS-84)。用法: python -I osm_names.py <osm.json> [关键词...]"""
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
kws = sys.argv[2:]
rows = []
for e in d['elements']:
    t = e.get('tags', {})
    name = t.get('name') or t.get('name:zh') or ''
    if not name:
        continue
    if 'center' in e:
        lat, lng = e['center']['lat'], e['center']['lon']
    elif 'lat' in e:
        lat, lng = e['lat'], e['lon']
    else:
        continue
    if kws and not any(k in name for k in kws):
        continue
    rows.append((name, t.get('name:en', ''), e['type'], lat, lng, t.get('amenity') or t.get('building') or t.get('highway') or t.get('leisure') or ''))
print(len(rows))
for r in sorted(rows):
    print('%-34s %-26s %-8s %.6f %.6f %s' % r)
