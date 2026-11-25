#!/usr/bin/env python3
"""测试用: 在记录页面上点"开始定位"或"重新定位", 等屏幕上出现"正在定位"(这时 App 已经登记)之后再推位置, 然后等定位结束。
不能掐着时间推: "点一下"这个动作本身要先读一遍屏幕(约 3.5 秒), 推早了 App 还没登记, 位置收不到(2026-11-25 实测)。
如果系统先弹出权限询问, 需要自己点允许(本脚本最多等 25 秒)。
用法(在项目根目录): python -I research/_fix/locate.py <按钮文字> <精度米> [纬度 WGS-84] [经度 WGS-84]
      纬度、经度默认是"信息科学实验楼南侧"这台桩的真实位置(WGS-84)"""
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # research/_fix -> 项目根目录
UI = [sys.executable, '-I', os.path.join(ROOT, 'research', '_sort', 'ui.py')]
MOCK = [sys.executable, '-I', os.path.join(ROOT, 'research', '_sort', 'mock.py')]


def run(cmd, *a):
    r = subprocess.run(cmd + list(a), capture_output=True)
    return (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def texts():
    return run(UI, 'texts')


def main():
    button, acc = sys.argv[1], sys.argv[2]
    lat = sys.argv[3] if len(sys.argv) > 3 else '39.95582'
    lng = sys.argv[4] if len(sys.argv) > 4 else '116.31309'
    if button not in texts():
        print('屏幕上没有"%s"这个按钮' % button)
        return 1
    t0 = time.time()
    subprocess.Popen(UI + ['taptext', button], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    seen = None
    while time.time() - t0 < 25:                 # 可能先要经过系统的权限询问
        if '正在定位' in texts():
            seen = time.time() - t0
            break
        time.sleep(0.4)
    if seen is None:
        print('25 秒内没有看到"正在定位"')
        return 1
    print('点击之后 %.1f 秒: 屏幕上出现"正在定位"' % seen)
    for _ in range(4):                           # 登记之后再推, 连推 4 次
        out = run(MOCK, 'gps', lat, lng, acc)
        print('  推位置(%s, %s, 精度 %s): %s' % (lat, lng, acc, out or 'ok'))
        time.sleep(0.8)
    t1 = time.time()
    t = ''
    while time.time() - t1 < 20:
        t = texts()
        if '正在定位' not in t and ('这次的位置' in t or '没有取到位置' in t or '没有位置权限' in t):
            break
        time.sleep(0.5)
    print('定位结束: 距推第一个位置 %.1f 秒' % (time.time() - t1))
    for line in t.splitlines():
        if re.search('这次的位置|没有取到位置|没有位置权限|超过|不能上传', line):
            print(' ', line[:220])
    return 0


sys.exit(main())
