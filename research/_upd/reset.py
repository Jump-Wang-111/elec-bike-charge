#!/usr/bin/env python3
"""测试用: 重新构建之后, 把测试基础包(T3)重新装进模拟器, 并在测试服务上撤掉旧的发布、重新发布正式包(F4)。
用法(在项目根目录): python -I research/_upd/reset.py        (先运行 research/_upd/build_apks.py 构建好两个包)
退出码: 0 都做成了; 1 有一步没有做成
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ADB = r'C:\Users\<用户名>\AppData\Local\Android\Sdk\platform-tools\adb.exe'
PKG = 'com.jumpwang.evcharge'
NOTES = '1. 新增：在 App 里检查更新、下载并安装新版本\n2. 修复了一些问题'


def run(*args):
    r = subprocess.run(list(args), capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    t3 = os.path.join(ROOT, 'android', 'app', 'build', 'test_apks', 'T3-1.2-rc.apk')
    f4 = os.path.join(ROOT, 'android', 'app', 'build', 'test_apks', 'F4-1.2.apk')
    for f in (t3, f4):
        if not os.path.exists(f):
            print('没有 %s: 先运行 research/_upd/build_apks.py' % f)
            return 1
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
