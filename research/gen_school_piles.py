"""从平台的"附近设备"查询结果里选出学校的桩, 生成 App 的预置名单
android/app/src/main/assets/school_piles.json。

数据来源: research/mitm/dump_nearby.sh 的输出(在服务器上向平台查学校周边 1.5 公里内的设备):
    python -I research/mitm/vps.py sh research/mitm/dump_nearby.sh > <输出文件>
    python -I research/gen_school_piles.py <输出文件>

选择规则(三条同时满足):
  - 名称含"理工"
  - 坐标在北京理工大学中关村校区范围内(纬度 39.9535~39.9668, 经度 116.3080~116.3240)
  - 运营商 100664(App 注册的运营商; App 用这个账号查状态)
每条输出: gid, name(去掉首尾空格), lat, lng, address。按名称排序。
平台接口不提供设备号, 所以名单里只有 GID; App 有了 GID 和运营商就能查状态、看位置。
名单是静态的: 学校增减桩之后, 重新执行上面两步并更新 APK。
注意(2026-12-02 查明): 平台的"附近设备"查询不返回学校所有的桩——光电院教学楼北侧、第二食堂、教工食堂都不在它的结果里
(契约文档第二十六节)。靠这个脚本生成的名单会漏掉这类桩; 要补进去只能靠扫码得到设备号和 GID, 手工加进名单。
"""
import json
import os
import sys

CENTER_NAME = '北京理工大学中关村校区'
S, N, W, E = 39.9535, 39.9668, 116.3080, 116.3240     # 校园范围的南、北纬度和西、东经度
OPERATOR = '100664'
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..',
                   'android', 'app', 'src', 'main', 'assets', 'school_piles.json')


def in_campus(e):
    return S <= e['lat'] <= N and W <= e['lng'] <= E


def main():
    lines = [l for l in open(sys.argv[1], encoding='utf-8').read().splitlines() if l.startswith('JSON=')]
    if len(lines) != 1:
        print('输入文件里应当恰好有一行以 JSON= 开头'); return 1
    devices = json.loads(lines[0][5:])
    picked, skipped = [], []
    seen = set()
    for e in devices:
        if '理工' not in e.get('deviceName', ''):
            continue                       # 不带"理工"的是周边小区或其他单位的设备
        reason = None
        if not in_campus(e):
            reason = '坐标不在校园范围内'
        elif str(e.get('operatorId')) != OPERATOR:      # 平台返回的 operatorId 是数字, 统一按文本比较
            reason = '运营商不是 ' + OPERATOR
        if reason:
            skipped.append((e, reason)); continue
        gid = e['GID']
        if gid in seen:
            print('GID 重复:', gid); return 1
        seen.add(gid)
        picked.append({'gid': gid, 'name': e['deviceName'].strip(), 'lat': e['lat'], 'lng': e['lng'],
                       'address': (e.get('address') or '').strip()})
    picked.sort(key=lambda p: p['name'])
    if not picked:
        print('一台都没有选出, 不生成文件。请检查查询结果和选择规则'); return 1
    for p in picked:
        if not (p['name'] and p['lat'] and p['lng']):
            print('字段缺失:', p); return 1
    data = json.dumps(picked, ensure_ascii=False, indent=1)
    with open(OUT, 'w', encoding='utf-8', newline='\n') as f:
        f.write(data + '\n')
    print('查询结果共 %d 台; 选出 %s 的桩 %d 台 -> %s (%d 字节)' % (
        len(devices), CENTER_NAME, len(picked), os.path.normpath(OUT), len(data.encode())))
    for e, reason in skipped:
        print('  未选入: %s %s (%.5f,%.5f) —— %s' % (e['GID'], e['deviceName'].strip(), e.get('lat', 0), e.get('lng', 0), reason))
    return 0


sys.exit(main())
