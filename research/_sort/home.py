"""首页"按距离排序"的测试工具。
  python -I home.py rows                         列出首页屏幕上看得到的卡片: (名称, 距离)
  python -I home.py sort <纬度> <经度>            点 排序 -> 按距离排序, 2 秒后放入一个网络位置(精度 70 米), 等到第 9.5 秒
  python -I home.py sort-none                    点 排序 -> 按距离排序, 不放任何位置(等满 8 秒)
  python -I home.py default                      点 排序 -> 默认顺序
  python -I home.py lines                        列出顶部的提示条"""
import os
import subprocess
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
import mock
import ui


def rows():
    n = ui.nodes()
    out = []
    for x, y, t, d in n:
        if d == '更多':
            name = [t for xx, yy, t, _ in n if abs(yy - y) < 16 and xx < 700 and t]
            dist = [t for xx, yy, t, _ in n if 60 < yy - y < 140 and (t.startswith('距离 ') or '位置' in t or '信息' in t)]
            out.append((name[-1] if name else '?', dist[0].replace('距离 ', '') if dist else ''))
    return out


def pick(item):
    ui.run('tapdesc', '排序'); time.sleep(1.1)
    hit = [(x, y) for x, y, t, d in ui.nodes() if t == item]
    assert len(hit) == 1, hit
    return hit[0]


def sort(pos=None):
    x, y = pick('按距离排序')
    t0 = time.time()
    subprocess.Popen([mock.ADB, 'shell', 'input', 'tap', str(x), str(y)])
    if pos:
        time.sleep(max(0, t0 + 2 - time.time()))
        mock.push('network', pos[0], pos[1], '70')
    time.sleep(max(0, t0 + 9.5 - time.time()))


def default():
    x, y = pick('默认顺序')
    subprocess.run([mock.ADB, 'shell', 'input', 'tap', str(x), str(y)]); time.sleep(1.5)


if __name__ == '__main__':
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == 'rows':
        for r in rows():
            print('   %-10s %s' % (r[1] or '-', r[0]))
    elif cmd == 'lines':
        for _, _, t, _ in ui.nodes():
            if '位置' in t or '排序' in t or '权限' in t:
                print('   ' + t)
    elif cmd == 'sort':
        sort(a[:2])
    elif cmd == 'sort-none':
        sort()
    elif cmd == 'default':
        default()
