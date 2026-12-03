"""往模拟器的模拟定位来源里放一个位置(测试"按距离排序"、"现场记录位置"用)。
用法: python -I mock.py setup                            重建并启用 gps、network 两个测试来源, 打开位置服务
      python -I mock.py <gps|network> <纬度 WGS-84> <经度 WGS-84> [精度米] [距现在多少秒前]
      python -I mock.py enable <gps|network> true|false      启用/停用一个来源
      python -I mock.py service true|false                   打开/关闭整个位置服务
注意: 位置要在 App 登记之后放进去才会送达。App 还没登记时放进去的, 登记时不会补送(2026-11-24 模拟器实测)。
      模拟器重启之后测试来源就没了, 要先 setup(2026-11-25 实测)。Android 15 上 add-test-provider 的选项是
      --powerRequirement <1~3>, 不是旧版的 --powerUsage low|medium|high, 也没有 --accuracy 这个选项(精度跟着每条位置给)"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))   # tests/<子目录>/ 上三层是项目根目录
import android_sdk                          # noqa: E402
ADB = android_sdk.adb()                     # platform-tools 里的 adb, 位置从 android/local.properties 读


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


def setup():
    """重建并启用两个测试来源(gps、network), 再打开位置服务。来源已经存在时 add 那一步会报"已经存在", 不影响"""
    out = []
    out.append(sh('cmd location providers add-test-provider gps --requiresSatellite --supportsAltitude '
                  '--supportsSpeed --supportsBearing --powerRequirement 3'))
    out.append(sh('cmd location providers add-test-provider network --requiresNetwork --supportsAltitude '
                  '--supportsSpeed --supportsBearing --powerRequirement 1'))
    for p in ('gps', 'network'):
        out.append(sh('cmd location providers set-test-provider-enabled %s true' % p) or ('%s 已启用' % p))
    out.append(service(True) or '位置服务已打开')
    return '\n'.join(x for x in out if x)


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[0] == 'setup':
        print(setup())
    elif a[0] == 'enable':
        print(enable(a[1], a[2] == 'true') or 'ok')
    elif a[0] == 'service':
        print(service(a[1] == 'true') or 'ok')
    else:
        print(push(a[0], a[1], a[2], a[3] if len(a) > 3 else None, a[4] if len(a) > 4 else None) or 'ok')
