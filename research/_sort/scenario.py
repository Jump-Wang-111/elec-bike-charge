"""在全校页上做一次"按距离排序", 按时间表往模拟定位来源里放位置, 并在指定的时刻读屏幕。
用法: python -I scenario.py <位置表> <读屏时刻表>
  位置表:  "1.0:network:39.9567:116.3089:60,3.5:gps:39.9568:116.3090:5[:600]"   秒数:来源:纬度:经度:精度[:距现在多少秒前]
  读屏时刻: "2,6"   在第几秒读一次屏幕(读一次要 1~2 秒): 位置说明行或失败提示, 排序按钮是否还在转圈, 最前几行的名称和距离
每次都先关掉全校页再重新打开(这一页每次打开都从默认顺序开始)。"""
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
import mock
import ui

ADB = mock.ADB


def read(label, n=4):
    nodes = ui.nodes()
    t0 = time.time()
    lines = [t for _, _, t, _ in nodes if re.match(r'按距离排序 · |.*秒内没有取到位置|.*位置服务.*|.*位置权限.*|.*定位时出错.*', t)]
    running = not any(d == '排序' for _, _, _, d in nodes)
    print('[%s] 读取用了 %.1f 秒 | 排序按钮%s | %s' % (label, 0, '在转圈' if running else '空闲', lines[:1] or '没有位置说明行'))
    rows = ui.school_rows(nodes)
    for name, dist in rows[:n]:
        print('      %-9s %s' % (dist or '-', name))


pushes = []
for item in (sys.argv[1].split(',') if sys.argv[1] not in ('', '-') else []):
    p = item.split(':')
    pushes.append((float(p[0]), p[1], p[2], p[3], p[4], p[5] if len(p) > 5 else None))
reads = [float(x) for x in sys.argv[2].split(',')]
if any(d == '关闭' for _, _, _, d in ui.nodes()):
    ui.run('tapdesc', '关闭'); time.sleep(1.2)
print(ui.run('taptext', '全校充电桩')); time.sleep(6)
print(ui.run('tapdesc', '排序')); time.sleep(1.2)
hit = [(x, y) for x, y, t, d in ui.nodes() if t == '按距离排序']
assert len(hit) == 1, hit
t0 = time.time()
subprocess.Popen([ADB, 'shell', 'input', 'tap', str(hit[0][0]), str(hit[0][1])])
# 放位置和读屏按时间先后排在一起执行
events = [(when, 'push', prov, lat, lng, acc, age) for when, prov, lat, lng, acc, age in pushes]
events += [(r, 'read', None, None, None, None, None) for r in reads]
for when, kind, prov, lat, lng, acc, age in sorted(events, key=lambda e: e[0]):
    time.sleep(max(0, t0 + when - time.time()))
    if kind == 'push':
        mock.push(prov, lat, lng, acc, age)
        print('  t=%.1f 秒: 放入 %s 位置' % (time.time() - t0, prov))
    else:
        read('第 %.1f 秒开始读' % (time.time() - t0))
hist = subprocess.run([ADB, 'shell', 'dumpsys location'], capture_output=True, text=True, encoding='utf-8', errors='replace').stdout
print('--- 系统的定位记录(最近的):')
for l in [x for x in hist.splitlines() if re.search(r'(gps|network) provider', x) and 'passive' not in x][-12:]:
    print('   ' + l.strip()[:140])
