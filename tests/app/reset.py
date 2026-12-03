#!/usr/bin/env python3
"""测试用: 重新构建之后, 把测试基础包(T3)重新装进模拟器, 并在测试服务上撤掉旧的发布、重新发布正式包。
正式包取 android/app/build/test_apks/ 里版本号最高的那一个 F<版本号>-<版本名>.apk(build_apks.py 每发一个版本会多出一个)。
用法(在项目根目录): python -I tests/app/reset.py        (先运行 tests/app/build_apks.py 构建好两个包)
退出码: 0 都做成了; 1 有一步没有做成
"""
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))   # tests/<子目录>/ 上三层是项目根目录
import android_sdk                          # noqa: E402
ADB = android_sdk.adb()                     # platform-tools 里的 adb, 位置从 android/local.properties 读
PKG = 'com.jumpwang.evcharge'
NOTES = '这是测试用的更新说明。'


def run(*args):
    r = subprocess.run(list(args), capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    keep = os.path.join(ROOT, 'android', 'app', 'build', 'test_apks')
    t3 = os.path.join(keep, 'T3-1.2-rc.apk')
    releases = []
    for f in glob.glob(os.path.join(keep, 'F*.apk')):
        m = re.match(r'F(\d+)-(.+)\.apk$', os.path.basename(f))
        if m:
            releases.append((int(m.group(1)), f))
    f4 = max(releases)[1] if releases else None
    for f in (t3, f4):
        if not f or not os.path.exists(f):
            print('没有 %s: 先运行 tests/app/build_apks.py' % f)
            return 1
    print('测试基础包: %s; 正式包: %s' % (os.path.basename(t3), os.path.basename(f4)))
    subprocess.run([ADB, 'shell', 'am', 'force-stop', PKG], capture_output=True)
    rc, out = run(ADB, 'install', '-r', '-d', t3)      # -d: 模拟器里装着更新的版本时允许降级(调试包才行)
    print('装进模拟器:', out.replace('\n', ' '))
    if rc != 0:
        return 1
    rc, out = run(sys.executable, '-I', os.path.join(HERE, 'release.py'), 'clear')
    print('撤掉旧的发布:', out.replace('\n', ' | ')[:120])
    rc, out = run(sys.executable, '-I', os.path.join(HERE, 'release.py'), 'set', f4, '--notes', NOTES)
    print('重新发布:', out.replace('\n', ' | ')[:160])
    if rc != 0:
        return 1
    rc, out = run(ADB, 'shell', 'dumpsys', 'package', PKG, '|', 'grep', '-E', '"versionCode|versionName"', '|', 'head', '-2')
    print('模拟器里现在装的版本:', out.replace('\n', ' | '))
    return 0


sys.exit(main())
