"""把平台的"附近设备"查询结果和仓库里的全校名单(server/school_piles.json)比较, 报告差别。2026-12-02 起不再直接生成名单:
名单在服务器上维护(契约文档第四章"名单在服务器上维护"), 改名单是手工改这个文件, 再用 tools/publish_piles.py 发布。
这个脚本用来回答"平台上有没有名单里还没有的桩": 它给出候选, 加不加由人决定。

数据来源: tools/dump_nearby.sh 的输出(在服务器上向平台查学校周边的设备):
    python -I tools/vps.py sh tools/dump_nearby.sh > <输出文件>
    python -I tools/gen_school_piles.py <输出文件>

候选规则(三条同时满足): 名称含"理工"; 坐标在校园范围内(纬度 39.9535~39.9668, 经度 116.3080~116.3240); 运营商 100664。
报告三类:
  1. 候选里不在名单里的: 平台这次返回了、坐标也在校园里, 名单里却没有的桩(可以加进名单, 用平台给的坐标)
  2. 名单里不在候选里的: 可能拆了, 也可能平台的坐标登记错了(平台这次返回了它、名称也像学校的, 只是坐标出界——单独列出来,
     加进名单时坐标先用默认位置, 规则见 server/piles_rules.py), 也可能是平台根本不返回它(没有登记坐标的桩查不到)
  3. 两边都有、名称变了的
注意: 平台的这个查询不返回学校所有的桩(没有登记坐标的桩查不到), 所以第 2 类里"平台没有返回"不等于"不存在"。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # tools/ -> 项目根目录
sys.path.insert(0, os.path.join(ROOT, 'server'))
import piles_rules  # noqa: E402

CENTER_NAME = '北京理工大学中关村校区'
S, N, W, E = piles_rules.AREA[0], piles_rules.AREA[1], piles_rules.AREA[2], piles_rules.AREA[3]   # 校园范围的南、北纬度和西、东经度
OPERATOR = '100664'
LIST = os.path.join(ROOT, 'server', 'school_piles.json')


def in_campus(e):
    return S <= e['lat'] <= N and W <= e['lng'] <= E


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    lines = [l for l in open(sys.argv[1], encoding='utf-8').read().splitlines() if l.startswith('JSON=')]
    if len(lines) != 1:
        print('输入文件里应当恰好有一行以 JSON= 开头'); return 1
    devices = json.loads(lines[0][5:])
    try:
        version, listed = piles_rules.check(open(LIST, 'rb').read())
    except piles_rules.PilesError as e:
        print('仓库里的名单不合格, 先修好它再比较: %s' % e); return 1
    by_gid = {p['gid']: p for p in listed}
    candidates, off_campus = {}, []
    for e in devices:
        name = (e.get('deviceName') or '').strip()
        if '理工' not in name:
            continue                       # 不带"理工"的是周边小区或其他单位的设备
        gid = e['GID']
        if gid in candidates:
            print('GID 重复:', gid); return 1
        if not in_campus(e):
            off_campus.append(e)
        elif str(e.get('operatorId')) == OPERATOR:      # 平台返回的 operatorId 是数字, 统一按文本比较
            candidates[gid] = {'gid': gid, 'name': name, 'lat': e['lat'], 'lng': e['lng'],
                               'address': (e.get('address') or '').strip()}
    print('平台这次返回 %d 台; 名称含"理工"、坐标在校园范围内、运营商 %s 的候选 %d 台; 名单 %s 里 %d 台' % (
        len(devices), OPERATOR, len(candidates), version[:16], len(listed)))
    new = sorted(candidates.keys() - by_gid.keys(), key=lambda g: candidates[g]['name'])
    print('1. 候选里不在名单里的: %d 台%s' % (len(new), '  (可以加进名单, 用平台给的坐标)' if new else ''))
    for g in new:
        c = candidates[g]
        print('   %s  %s  (%.6f,%.6f)' % (g, c['name'], c['lat'], c['lng']))
    missing = sorted(by_gid.keys() - candidates.keys(), key=lambda g: by_gid[g]['name'])
    returned = {e['GID']: e for e in off_campus}
    print('2. 名单里不在候选里的: %d 台' % len(missing))
    for g in missing:
        p = by_gid[g]
        if g in returned:
            e = returned[g]
            print('   %s  %s  平台这次返回了它, 但坐标登记在校园范围外 (%.6f,%.6f)' % (g, p['name'], e['lat'], e['lng']))
        else:
            print('   %s  %s  平台这次没有返回它(没有登记坐标, 或者不在查询范围里)' % (g, p['name']))
    renamed = [g for g in sorted(candidates.keys() & by_gid.keys(), key=lambda g: by_gid[g]['name']) if candidates[g]['name'] != by_gid[g]['name']]
    print('3. 名称变了的: %d 台' % len(renamed))
    for g in renamed:
        print('   %s  名单里 %r, 平台现在叫 %r' % (g, by_gid[g]['name'], candidates[g]['name']))
    return 0


sys.exit(main())
