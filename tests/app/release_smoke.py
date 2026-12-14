#!/usr/bin/env python3
"""在模拟器上测试"不带离线地图的安装包"(放进 GitHub Release 的那一种): 打开地图页面时不闪退, 写明"这个安装包里没有离线地图"。
1.3.3 及以前, 这样的包一点"查看位置"就闪退(2026-12-04 修掉, 1.3.4 起)。回归测试(regress.py)里的"查看地图"默认地图在,
所以不带地图的包要单独跑这一项。

前提: 模拟器已启动; 装的是要测的那个包; App 的服务器地址已经配好(先用 tests/app/set_real_relay.py 指向真实服务器,
或者用本机的测试服务)。首页第一张卡片要有"查看位置"的图标 —— 桩有坐标时才有, 首页预置的桩的真实坐标来自服务器。
做法: 重新启动 App(回到首页; 不读设置页 —— 那一页会把含密钥的服务器地址显示在屏幕上); 先确认装着的包里没有 .mbtiles;
      点第一张卡片的"查看位置"(图标); 读界面上的文字; 按返回键回首页。
只读: 不点"用地图App打开"(它会弹出选择手机地图 App 的窗口), 不上传任何东西。截图存到 tests/emulator/shots/release_nomap_map.png。
用法(在项目根目录): python -I tests/app/release_smoke.py
退出码: 0 全部符合; 1 有不符合的; 2 前提不满足(装的不是不带离线地图的包)"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8')
bad = 0


def ok(cond, name, detail=''):
    global bad
    bad += not cond
    print('%s %s%s' % ('ok  ' if cond else 'FAIL', name, ('  ' + str(detail)[:260]) if detail else ''))
    return bool(cond)


def descs():
    return [d for t, d, x, y in drive.nodes() if d]


path = drive.sh('pm', 'path', drive.PKG).replace('package:', '')
tiles = drive.sh('unzip', '-l', path, '|', 'grep', '-c', 'mbtiles') if path else ''
if not path or not tiles.strip().isdigit() or int(tiles) != 0:
    print('前提不满足: 装着的包里有离线地图(或者读不出装着的包), 这个测试是给不带离线地图的包的。pm path: %r, mbtiles: %r' % (path, tiles))
    sys.exit(2)
print('   装着的包里 .mbtiles 的条目数: 0')
drive.stop()
drive.launch(settle=4)
home = False
for _ in range(15):                                   # 冷启动要几秒: 等到首页顶上的图标(说明)出现
    ds = descs()
    if '全部刷新' in ds and '设置' in ds:
        home = True
        break
    time.sleep(1)
ok(home, 'App 启动后到了首页(顶上有"全部刷新""设置"的图标)')
has = '查看位置' in descs()
for _ in range(6):                                    # 第一屏没有就往下滚一屏再找
    if has:
        break
    drive.sh('input', 'swipe', '540', '1700', '540', '700', '400')
    has = '查看位置' in descs()
ok(has, '首页有一张带"查看位置"图标的卡片(桩有坐标时才有)')
hit = [n for n in drive.nodes() if n[1] == '查看位置']
ok(bool(hit), '点了"查看位置"') if hit else print('   (没有可点的"查看位置", 后面的没有测)')
if hit:
    drive.sh('input', 'tap', str(hit[0][2]), str(hit[0][3]))
    ts = drive.wait_text('离线地图', 20)
    ok(any(t == '这个安装包里没有离线地图' for t in ts), '点"查看位置"之后没有闪退, 页面写明"这个安装包里没有离线地图"')
    ok(any('用地图App打开' in t for t in ts), '页面上有"用地图App打开"', [t for t in ts if '用地图App打开' in t][:1])
    print('   地图页面上的文字:', [t for t in ts if '现场记录' not in t][:6])
    print('   截图:', drive.shot('release_nomap_map'))
    drive.sh('input', 'keyevent', '4')
    back = False
    for _ in range(10):
        ds = descs()
        if '全部刷新' in ds and '设置' in ds:
            back = True
            break
        time.sleep(1)
    ok(back, '按返回键回到了首页')
print('FAILED_CASES %d' % bad)
sys.exit(1 if bad else 0)
