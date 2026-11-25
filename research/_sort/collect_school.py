"""把模拟器上全校页当前显示的全部行(名称、距离)读出来, 从当前滚动位置一直读到列表底部。
用法: python -I collect_school.py   -> 每行 "名称<TAB>距离" """
import os
import re, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
EMU = [sys.executable, '-I', os.path.join(os.path.dirname(HERE), '_emu', 'emu.py')]
def dump():
    out = subprocess.run(EMU + ['dump'], capture_output=True, text=True, encoding='utf-8').stdout
    rows = []
    for line in out.splitlines():
        m = re.match(r'\(\s*(\d+),\s*(\d+)\)\s+(text=(?:\'(?:[^\']|\'\')*\'|".*?")|desc=\'(?:[^\']|\'\')*\')', line)
        if not m:
            continue
        rows.append((int(m.group(1)), int(m.group(2)), line.split('  ', 1)[1].strip()))
    return rows
def read():
    nodes = dump()
    out = []
    for x, y, what in nodes:
        if what in ("desc='展开'", "desc='收起'"):
            name = [w[6:-1] for xx, yy, w in nodes if abs(yy - y) < 14 and xx < 560 and w.startswith("text='")]
            dist = [w[6:-1] for xx, yy, w in nodes if abs(yy - y) < 14 and 560 <= xx < 760 and w.startswith("text='")]
            if name:
                out.append((name[-1].strip(), dist[-1] if dist else ''))
    return out
seen = []            # 按出现先后
by_name = {}        # 名称 -> (名称, 距离)。同一行如果读到了两次而其中一次没有读到距离(行正好被屏幕边缘截断), 保留有距离的那次
last_first = None
for _ in range(40):
    rows = read()
    if not rows:
        break
    for r in rows:
        if r[0] not in by_name:
            seen.append(r[0])
            by_name[r[0]] = r
        elif not by_name[r[0]][1] and r[1]:
            by_name[r[0]] = r
    if rows[0] == last_first:
        break          # 拖动之后第一行没变: 已经到底
    last_first = rows[0]
    subprocess.run(EMU + ['drag', '540', '2000', '540', '520'], capture_output=True)
    time.sleep(1.8)
incomplete = [n for n in seen if not by_name[n][1]]
for name in seen:
    print('%s	%s' % by_name[name])
if incomplete:
    print('没有读到距离的行: %d' % len(incomplete), file=sys.stderr)
