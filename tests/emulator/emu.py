"""操作安卓模拟器(验证 App 界面用)。用 SDK 里的 adb。

用法:
  python -I emu.py shot <名字>          截图 -> shots/<名字>.png (全尺寸) 和 shots/<名字>_s.png (宽540的缩略图)
  python -I emu.py dump                 列出屏幕上带文字或说明的控件及其位置
  python -I emu.py taptext <文字>       点击第一个文字完全等于<文字>的控件
  python -I emu.py tapdesc <说明>       点击第一个说明(content-desc)等于<说明>的控件
  python -I emu.py tap <x> <y>          点击坐标(像素)
  python -I emu.py text <文本>          输入文本
  python -I emu.py key <键名>           按键, 如 BACK
  python -I emu.py swipe <x1> <y1> <x2> <y2> <毫秒>
  python -I emu.py drag <x1> <y1> <x2> <y2>   慢慢拖动(按下-分段移动-停一下-抬起), 没有甩动惯性, 适合逐屏看列表
"""
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))   # tests/<子目录>/ 上三层是项目根目录
import android_sdk                          # noqa: E402
ADB = android_sdk.adb()                     # platform-tools 里的 adb, 位置从 android/local.properties 读
HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, 'shots')


def adb(*args, binary=False, timeout=60):
    r = subprocess.run([ADB] + list(args), capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError('adb %s -> %s' % (' '.join(args[:2]), r.stderr.decode('utf-8', 'replace')[:200]))
    return r.stdout if binary else r.stdout.decode('utf-8', 'replace')


def nodes():
    adb('shell', 'uiautomator', 'dump', '/sdcard/ui.xml')
    root = ET.fromstring(adb('shell', 'cat', '/sdcard/ui.xml'))
    out = []
    for n in root.iter('node'):
        text, desc = n.get('text') or '', n.get('content-desc') or ''
        m = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', n.get('bounds') or '')
        if not m or not (text or desc):
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        out.append((text, desc, (x1 + x2) // 2, (y1 + y2) // 2))
    return out


def shot(name):
    os.makedirs(SHOTS, exist_ok=True)
    data = adb('exec-out', 'screencap', '-p', binary=True)
    full = os.path.join(SHOTS, name + '.png')
    open(full, 'wb').write(data)
    from PIL import Image
    im = Image.open(full)
    small = im.resize((540, im.size[1] * 540 // im.size[0]), Image.LANCZOS)
    path = os.path.join(SHOTS, name + '_s.png')
    small.save(path)
    print('%s  %dx%d' % (path.replace('\\', '/'), im.size[0], im.size[1]))


def main():
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == 'shot':
        shot(a[0])
    elif cmd == 'dump':
        for text, desc, x, y in nodes():
            print('(%4d,%4d)  %s%s' % (x, y, ('text=%r ' % text) if text else '', ('desc=%r' % desc) if desc else ''))
    elif cmd in ('taptext', 'tapdesc'):
        idx, want = (0 if cmd == 'taptext' else 1), a[0]
        hit = [n for n in nodes() if n[idx] == want]
        if not hit:
            print('NOT FOUND: %r' % want)
            sys.exit(1)
        adb('shell', 'input', 'tap', str(hit[0][2]), str(hit[0][3]))
        print('tapped %r at (%d,%d)' % (want, hit[0][2], hit[0][3]))
    elif cmd == 'tap':
        adb('shell', 'input', 'tap', a[0], a[1])
    elif cmd == 'text':
        adb('shell', 'input', 'text', a[0])
    elif cmd == 'key':
        adb('shell', 'input', 'keyevent', 'KEYCODE_' + a[0])
    elif cmd == 'swipe':
        adb('shell', 'input', 'swipe', *a)
    elif cmd == 'drag':
        x1, y1, x2, y2 = map(int, a[:4])
        adb('shell', 'input', 'motionevent', 'DOWN', str(x1), str(y1))
        steps = max(2, abs(y2 - y1) // 40 + abs(x2 - x1) // 40)
        for i in range(1, steps + 1):
            x, y = x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps
            adb('shell', 'input', 'motionevent', 'MOVE', str(x), str(y))
        time.sleep(0.4)
        adb('shell', 'input', 'motionevent', 'UP', str(x2), str(y2))
    else:
        print(__doc__)


main()
