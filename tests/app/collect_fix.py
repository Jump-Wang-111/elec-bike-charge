#!/usr/bin/env python3
"""测试用: 把全校页列表里的每一行读出来(名称、距离、有没有"现场记录"标记), 自上而下。从列表顶部开始读, 自动翻到底。
已有的 collect_school.py 按"距离文字在 x 560~760"找距离; 行里多了"现场记录"标记之后距离会往左挪, 所以另写这一个。
名称不能只按位置找: 有"现场记录"标记的行, 距离被挤到 x<560(2026-12-04 模拟器实测 x=474), 按"x<560 里最短的一条"找名称会把距离当成名称。
用法(在项目根目录): python -I tests/app/collect_fix.py"""
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # tests/<子目录> -> 项目根目录
EMU = [sys.executable, '-I', os.path.join(ROOT, 'tests', 'emulator', 'emu.py')]
DIST = re.compile(r'^\d+(米| 米)$|^\d+\.\d+ 公里$')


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
        # 名称: 这一行里 x<560、不是距离的文字里最短的一条。距离: 按文字的样子认, 不看位置
        names = [tt for xx, tt in line if xx < 560 and not DIST.match(tt.strip())]
        dist = [tt.strip() for xx, tt in line if DIST.match(tt.strip())]
        rows.append((min(names, key=len) if names else '', dist[-1] if dist else '',
                     any(tt.strip() == '现场记录' for _, tt in line)))
    return rows


def main():
    seen, same, last_first = [], 0, None
    while True:
        rows = screen()
        for r in rows:
            if not r[0]:
                continue
            i = next((j for j in range(len(seen) - 1, -1, -1) if seen[j][0] == r[0]), None)
            if i is None:
                seen.append(r)             # 列表只往下翻, 没读到的行都在已经读到的后面
            else:
                # 同一行又读到了, 取两次的并集(同一行的内容不会变)。屏幕最底下的行只露出上面一截时, 名称(字高大)还看得见,
                # 距离(字高小)已经出了屏幕, 读出来没有距离; 翻到下一屏这一行才完整(2026-12-04 模拟器实测: 名称的可见高度 3 像素)。
                # 以前把这一屏开头和上一屏末尾重名的行当作重叠跳过, 那条没有距离的记录就留下来了
                seen[i] = (seen[i][0], seen[i][1] or r[1], seen[i][2] or r[2])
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
