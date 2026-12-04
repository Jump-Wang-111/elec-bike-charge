#!/usr/bin/env python3
"""测试用: 在记录页面上点"开始定位"或"重新定位", 等屏幕上出现"正在定位"(这时 App 已经登记)之后再推位置, 然后等定位结束。
不能掐着时间推: "点一下"这个动作本身要先读一遍屏幕(约 3.5 秒), 推早了 App 还没登记, 位置收不到(2026-11-25 实测)。
如果系统先弹出权限询问, 需要自己点允许(本脚本最多等 25 秒)。
用法(在项目根目录): python -I tests/app/locate.py <按钮文字> <精度米> [纬度 WGS-84] [经度 WGS-84]
      纬度、经度默认是"信息科学实验楼南侧"这台桩的真实位置(WGS-84)"""
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # tests/<子目录> -> 项目根目录
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))   # tests/<子目录>/ 上三层是项目根目录
import android_sdk                          # noqa: E402
ADB = [android_sdk.adb()]                # 命令开头的列表(下面的 run() 用 cmd + list(a) 拼命令); adb 的位置从 android/local.properties 读
UI = [sys.executable, '-I', os.path.join(ROOT, 'tests', 'emulator', 'ui.py')]
MOCK = [sys.executable, '-I', os.path.join(ROOT, 'tests', 'emulator', 'mock.py')]


def run(cmd, *a):
    """返回 (输出, 退出码)"""
    r = subprocess.run(cmd + list(a), capture_output=True)
    return (r.stdout + r.stderr).decode('utf-8', 'replace').strip(), r.returncode


def texts():
    return run(UI, 'texts')[0]


def button_at(want):
    """文字是 want 的那个控件的中心坐标 (x, y); 屏幕上没有时返回 None"""
    for line in run(UI, 'dump')[0].splitlines():
        m = re.match(r'\(\s*(\d+),\s*(\d+)\)\s+text=\'(.*)\'\s*$', line)
        if m and m.group(3) == want:
            return int(m.group(1)), int(m.group(2))
    return None


def main():
    button, acc = sys.argv[1], sys.argv[2]
    lat = sys.argv[3] if len(sys.argv) > 3 else '39.95582'
    lng = sys.argv[4] if len(sys.argv) > 4 else '116.31309'
    pos = button_at(button)
    if pos is None:
        print('屏幕上没有"%s"这个按钮' % button)
        return 1
    t0 = time.time()
    # 先读一次屏幕拿到按钮的位置, 点下去, 然后才循环读屏幕。不能一边点一边读: "点"自己也要先读屏幕,
    # 两个读屏幕的命令同时跑会互相干扰(uiautomator dump 写的是同一个文件), 等读到时"正在定位"那几秒已经过去了
    # (2026-11-30 实测: 模拟器重启之后变快, 这个干扰就暴露出来, 连续两次都没读到"正在定位")
    run(ADB, 'shell', 'input', 'tap', str(pos[0]), str(pos[1]))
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
        out, rc = run(MOCK, 'gps', lat, lng, acc)
        print('  推位置(%s, %s, 精度 %s): %s' % (lat, lng, acc, out or 'ok'))
        if rc != 0:                              # 没推进去(mock.py 已打印模拟器的报错, 多半是测试来源不存在): 定位不会有结果, 不再等
            return 1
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
