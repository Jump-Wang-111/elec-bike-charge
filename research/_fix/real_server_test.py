#!/usr/bin/env python3
"""在模拟器上对真实服务器做端到端测试(查询全部经由服务器; 1.3.1 起全校名单也从服务器取)。只读, 不上传任何东西。
做法:
  1. 把 App 的服务器地址改成真实服务器的公网地址(research/_upd/set_real_relay.py, 密钥不显示);
  2. 清掉模拟器里的桩列表: 重试测试留下的 4 台是模拟平台给的编号, 真实平台不认识(回"设备未登记");
     清掉后 App 启动时重新预置 4 台真实的桩(2026-11-30 第一次跑没做这一步, 首页 4 张卡片都是"设备未登记");
  3. 重新启动 App, 读界面: 首页 4 台预置的桩是否都显示出了空闲数(顶部读一次、滚到底再读一次, 按卡片核对);
     全校页是否显示"共 N 台"(N = 服务器上名单的台数; 1.3.1 起名单在服务器上维护, 这里按仓库里的正本核对);
     设置里手动"检查更新"的结果(装的就是最新的, 应当是"已是最新版本")。
截图存到 research/_emu/shots/real_*.png。
用法(在项目根目录, 模拟器已启动, 装的是要测的版本): python -I research/_fix/real_server_test.py
退出码: 0 全部符合; 1 有不符合的
"""
import json
import os
import re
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

bad = 0
# 装的应当是哪个版本: 从 build.gradle.kts 里读(2026-12-02 之前这里写死着"装的是 1.3.0")
_g = open(os.path.join(ROOT, 'android', 'app', 'build.gradle.kts'), encoding='utf-8').read()
APP_NAME = re.search(r'[Vv]ersionName"\)\.orNull \?: "([^"]+)"', _g).group(1)
SCHOOL_N = '共 %d 台' % len(json.load(open(os.path.join(ROOT, 'research', 'school_piles.json'), encoding='utf-8')))   # 全校名单的台数(仓库里的正本 = 服务器上发布的)


def check(ok, name, detail=''):
    global bad
    bad += not ok
    print(('  ok  ' if ok else '  失败 ') + name, detail, flush=True)


def nodes():
    """界面上的控件 (文字, 说明, 中心x, 中心y)。界面在动时 uiautomator 偶尔读不成: 重试 3 次"""
    for _ in range(3):
        try:
            return drive.nodes()
        except Exception:
            time.sleep(0.5)
    return []


def sh(*args):
    """在模拟器上执行一条 shell 命令。有输出就打印: 命令写错时 adb 的报错不能吞掉"""
    out = drive.sh(*args)
    if out:
        print('   (shell %s: %s)' % (' '.join(args[:3]), out[:120]))


def texts():
    return [n[0] for n in nodes() if n[0]]


def wait(pred, timeout):
    """反复读界面(pred 收到的是文字列表), 直到 pred 为真。返回 (那一时刻的文字列表, 用时秒); 超时返回 ([], 用时)"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        ts = texts()
        if pred(ts):
            return ts, time.time() - t0
        time.sleep(0.3)
    return [], time.time() - t0


def card_states():
    """首页上每张看得见的卡片: [(标题, 空闲数那一行, 重试或失败的提示)]。卡片用各自的"刷新"按钮分开,
    一张卡片上的文字在它的刷新按钮上下 80 像素以内到下一张的刷新按钮上下 80 像素之前"""
    ns = nodes()
    btn_y = sorted(n[3] for n in ns if n[1] == '刷新')
    ts = sorted((n for n in ns if n[0]), key=lambda n: n[3])
    out = []
    for j, y in enumerate(btn_y):
        y1 = btn_y[j + 1] if j + 1 < len(btn_y) else 10 ** 6
        region = [n[0] for n in ts if y - 80 <= n[3] < y1 - 80]
        out.append((
            region[0] if region else '',
            next((t for t in region if t.startswith(('空闲 ', '满员 '))), ''),
            next((t for t in region if '正在重试' in t or '刷新失败' in t or '点击右上角刷新按钮' in t), ''),
        ))
    return out


def wait_cards(timeout):
    """反复读首页, 直到屏幕上看得见的卡片都显示出了空闲数、没有在重试、没有失败。返回 (卡片, 用时秒, 是否满足)"""
    t0 = time.time()
    cards = []
    while time.time() - t0 < timeout:
        cards = card_states()
        if cards and all(status and not problem for _, status, problem in cards):
            return cards, time.time() - t0, True
        time.sleep(0.3)
    return cards, time.time() - t0, False


r = subprocess.run([sys.executable, '-I', os.path.join(ROOT, 'research', '_upd', 'set_real_relay.py')], capture_output=True)
out = (r.stdout + r.stderr).decode('utf-8', 'replace').strip()
check(r.returncode == 0, '服务器地址已改成真实服务器', out.splitlines()[-1] if out else '')
# 清掉桩列表(App 已经被 set_real_relay 强制停止了)
xml = prefs.read()
prefs.write(re.sub(r'\s*<string name="stations">.*?</string>', '', xml, flags=re.S))
drive.launch(settle=1)
top, el, ok = wait_cards(90)
drive.shot('real_home')
if not ok:
    print('   顶部的卡片:', top)
sh('input', 'swipe', '500', '1600', '500', '500', '400')      # 滚到底, 读剩下的卡片
time.sleep(1.2)
bottom = card_states()
drive.shot('real_home_bottom')
cards = sorted(set(top) | set(bottom))        # 两次读到的卡片合起来(两张一样的卡片重复出现时只算一次)
check(ok and len(cards) == 4 and all(status and not problem for _, status, problem in cards),
      '首页: 4 台预置的桩都显示出了空闲数(手机 → 公网网关 → 服务器 → 平台)', '%.1f 秒 %s' % (el, cards))
if not any(t.startswith('全校充电桩') for t in texts()):
    sh('input', 'swipe', '500', '600', '500', '1700', '400')  # 滚回顶部
    time.sleep(1)
if drive.tap_part('全校充电桩'):
    ts, el = wait(lambda ts: any(SCHOOL_N in t for t in ts) and not any('正在重试' in t for t in ts), 90)
    line = [t for t in ts if SCHOOL_N in t]
    # 2026-12-02 起服务器按编号补查名单里附近查询没有返回的桩: 顶部不再有"平台没有返回 N 台"
    check(len(line) > 0 and not any('名单没有' in t for t in ts) and not any('平台没有返回' in t for t in line),
          '全校页: 显示"%s"(名单是从真实服务器取的), 没有"没有取到/没有更新"和"平台没有返回"的提示' % SCHOOL_N,
          '%.1f 秒 %s' % (el, line[:1]))
    drive.shot('real_school')
    drive.tapdesc('关闭')
    time.sleep(1)
else:
    check(False, '打不开全校页', '')

# 设置里手动检查更新: 对话框可能要往下滚才看得到"检查更新"
found = False
for _ in range(5):
    if drive.tapdesc('设置'):
        found = True
        break
    time.sleep(0.5)
if found:
    tapped = False
    for _ in range(5):
        if drive.tap_part('检查更新'):
            tapped = True
            break
        sh('input', 'swipe', '500', '1500', '500', '700', '400')
        time.sleep(0.8)
    check(tapped, '设置: 点了"检查更新"', '')
    ts, el = wait(lambda ts: any(t == '已是最新版本' for t in ts), 60)
    line = [t for t in texts() if '最新版本' in t or '有新版本' in t or '检查更新失败' in t or '没有成功' in t]
    check(len(ts) > 0, '设置: 手动检查更新的结果是"已是最新版本"(装的是 %s, 服务器上发布的版本不比它新)' % APP_NAME, '%.1f 秒 %s' % (el, line[:1]))
    drive.shot('real_settings_update')
    sh('input', 'keyevent', '4')          # 关掉设置对话框
    time.sleep(0.8)
else:
    check(False, '打不开设置', '')
print('FAILED_CASES', bad)
sys.exit(1 if bad else 0)
