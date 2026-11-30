#!/usr/bin/env python3
"""在模拟器上走一遍"App 内更新"(1.2.1 -> 1.3.0), 安装包经公网网关从真实服务器下载。除了下载和安装, 不上传任何东西。
步骤: 卸载 -> 装 1.2.1 -> 服务器地址指向真实服务器(research/_upd/set_real_relay.py, 密钥不显示) -> 启动:
  首页出现"有新版本 1.3.0 · 点这里更新" -> 点它进更新页面 -> "下载并安装" -> 等系统安装界面 -> 点"更新" ->
  装上的版本变成 1.3.0 -> 再启动: 首页的桩经服务器查到了状态; 1.2.1 存在本机的平台令牌(openId、authorization)已被清掉。
"允许安装应用"的权限事先用 appops 授予(询问和跳去设置的流程本身在 1.2 时测过, 1.3.0 没有改这一段)。
用法(在项目根目录, 模拟器已启动, 真实服务器上已经发布 1.3.0): python -I research/_fix/real_update_test.py <1.2.1 的安装包>
退出码: 0 全部符合; 1 有不符合的
"""
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, 'research', '_upd'))
sys.path.insert(0, HERE)
import drive
import prefs

OLD = sys.argv[1] if len(sys.argv) > 1 else ''
NEW_APK = os.path.join(ROOT, 'android', 'app', 'build', 'outputs', 'apk', 'debug', 'app-debug.apk')
bad = 0


def check(ok, name, detail=''):
    global bad
    bad += not ok
    print(('  ok  ' if ok else '  失败 ') + name, detail, flush=True)


def adb(*a):
    r = subprocess.run([drive.ADB, *a], capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def nodes():
    for _ in range(3):
        try:
            return drive.nodes()
        except Exception:
            time.sleep(0.5)
    return []


def texts():
    return [n[0] for n in nodes() if n[0]]


def focus():
    return drive.sh('dumpsys', 'window', '|', 'grep', '"mCurrentFocus"', '|', 'cut', '-c1-140')


def wait(pred, timeout, step=1.0):
    """反复读界面(pred 收到文字列表), 直到 pred 为真。返回 (那一时刻的文字列表, 用时秒); 超时返回 ([], 用时)"""
    t0 = time.time()
    last = []
    while time.time() - t0 < timeout:
        last = texts()
        if pred(last):
            return last, time.time() - t0
        time.sleep(step)
    return [], time.time() - t0


def card_states():
    ns = nodes()
    btn_y = sorted(n[3] for n in ns if n[1] == '刷新')
    ts = sorted((n for n in ns if n[0]), key=lambda n: n[3])
    out = []
    for j, y in enumerate(btn_y):
        y1 = btn_y[j + 1] if j + 1 < len(btn_y) else 10 ** 6
        region = [n[0] for n in ts if y - 80 <= n[3] < y1 - 80]
        out.append((region[0] if region else '',
                    next((t for t in region if t.startswith(('空闲 ', '满员 '))), ''),
                    next((t for t in region if '正在重试' in t or '刷新失败' in t or '点击右上角刷新按钮' in t), '')))
    return out


if not os.path.isfile(OLD):
    print('用法: python -I research/_fix/real_update_test.py <1.2.1 的安装包>')
    sys.exit(1)

print('== 装 1.2.1')
drive.stop()
adb('uninstall', drive.PKG)
rc, out = adb('install', OLD)
check(rc == 0, '安装 1.2.1', out[-40:])
v = drive.version()
check('versionCode=5' in v and 'versionName=1.2.1' in v, '装上的是 1.2.1', v)
rc, out = adb('shell', 'appops', 'set', drive.PKG, 'REQUEST_INSTALL_PACKAGES', 'allow')
drive.launch(2)                       # 刚装好的 App 还没有设置文件: 先启动一次让它建出来
for _ in range(40):
    try:
        prefs.read()
        break
    except SystemExit:
        time.sleep(0.5)
r = subprocess.run([sys.executable, '-I', os.path.join(ROOT, 'research', '_upd', 'set_real_relay.py')], capture_output=True)
out = (r.stdout + r.stderr).decode('utf-8', 'replace').strip()
check(r.returncode == 0, '服务器地址已改成真实服务器', out.splitlines()[-1] if out else '')

print('== 1.2.1 启动, 检查更新')
drive.launch(1)
ts, el = wait(lambda ts: any('有新版本 1.3.0' in t for t in ts), 90)
line = [t for t in ts if '有新版本' in t]
check(len(ts) > 0, '首页出现"有新版本 1.3.0 · 点这里更新"', '%.1f 秒 %s' % (el, line[:1]))
if not ts:
    print('   首页上的文字:', [t[:40] for t in texts() if '版本' in t or '失败' in t][:4])
    drive.shot('upd_home_fail')
else:
    drive.shot('upd_home_banner')
# 1.2.1 向服务器取过令牌并存在本机: 记下"有没有"(不显示内容), 升级后应当被清掉
xml_before = prefs.read()
had_cred = 'name="authorization"' in xml_before and 'name="openId"' in xml_before
check(had_cred, '升级前: 1.2.1 的本机存着平台的令牌(只为证明升级后清掉的是真实存过的)', '')

print('== 更新页面')
check(bool(drive.tap_part('点这里更新')), '点了首页的提示')
ts, el = wait(lambda ts: any(t == '下载并安装' for t in ts), 20)
check(any('新版本 1.3.0' in t for t in ts), '更新页面: 写着"当前版本 1.2.1 → 新版本 1.3.0"',
      '%.1f 秒 %s' % (el, [t for t in ts if '新版本' in t or '当前版本' in t][:1]))
drive.shot('upd_page')

print('== 下载并安装')
t0 = time.time()
check(bool(drive.tap_part('下载并安装')), '点了"下载并安装"')
last_progress = ''
installer = False
while time.time() - t0 < 900:
    f = focus()
    if 'packageinstaller' in f.lower() or 'permissioncontroller' in f.lower() or 'install' in f.lower():
        installer = True
        break
    for t in texts():
        if '正在下载' in t or '中途断开' in t or '没有下完' in t or '对不上' in t or '已下载' in t:
            if t != last_progress:
                last_progress = t
                print('   %5.0f 秒  %s' % (time.time() - t0, t[:70]), flush=True)
    time.sleep(2)
check(installer, '下载完成、核对通过, 系统的安装界面出现了', '%.0f 秒, 最后看到的进度: %s' % (time.time() - t0, last_progress[:50]))
if not installer:
    drive.shot('upd_download_fail')
    print('   页面上的文字:', [t[:60] for t in texts() if '下载' in t or '失败' in t or '安装' in t][:6])
    print('FAILED_CASES', bad)
    sys.exit(1)
drive.shot('upd_installer')

print('== 系统安装界面')
# 这台模拟器的系统是英文的: 按钮文字是大写的 UPDATE(2026-11-30 第一次跑只找了"更新"和"Update", 没点成)
ts, el = wait(lambda ts: any(t.strip().lower() in ('更新', 'update') for t in ts), 20)
btn = [n for n in nodes() if n[0].strip().lower() in ('更新', 'update')]
check(bool(btn), '安装界面有"更新"按钮', [t[:30] for t in ts][:6])
if btn:
    drive.sh('input', 'tap', str(btn[0][2]), str(btn[0][3]))
t0 = time.time()
v = ''
while time.time() - t0 < 180:
    v = drive.version()
    if 'versionCode=6' in v:
        break
    time.sleep(2)
check('versionCode=6' in v and 'versionName=1.3.0' in v, '装上的版本变成了 1.3.0', '%.0f 秒 %s' % (time.time() - t0, v))
if 'versionCode=6' not in v:           # 没装上就不用往下测了(下面的检查都是针对 1.3.0 的)
    drive.shot('upd_install_fail')
    print('FAILED_CASES', bad)
    sys.exit(1)

print('== 启动 1.3.0')
drive.stop()
drive.launch(1)
t0 = time.time()
cards = []
while time.time() - t0 < 90:
    cards = card_states()
    if len(cards) >= 2 and all(status and not problem for _, status, problem in cards):
        break
    time.sleep(0.5)
check(len(cards) >= 2 and all(status and not problem for _, status, problem in cards),
      '首页: 卡片都显示出了状态(1.3.0 经由真实服务器查询)', '%.1f 秒 %s' % (time.time() - t0, cards))
drive.shot('upd_after_home')
xml_after = prefs.read()
check(had_cred and 'name="authorization"' not in xml_after and 'name="openId"' not in xml_after,
      '升级后: 1.2.1 存在本机的平台令牌已被 1.3.0 清掉', '')
check('name="relayUrl"' in xml_after, '升级后: 服务器地址还在(不用重新填)', '')
print('FAILED_CASES', bad)
sys.exit(1 if bad else 0)
