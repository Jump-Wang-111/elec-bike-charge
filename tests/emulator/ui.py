"""测试用的小工具: 点控件、读屏幕文字、截图。命令与 tests/emulator/emu.py 相同(转发给它), 另加:
  python -I ui.py texts [正则]        只列出带文字或说明的控件, 可按正则筛选"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EMU = [sys.executable, '-I', os.path.join(HERE, 'emu.py')]


def run(*a):
    r = subprocess.run(EMU + list(a), capture_output=True, text=True, encoding='utf-8', errors='replace')
    return (r.stdout + r.stderr).strip()


def nodes():
    """屏幕上带文字或说明的控件: (中心x, 中心y, 文字, 说明)"""
    out = []
    for line in run('dump').splitlines():
        m = re.match(r'\(\s*(\d+),\s*(\d+)\)\s+(.*)', line)
        if not m:
            continue
        what = m.group(3).strip()
        t = re.match(r"text='(.*)'$", what)
        d = re.match(r"desc='(.*)'$", what)
        out.append((int(m.group(1)), int(m.group(2)), t.group(1) if t else '', d.group(1) if d else ''))
    return out


DIST = re.compile(r'^\d+(米| 米)$|^\d+\.\d+ 公里$')


def school_rows(nodes=None):
    """全校页上屏幕里看得见的行: [(名称, 距离或空串)], 自上而下。每一行右端有"展开"或"收起"按钮。
    距离按文字的样子认, 不按位置: 有"现场记录"标记的行, 距离被挤到 x<560(2026-12-04 模拟器实测 x=474)"""
    nodes = ui_nodes() if nodes is None else nodes
    out = []
    for x, y, t, d in nodes:
        if d in ('展开', '收起'):
            line = [(xx, tt.strip()) for xx, yy, tt, _ in nodes if abs(yy - y) < 14 and tt]
            name = [tt for xx, tt in line if xx < 560 and not DIST.match(tt)]
            dist = [tt for xx, tt in line if DIST.match(tt)]
            if name:
                out.append((name[-1], dist[-1] if dist else ''))
    return out


ui_nodes = nodes

if __name__ == '__main__':
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == 'texts':
        pat = re.compile(a[0]) if a else None
        for x, y, t, d in nodes():
            if t and (pat is None or pat.search(t)):
                print('(%4d,%4d) %s' % (x, y, t))
            elif d and (pat is None or pat.search(d)):
                print('(%4d,%4d) [%s]' % (x, y, d))
    else:
        print(run(cmd, *a))
