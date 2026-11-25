#!/usr/bin/env python3
"""测试用: 把全校页列表里的每一行读出来(名称、距离、有没有"现场记录"标记), 自上而下。从列表顶部开始读, 自动翻到底。
已有的 collect_school.py 按"距离文字在 x 560~760"找距离; 行里多了"现场记录"标记之后距离会往左挪, 所以另写这一个。
用法(在项目根目录): python -I research/_fix/collect_fix.py"""
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # research/_fix -> 项目根目录
EMU = [sys.executable, '-I', os.path.join(ROOT, 'research', '_emu', 'emu.py')]


def run(cmd, *a):
    r = subprocess.run(cmd + list(a), capture_output=True)
    return (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def screen():
    """当前屏幕里看得见的行: [(名称, 距离, 有没有"现场记录")]"""
    ns = []
    for line in run(EMU, 'dump').splitlines():
        m = re.match(r'\(\s*(\d+),\s*(\d+)\)\s+(.*)', line)
        if not m:
            continue
        what = m.group(3).strip()
        t = re.match(r"text='(.*)'$", what)
        d = re.match(r"desc='(.*)'$", what)
        ns.append((int(m.group(1)), int(m.group(2)), t.group(1) if t else '', d.group(1) if d else ''))
    rows = []
    for x, y, t, d in ns:
        if d not in ('展开', '收起'):
            continue
        line = [(xx, tt) for xx, yy, tt, _ in ns if abs(yy - y) < 14 and tt]
        names = [tt for xx, tt in line if xx < 560]
        dist = [tt.strip() for xx, tt in line if re.match(r'^\d+(米| 米)$|^\d+\.\d+ 公里$', tt.strip())]
        rows.append((min(names, key=len) if names else '', dist[-1] if dist else '',
                     any(tt.strip() == '现场记录' for _, tt in line)))
    return rows


def main():
    seen, same, last_first = [], 0, None
    while True:
        rows = screen()
        # 这一屏的开头可能和已经读到的末尾重叠(拖动时列表不是整屏移动): 找出最长的一段重叠, 从重叠之后接着记
        start, overlap = 0, 0
        for k in range(min(len(rows), len(seen)), 0, -1):
            if [r[0] for r in seen[-k:]] == [r[0] for r in rows[:k]]:
                overlap = k
                break
        if overlap:
            start = overlap
        elif seen and rows:
            known = [s[0] for s in seen]
            start = next((i for i, r in enumerate(rows) if r[0] and r[0] not in known), len(rows))
        seen.extend(r for r in rows[start:] if r[0])
        same = same + 1 if rows and last_first == rows[0][0] else 0
        last_first = rows[0][0] if rows else None
        if same >= 2 or len(seen) > 80:
            break
        run(EMU, 'drag', '540', '1900', '540', '700')
        time.sleep(1.2)
    for name, dist, fix in seen:
        print('%s\t%s\t%s' % (name, dist, '记录' if fix else ''))
    return 0


sys.exit(main())
