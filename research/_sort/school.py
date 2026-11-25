"""全校页"按距离排序"的测试工具(页面要已经打开)。
  python -I school.py rows                 列出屏幕上看得到的行: (距离, 名称)
  python -I school.py sort <纬度> <经度>    点 排序 -> 按距离排序, 2 秒后放入一个网络位置(精度 70 米), 等到第 9.5 秒
  python -I school.py default              点 排序 -> 默认顺序"""
import os
import subprocess
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
import mock
import ui


def pick(item):
    ui.run('tapdesc', '排序'); time.sleep(1.1)
    hit = [(x, y) for x, y, t, d in ui.nodes() if t == item]
    assert len(hit) == 1, hit
    return hit[0]


def sort(lat, lng):
    x, y = pick('按距离排序')
    t0 = time.time()
    subprocess.Popen([mock.ADB, 'shell', 'input', 'tap', str(x), str(y)])
    time.sleep(max(0, t0 + 2 - time.time()))
    mock.push('network', lat, lng, '70')
    time.sleep(max(0, t0 + 9.5 - time.time()))


def default():
    x, y = pick('默认顺序')
    subprocess.run([mock.ADB, 'shell', 'input', 'tap', str(x), str(y)]); time.sleep(1.5)


if __name__ == '__main__':
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == 'rows':
        for name, dist in ui.school_rows():
            print('   %-9s %s' % (dist or '-', name))
    elif cmd == 'sort':
        sort(a[0], a[1])
    elif cmd == 'default':
        default()
