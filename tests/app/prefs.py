#!/usr/bin/env python3
"""测试用: 读、改模拟器里 App 的设置(shared_prefs/evcharge.xml)。令牌、账号编号、含密钥的值都不显示。
用法(在项目根目录): python -I tests/app/prefs.py show | save <本机文件> | set-relay <地址> | restore <本机文件>
改设置之前先强制停止 App(设置是 App 启动时读的)。模拟器里要装的是调试版(调试版才能用 run-as 读它的私有目录)。"""
import os
import re
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))   # tests/<子目录>/ 上三层是项目根目录
import android_sdk                          # noqa: E402
ADB = android_sdk.adb()                     # platform-tools 里的 adb, 位置从 android/local.properties 读
PKG = 'com.jumpwang.evcharge'
REMOTE_TMP = '/data/local/tmp/evcharge_prefs.xml'


def adb(*args):
    r = subprocess.run([ADB, *args], capture_output=True)
    return r.returncode, r.stdout, r.stderr.decode('utf-8', 'replace').strip()


def read():
    rc, out, err = adb('shell', 'run-as', PKG, 'cat', 'shared_prefs/evcharge.xml')
    if rc != 0:
        raise SystemExit('读不到设置(App 装了吗? 是不是调试版?): ' + err)
    return out.decode('utf-8', 'replace').replace('\r\n', '\n')


def write(text):
    path = os.path.join(tempfile.gettempdir(), 'evcharge_prefs_new.xml')
    open(path, 'w', encoding='utf-8', newline='\n').write(text)
    try:
        rc, _, err = adb('push', path, REMOTE_TMP)
        if rc != 0:
            raise SystemExit('传不到模拟器: ' + err)
        rc, _, err = adb('shell', 'run-as', PKG, 'cp', REMOTE_TMP, 'shared_prefs/evcharge.xml')
        if rc != 0:
            raise SystemExit('写不进 App 的设置: ' + err)
    finally:
        adb('shell', 'rm', '-f', REMOTE_TMP)
        os.remove(path)


def show(text):
    for m in re.finditer(r'<(string|long|boolean) name="([^"]+)"[^>]*>([^<]*)', text):
        name, v = m.group(2), m.group(3)
        # 令牌、账号编号、含密钥的值一律不显示, 只显示长度
        if name in ('authorization', 'openId') or 'key=' in v:
            shown = '<%d 个字符, 不显示>' % len(v)
        else:
            shown = v[:50] + '…' if len(v) > 50 else v
        print('  %-14s %s' % (name, shown))
    m = re.search(r'<string name="relayUrl">([^<]*)', text)
    print('  服务器地址: ' + ('没有这一项' if not m else ('已配置' if m.group(1) else '空的')))


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__.strip())
        return 1
    if a[0] == 'show':
        show(read())
    elif a[0] == 'save':
        open(a[1], 'w', encoding='utf-8', newline='\n').write(read())
        print('已保存到', a[1])
    elif a[0] == 'set-relay':
        adb('shell', 'am', 'force-stop', PKG)
        t = read()
        line = '<string name="relayUrl">%s</string>' % escape(a[1])
        if '<string name="relayUrl">' in t:
            t = re.sub(r'<string name="relayUrl">[^<]*</string>', lambda m: line, t)
        else:
            t = t.replace('</map>', '    ' + line + '\n</map>')
        write(t)
        print('服务器地址已改写。现在的设置:')
        show(read())
    elif a[0] == 'restore':
        adb('shell', 'am', 'force-stop', PKG)
        write(open(a[1], encoding='utf-8').read())
        print('已恢复。现在的设置:')
        show(read())
    else:
        print(__doc__.strip())
        return 1
    return 0


if __name__ == '__main__':      # 被别的测试脚本 import 时(retry_test.py 用它的 read 和 write)不执行命令
    sys.exit(main())
