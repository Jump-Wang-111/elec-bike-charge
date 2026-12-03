"""测试用: 在模拟器上操作 App、读界面上的文字。给同一目录里的测试脚本 import(先 sys.path.insert 本目录), 也可以直接用:
  python -I tests/app/drive.py texts [部分文字]     列出屏幕上的文字(只列含"部分文字"的)
  python -I tests/app/drive.py tap "<文字>"         点文字完全等于它的控件
  python -I tests/app/drive.py tapdesc "<说明>"     点说明(content-desc)等于它的控件
  python -I tests/app/drive.py shot <名字>          截图到 tests/emulator/shots/
  python -I tests/app/drive.py launch | stop        启动 App | 强制停止 App
读一次界面要 1~2 秒。"""
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))   # tests/<子目录>/ 上三层是项目根目录
import android_sdk                          # noqa: E402
ADB = android_sdk.adb()                     # platform-tools 里的 adb, 位置从 android/local.properties 读
PKG = 'com.jumpwang.evcharge'
HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(os.path.dirname(HERE), 'emulator', 'shots')      # tests/emulator/shots/(不入库)


def sh(*args, timeout=60):
    r = subprocess.run([ADB, 'shell'] + list(args), capture_output=True, timeout=timeout)
    return (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def nodes():
    """屏幕上带文字或说明的控件: [(文字, 说明, 中心x, 中心y), ...]"""
    sh('uiautomator', 'dump', '/sdcard/ui.xml')
    root = ET.fromstring(sh('cat', '/sdcard/ui.xml'))
    out = []
    for n in root.iter('node'):
        text, desc = n.get('text') or '', n.get('content-desc') or ''
        m = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', n.get('bounds') or '')
        if not m or not (text or desc):
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        out.append((text, desc, (x1 + x2) // 2, (y1 + y2) // 2))
    return out


def texts():
    return [t for t, d, x, y in nodes() if t]


def tap(text):
    """点文字完全等于 text 的控件。点到了返回 True"""
    hit = [n for n in nodes() if n[0] == text]
    if not hit:
        return False
    sh('input', 'tap', str(hit[0][2]), str(hit[0][3]))
    return True


def tap_part(part):
    """点第一个文字里含有 part 的控件(文字一直在变的提示条用它)。点到了返回点中的文字, 否则 None"""
    hit = [n for n in nodes() if part in n[0]]
    if not hit:
        return None
    sh('input', 'tap', str(hit[0][2]), str(hit[0][3]))
    return hit[0][0]


def tapdesc(desc):
    hit = [n for n in nodes() if n[1] == desc]
    if not hit:
        return False
    sh('input', 'tap', str(hit[0][2]), str(hit[0][3]))
    return True


def wait(pred, timeout=20.0):
    """反复读界面, 直到 pred(文字列表) 为真。返回那一时刻的文字列表; 超时返回 []"""
    end = time.time() + timeout
    while True:
        ts = texts()
        if pred(ts):
            return ts
        if time.time() > end:
            return []
        time.sleep(0.3)


def wait_text(part, timeout=20.0):
    return wait(lambda ts: any(part in t for t in ts), timeout)


def shot(name):
    """截图。存全尺寸的 <名字>.png 和宽 540 的 <名字>_s.png(看图用), 返回后者"""
    os.makedirs(SHOTS, exist_ok=True)
    data = subprocess.run([ADB, 'exec-out', 'screencap', '-p'], capture_output=True, timeout=60).stdout
    full = os.path.join(SHOTS, name + '.png')
    open(full, 'wb').write(data)
    from PIL import Image
    im = Image.open(full)
    im.resize((540, im.size[1] * 540 // im.size[0]), Image.LANCZOS).save(os.path.join(SHOTS, name + '_s.png'))
    return os.path.join(SHOTS, name + '_s.png').replace(os.sep, '/')


def launch(settle=5.0):
    sh('am', 'start', '-n', PKG + '/.MainActivity')
    time.sleep(settle)


def stop():
    sh('am', 'force-stop', PKG)


def version():
    return sh('dumpsys', 'package', PKG, '|', 'grep', '-E', '"versionCode|versionName"', '|', 'head', '-2').replace('\n', ' | ')


def cache_files():
    return sh('run-as', PKG, 'ls', '-la', 'cache/updates').replace('\n', ' | ')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == 'texts':
        for t in texts():
            if len(a) < 2 or a[1] in t:
                print(t)
    elif cmd == 'tap':
        print('tapped' if tap(a[0]) else 'NOT FOUND: %r' % a[0])
    elif cmd == 'tapdesc':
        print('tapped' if tapdesc(a[0]) else 'NOT FOUND: %r' % a[0])
    elif cmd == 'shot':
        print(shot(a[0]))
    elif cmd == 'launch':
        launch()
    elif cmd == 'stop':
        stop()
        print('stopped')
    else:
        print(__doc__)


if __name__ == '__main__':
    main()
