"""往模拟器的模拟定位来源里放一个位置(测试"按距离排序"用)。
用法: python -I mock.py <gps|network> <纬度 WGS-84> <经度 WGS-84> [精度米] [距现在多少秒前]
      python -I mock.py enable <gps|network> true|false      启用/停用一个来源
      python -I mock.py service true|false                   打开/关闭整个位置服务
注意: 位置要在 App 登记之后放进去才会送达。App 还没登记时放进去的, 登记时不会补送(2026-11-24 模拟器实测)"""
import subprocess
import sys
import time

ADB = r'C:\Users\<用户名>\AppData\Local\Android\Sdk\platform-tools\adb.exe'


def sh(cmd):
    r = subprocess.run([ADB, 'shell', cmd], capture_output=True, text=True, encoding='utf-8', errors='replace')
    return (r.stdout + r.stderr).strip()


def push(prov, lat, lng, acc=None, age=None):
    cmd = 'cmd location providers set-test-provider-location %s --location %s,%s' % (prov, lat, lng)
    if acc is not None:
        cmd += ' --accuracy %s' % acc
    if age is not None:
        cmd += ' --time %d' % (int(time.time() * 1000) - int(age) * 1000)
    return sh(cmd)


def enable(prov, on):
    return sh('cmd location providers set-test-provider-enabled %s %s' % (prov, 'true' if on else 'false'))


def service(on):
    return sh('cmd location set-location-enabled %s' % ('true' if on else 'false'))


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[0] == 'enable':
        print(enable(a[1], a[2] == 'true') or 'ok')
    elif a[0] == 'service':
        print(service(a[1] == 'true') or 'ok')
    else:
        print(push(a[0], a[1], a[2], a[3] if len(a) > 3 else None, a[4] if len(a) > 4 else None) or 'ok')
