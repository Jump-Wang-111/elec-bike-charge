"""用高德自己的数据核对平台给的桩坐标(2026-11-26)。
输入(都不入库, 在 research/data/amap/ 里):
  regeo.json    高德对学校 52 台桩的 31 个平台坐标的回答(每个坐标落在哪个地名附近、旁边是哪条路)
  places.jsonl  高德上学校各栋楼的地点页数据(名称、地址、坐标), 在高德网页版的搜索框里输入楼名、点提示进入地点页时记下来的
对每台桩: 平台坐标在高德上落在哪(高德的回答), 离高德上同名的那栋楼有多远、在楼的哪一边, 和桩名里写的方向对不对得上。
用法: python -I amap_piles.py <osm.json> [--map 图片.png]
  osm.json  学校周边的 OpenStreetMap 地物, 用来判断平台坐标在不在校园主体的多边形里(多边形编号见 osm_stats.py),
            并核对高德给的楼坐标(换回 WGS-84 后落在 OpenStreetMap 上哪栋建筑里、或者离哪栋最近)
  --map     用离线瓦片拼一张全校的图: 红点是平台的桩坐标, 蓝星是高德上的楼"""
import json, math, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)        # python -I 不会自动加上脚本所在的目录
ROOT = os.path.dirname(os.path.dirname(HERE))                      # 项目根目录(research/coordinates/ 的上两层)
AMAP = os.path.join(ROOT, 'research', 'data', 'amap')
K = 111320.0
BIT, BFSU = ('way', '30748230'), ('relation', '13045609')     # osm_stats.py 的 AREAS 里的前两个

# 桩名 -> 高德上的地点编号。按顺序匹配桩名, 第一条匹配的规则生效。
# 每条是 (桩名里的文字, 地点编号, 显示用的名字, 桩名和高德上的地点名是不是同一个叫法)
RULES = [
    ('大学生1号公寓', 'B0FFFDHC91', '1号学生公寓', False),
    ('主楼', 'B0FFFE07PA', '主楼', True),
    ('4号教职工公寓', 'B0FFFPCSKG', '4号教工公寓', True),
    ('5号教学楼', 'B000AA0WUL', '5号教学楼', True),
    ('硕博公寓', 'B000A843BO', '硕博公寓', True),
    ('信息科学实验楼', 'B000A87K84', '信息科学实验楼', True),
    ('2教工公寓', 'B0FFFE7XH9', '2号教工公寓', True),
    ('研究生2号公寓楼|研究生公寓2号楼', 'B000A9Q4V7', '研究生公寓2号楼', True),
    ('学生公寓5号楼', 'B000A7Z0DI', '5号学生公寓', True),
    ('研究生1号公寓楼', 'B000AA6SJT', '研究生公寓1号楼', True),
    ('新1学生公寓', 'B0M3SDB8Y4', '新1楼', False),
    ('学生公寓11号楼', 'B000A7TUVG', '11号学生公寓', True),
    ('学生公寓12号楼', 'B0FFFDZZU4', '12号学生公寓', True),
    ('求是楼', 'B0FFF5VQQX', '求是楼', True),
    ('学生公寓13号楼', 'B000A9Q4KS', '13号学生公寓', True),
    ('20号楼', 'B000A9QE5Z', '20号楼', True),
    ('15号公寓楼', 'B0FFFDZT3V', '15号学生公寓', False),
    ('27号楼', 'B000A96FKS', '27号楼', True),
    ('22号楼', 'B000A96FJV', '22号楼', True),
    ('物业办公室', 'B0FFI4A53K', '社区-物业管理处', False),
    ('10号楼', 'B0FFF50SYX', '10号楼', True),
    ('24号楼', 'B000A96FKU', '24号楼', True),
    ('宇航楼', 'B0FFFDZZ2G', '宇航楼', True),
    ('6号教学楼', 'B000A96FNA', '北区6号教学楼', True),
]
# 高德上没有对应地点的 6 台: 总配电室南侧; 133单元(两台); 7号学生公寓的 3 台
# ("7号学生公寓2号机(烧了)"、"7号公寓新2号机"是同一台机器的原机和替换机, 加上"7号学生公寓1号机")。
# 高德里只有"中关村校区7号楼"(在家属区那一片的门牌地址)和"7号教学楼", 都不是学生公寓, 没有拿来对照。

NEAR, FAR = 100.0, 250.0     # 离楼 100 米以内算对得上; 100~250 米存疑


def dist(a, b):
    """两点 (纬度, 经度) 间的米数"""
    return math.hypot((a[1]-b[1])*K*math.cos(math.radians(a[0])), (a[0]-b[0])*K)


def offset(b, p):
    """p 相对 b 的位置: (向东多少米, 向北多少米)"""
    return ((p[1]-b[1])*K*math.cos(math.radians(b[0])), (p[0]-b[0])*K)


def side_word(dx, dy):
    """八个方向里最近的一个"""
    d = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    return ('北', '东北', '东', '东南', '南', '西南', '西', '西北')[int((d + 22.5) // 45) % 8]


def side_in_name(name):
    """桩名里写的方向, 例如 '南侧'、'北门东侧'(北门的东侧, 取"北"这个方向)"""
    m = re.search(r'(东北|东南|西北|西南|南|北|东|西)侧|(东北|东南|西北|西南|南|北|东|西)门', name)
    return (m.group(1) or m.group(2)) if m else ''


def side_agrees(word, dx, dy):
    """平台的点相对楼的位移 (dx, dy), 和桩名里写的方向是否大致一致(容差 30 米: 高德给的楼坐标只是楼里的一个点)"""
    T = 30.0
    ok = {'北': dy > -T, '南': dy < T, '东': dx > -T, '西': dx < T}
    if word in ok:
        return ok[word]
    return ok[word[0]] and ok[word[1]]


def load_places():
    d = {}
    with open(os.path.join(AMAP, 'places.jsonl'), encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                r = json.loads(line)
                if r.get('id') and (r.get('geo') or {}).get('longitude'):
                    d[r['id']] = r
    return d


def load_regeo():
    d = {}
    for r in json.load(open(os.path.join(AMAP, 'regeo.json'), encoding='utf-8')):
        data = r.get('data', {}).get('data') if isinstance(r.get('data'), dict) else None
        if data:
            d[(r['lat'], r['lng'])] = data
    return d


def short(name):
    """高德的地点名去掉前缀"""
    for p in ('北京理工大学中关村校区', '北京理工大学'):
        if name.startswith(p):
            return name[len(p):] or '(学校)'
    return name


def gcj2wgs(g):
    """高德坐标(GCJ-02)近似换回 WGS-84"""
    from osm_campus import wgs2gcj
    w = g
    for _ in range(4):
        gg = wgs2gcj(w[0], w[1])
        w = (w[0] - (gg[0] - g[0]), w[1] - (gg[1] - g[1]))
    return w


def osm_check(places, path):
    """高德给的楼坐标换回 WGS-84, 看它落在 OpenStreetMap 上哪栋建筑里、或者离哪栋最近"""
    from osm_campus import rings
    from osm_piles import poly_d
    feats = []
    for e in json.load(open(path, encoding='utf-8'))['elements']:
        t = e.get('tags', {})
        rs = rings(e)
        if rs and t.get('name') and not (t.get('highway') or t.get('railway') or t.get('route')):
            feats.append((t['name'], rs))
    print('\n用 OpenStreetMap 的建筑轮廓核对高德给的楼坐标(换回 WGS-84 之后):')
    n_in = 0
    for pid, r in sorted(places.items(), key=lambda kv: (float(kv[1]['geo']['latitude']), float(kv[1]['geo']['longitude']))):
        g = (float(r['geo']['latitude']), float(r['geo']['longitude']))
        best = sorted((poly_d(gcj2wgs(g), rs), name) for name, rs in feats)[:2]
        n_in += best[0][0] == 0
        print('  %-16s %s; 离它最近的有名字的地物: %s %s' % (
            short(r['name']), '落在 OpenStreetMap 某个地物轮廓里' if best[0][0] == 0 else '不在任何有名字的地物轮廓里',
            best[0][1], '在里面' if best[0][0] == 0 else '%.0f 米' % best[0][0]))
    print('  %d 个地点里, %d 个落在 OpenStreetMap 某个有名字的地物轮廓里面' % (len(places), n_in))


def draw(places, rows, out):
    from PIL import ImageDraw
    from pos_map import page, font
    img, at = page(17, 39.9603, 116.3153, 700)
    d = ImageDraw.Draw(img)
    for r in rows:
        if r.get('b'):
            d.line([at(r['lat'], r['lng']), at(*r['b'])], fill=(120, 120, 120), width=1)
    for pid, r in places.items():
        x, y = at(float(r['geo']['latitude']), float(r['geo']['longitude']))
        d.polygon([(x, y-9), (x+2.6, y-2.8), (x+8.6, y-2.8), (x+3.8, y+1.2), (x+5.9, y+7.3), (x, y+3.5), (x-5.9, y+7.3), (x-3.8, y+1.2), (x-8.6, y-2.8), (x-2.6, y-2.8)], fill=(20, 70, 230), outline=(255, 255, 255))
        d.text((x+10, y), short(r['name']), fill=(0, 40, 170), font=font(14), anchor='lm', stroke_width=2, stroke_fill=(255, 255, 255))
    for r in rows:
        x, y = at(r['lat'], r['lng'])
        d.ellipse([x-5, y-5, x+5, y+5], fill=(230, 40, 40) if r['in_bit'] else (140, 0, 0), outline=(255, 255, 255))
    img.save(out)
    print('\n图: %s %s  红点 = 平台的桩坐标(深红 = 不在校园主体的多边形里), 蓝星 = 高德上的楼, 灰线 = 桩和它名字里那栋楼' % (out, img.size))


def main():
    osm_path = sys.argv[1]
    from osm_campus import wgs2gcj, rings, inside
    piles = json.load(open(os.path.join(ROOT, 'server', 'school_piles.json'), encoding='utf-8'))
    places, regeo = load_places(), load_regeo()
    need = set(pid for _, pid, _, _ in RULES)
    if need - set(places):
        print('places.jsonl 里缺这些地点: %s' % ', '.join(sorted(need - set(places))))
        return 2
    obj = {(e['type'], str(e['id'])): e for e in json.load(open(osm_path, encoding='utf-8'))['elements']}
    areas = [(label, [[wgs2gcj(p[0], p[1]) for p in r] for r in rings(obj[key])])
             for key, label in ((BIT, '校园主体'), (BFSU, '北京外国语大学'))]

    def area_of(pt):
        return [label for label, rs in areas if any(inside(pt[0], pt[1], r) for r in rs)]

    rows, out = [], []
    for p in sorted(piles, key=lambda p: (p['lat'], p['lng'])):
        here = (p['lat'], p['lng'])
        rg = regeo.get(here)
        if not rg:
            print('regeo.json 里没有这个坐标的回答: %s' % (here,))
            return 2
        hit = area_of(here)
        rule = next((r for r in RULES if re.search(r[0], p['name'])), None)
        row = {'name': p['name'], 'gid': p['gid'], 'lat': p['lat'], 'lng': p['lng'], 'pos': rg.get('pos', ''),
               'area': hit[0] if hit else '', 'in_bit': '校园主体' in hit}
        if not rule:
            row['verdict'] = '高德上没有对应的楼'
        else:
            _, pid, label, same = rule
            b = (float(places[pid]['geo']['latitude']), float(places[pid]['geo']['longitude']))
            dx, dy = offset(b, here)
            word = side_in_name(p['name'])
            dd = dist(here, b)
            b_in = '校园主体' in area_of(b)
            row.update(b=b, place=label, same=same, dd=dd, side=side_word(dx, dy), word=word, b_in=b_in,
                       side_ok=(side_agrees(word, dx, dy) if word else None))
            if dd <= NEAR and row['side_ok'] is not False:
                row['verdict'] = '对得上'
            elif '北京外国语大学' in hit or b_in != row['in_bit'] or dd > FAR:
                row['verdict'] = '明显不对'
            else:
                row['verdict'] = '存疑'
        rows.append(row)
        where = row['area'] + ', ' if row['area'] else ''
        out.append('%-32s %.6f %.6f' % (p['name'], p['lat'], p['lng']))
        out.append('    高德说这个坐标: %s%s' % (where, row['pos']))
        if rule:
            extra = '' if row['side_ok'] is None else (', 桩名里的方向对得上' if row['side_ok'] else ', 桩名里的方向对不上')
            if not row['same']:
                extra += ', 两边的叫法不完全相同'
            out.append('    离高德上的%s: %4.0f 米(平台的点在楼的%s边%s)' % (row['place'], row['dd'], row['side'], extra))
        out.append('    -> %s' % row['verdict'])
    print('\n'.join(out))
    print()
    tally = {}
    for r in rows:
        tally[r['verdict']] = tally.get(r['verdict'], 0) + 1
    print('按结论统计(共 %d 台。离楼 %d 米以内算对得上; 下面三种情况算明显不对: 坐标落在北京外国语大学里、'
          '坐标和楼一个在校园主体里一个在外、离楼超过 %d 米; 其余存疑):' % (len(rows), NEAR, FAR))
    for k in ('对得上', '存疑', '明显不对', '高德上没有对应的楼'):
        if k in tally:
            print('  %-12s %d' % (k, tally[k]))
    print('  平台的点落在校园主体多边形里: %d 台; 在北京外国语大学多边形里: %d 台' % (sum(r['in_bit'] for r in rows), sum(r['area'] == '北京外国语大学' for r in rows)))

    # 同一栋楼名下的几台桩, 平台坐标彼此最远差多少(同一个车棚的机器不可能相隔几百米)
    print('\n同一栋楼名下的桩, 平台坐标彼此最远相差:')
    groups = {}
    for r in rows:
        if r.get('place'):
            groups.setdefault(r['place'], []).append(r)
    for place, g in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(g) < 2:
            continue
        pts = sorted(set((r['lat'], r['lng']) for r in g))
        print('  %-14s %2d 台, %d 个不同的坐标, 最远相差 %4.0f 米' % (place, len(g), len(pts), max(dist(a, b) for a in pts for b in pts)))

    with open(os.path.join(AMAP, 'stats.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(out) + '\n\n' + json.dumps(rows, ensure_ascii=False, indent=1) + '\n')
    osm_check(places, osm_path)
    if '--map' in sys.argv:
        draw(places, rows, sys.argv[sys.argv.index('--map') + 1])
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
