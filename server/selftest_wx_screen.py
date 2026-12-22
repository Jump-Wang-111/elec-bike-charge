#!/usr/bin/env python3
"""wx_screen.py 的自检(不联网, 不截屏, 不点鼠标, 只在临时目录里写几张造出来的图)。

1. 读 PNG: 五种颜色类型 × 行的五种过滤方式(再加"每行换一种"), 拿 write_png 写出来的图读回来, 逐个像素比
2. 读不了的图要明说: 不是 PNG、数据不完整、16 位、隔行
3. 判断界面: 按 wx_screen.py 说明里量过的数字造图 —— 登录界面(绿色大按钮)、提示框的 OK(窄一些的按钮)、等待手机确认(转圈加一行字)、
   二维码、全白、绿色但不是实心长方形、两个离得远的绿色小图标
4. 当命令运行时的输出和退出码
用法(在项目根目录): python3 -I server/selftest_wx_screen.py        CI 也跑
退出码: 0 全部通过; 1 有没通过的
真实截图(登录界面、等待确认界面各一张)不在这份自检里: 图上有帐号的昵称, 不入库。2026-12-22 手工拿它们跑过, 见契约文档第二章。
"""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wx_screen  # noqa: E402

bad = 0
TMP = tempfile.mkdtemp(prefix='evcharge_selftest_wx_')
atexit.register(shutil.rmtree, TMP, True)        # 中途抛异常而退出时也删掉临时目录(CI 会检查 /tmp 里有没有留下东西)
GREEN = (2, 195, 118)


def check(ok, name, detail=""):
    global bad
    bad += not ok
    print(("PASS" if ok else "FAIL"), name.ljust(52), detail if not ok else "")


def lcg(seed):
    s = seed
    while True:
        s = (s * 1103515245 + 12345) & 0x7fffffff
        yield (s >> 16) & 255


# ---------- 1. 读 PNG ----------
W, H = 37, 23
for ctype, bpp in ((0, 1), (2, 3), (3, 1), (4, 2), (6, 4)):
    rnd = lcg(ctype + 1)
    rows = [bytes(next(rnd) for _ in range(W * bpp)) for _ in range(H)]
    plte = bytes(next(lcg(99)) for _ in range(256 * 3)) if ctype == 3 else None
    for filt in (0, 1, 2, 3, 4, 'mixed'):
        p = os.path.join(TMP, 't_%d_%s.png' % (ctype, filt))
        wx_screen.write_png(p, W, H, bpp, ctype, rows, [y % 5 for y in range(H)] if filt == 'mixed' else filt, plte)
        w, h, get = wx_screen.read_png(p)
        wrong = 0
        for y in range(H):
            for x in range(W):
                o = x * bpp
                if ctype in (2, 6):
                    want = (rows[y][o], rows[y][o + 1], rows[y][o + 2])
                elif ctype == 3:
                    i = rows[y][o] * 3
                    want = (plte[i], plte[i + 1], plte[i + 2])
                else:
                    want = (rows[y][o],) * 3
                wrong += get(x, y) != want
        check(w == W and h == H and wrong == 0, '1 读 PNG: 颜色类型 %d, 行的过滤方式 %s' % (ctype, filt), '%d 个像素不对' % wrong)

# ---------- 2. 读不了的图要明说 ----------
p = os.path.join(TMP, 'bad.png')
good = os.path.join(TMP, 'good.png')
wx_screen.write_png(good, 4, 4, 3, 2, [bytes(12)] * 4)
raw = open(good, 'rb').read()
cut = raw.index(b'IDAT') + 8 + 3                    # 截在图像数据的中间(只截掉文件末尾的话, 图像数据一点不少, 本来就该读得出来)
for name, data in (('不是 PNG', b'hello world' * 3), ('数据不完整', raw[:cut]), ('空的文件', b'')):
    open(p, 'wb').write(data)
    try:
        wx_screen.read_png(p)
        ok, why = False, '没有报错'
    except wx_screen.BadImage as e:
        ok, why = True, ''
    check(ok, '2 读不了: ' + name, why)
for name, pos, val in (('16 位', 24, 16), ('隔行', 28, 1)):
    data = bytearray(raw)
    data[pos] = val
    open(p, 'wb').write(data)
    try:
        wx_screen.read_png(p)
        ok = False
    except wx_screen.BadImage:
        ok = True
    check(ok, '2 读不了: ' + name)

# ---------- 3. 判断界面 ----------
WW, WH = 292, 396


def canvas(w=WW, h=WH):
    return [[(255, 255, 255)] * w for _ in range(h)]


def rect(img, x0, y0, x1, y1, color):          # [x0, x1) × [y0, y1)
    for y in range(y0, y1):
        for x in range(x0, x1):
            img[y][x] = color


def ring(img, cx, cy, r, color):
    for y in range(cy - r - 1, cy + r + 2):
        for x in range(cx - r - 1, cx + r + 2):
            d2 = (x - cx) ** 2 + (y - cy) ** 2
            if r * r - r <= d2 <= r * r + r:
                img[y][x] = color


def state_of(img, filt=0):
    p = os.path.join(TMP, 'win.png')
    wx_screen.write_png(p, len(img[0]), len(img), 3, 2, [bytes(c for px in row for c in px) for row in img], filt)
    t0 = time.time()
    w, h, get = wx_screen.read_png(p)
    out = wx_screen.analyze(w, h, get)
    return out + (time.time() - t0,)


login = canvas()
rect(login, 104, 76, 188, 160, (224, 224, 224))                  # 灰色头像占位
rect(login, 126, 194, 166, 208, (34, 34, 34))                    # 昵称(几个深色的字)
rect(login, 58, 289, 233, 326, GREEN)                            # Enter Weixin: 175x37, 中心 (145, 307)
rect(login, 60, 353, 128, 367, (90, 110, 140))
rect(login, 200, 353, 264, 367, (90, 110, 140))
st, cx, cy, green, dark, secs = state_of(login)
check(st == 'button' and (cx, cy) == (145, 307) and green == 175 * 37, '3 登录界面: 绿色大按钮, 中心 (145, 307)', '%s %s %s %s' % (st, cx, cy, green))
check(secs < 5, '3 读一张 292x396 的图用的时间不到 5 秒', '%.1f 秒' % secs)

textonly = canvas()                                               # 登录界面的样子但没有按钮: 昵称那几个字落在二维码那一块里
rect(textonly, 104, 76, 188, 160, (224, 224, 224))
rect(textonly, 126, 194, 166, 208, (34, 34, 34))
st, cx, cy, green, dark, secs = state_of(textonly)
check(st == 'plain' and 0 < dark < 0.02, '3 二维码那一块里有几个深色的字(昵称): 深色的占比很小, 不当成二维码', '%s dark=%.3f' % (st, dark))

st, cx, cy, green, dark, secs = state_of(login, [y % 5 for y in range(WH)])
check(st == 'button' and (cx, cy) == (145, 307), '3 同一张图, 每一行换一种过滤方式', '%s %s %s' % (st, cx, cy))

narrow = canvas()
rect(narrow, 100, 245, 190, 275, GREEN)                          # 90x30 的 OK, 中心 (145, 260)
st, cx, cy, green, dark, secs = state_of(narrow)
check(st == 'button' and (cx, cy) == (145, 260), '3 提示框的 OK: 窄一些的按钮, 中心 (145, 260)', '%s %s %s' % (st, cx, cy))

darker = canvas()
rect(darker, 58, 289, 233, 326, (5, 160, 80))                    # 按下去时的深一点的绿
st, cx, cy, green, dark, secs = state_of(darker)
check(st == 'button', '3 颜色深一点的绿按钮也算', st)

pending = canvas()
rect(pending, 104, 76, 188, 160, (224, 224, 224))
ring(pending, 104, 195, 8, (58, 207, 145))
rnd = lcg(7)
for y in range(188, 203):                                        # Entering: 一行字, 大约四成的像素是绿的
    for x in range(120, 194):
        if next(rnd) < 102:
            pending[y][x] = (58, 207, 145)
st, cx, cy, green, dark, secs = state_of(pending)
check(st == 'plain' and 150 < green < 900 and dark < 0.001, '3 等待手机确认: 转圈加一行字, 不算按钮', '%s green=%d dark=%.3f' % (st, green, dark))

qr = canvas()
rect(qr, 104, 170, 188, 230, (224, 224, 224))
rnd = lcg(11)
for my in range(62, 254, 6):                                     # 二维码: 6 个像素一格, 大约一半是深色
    for mx in range(52, 244, 6):
        if next(rnd) < 128:
            rect(qr, mx, my, min(mx + 6, 244), min(my + 6, 254), (10, 10, 10))
st, cx, cy, green, dark, secs = state_of(qr)
check(st == 'qr' and 0.3 < dark < 0.7, '3 二维码界面: 那一块里深色占一半左右', '%s dark=%.3f' % (st, dark))
rect(qr, 58, 289, 233, 326, GREEN)                               # 二维码和按钮同时出现: 按钮优先(能点就点)
st, cx, cy, green, dark, secs = state_of(qr)
check(st == 'button', '3 二维码和按钮同时出现时, 先认按钮', st)

st, cx, cy, green, dark, secs = state_of(canvas())
check(st == 'plain' and green == 0 and dark == 0.0, '3 全白的窗口: 认不出, 不点', '%s %s %s' % (st, green, dark))

sparse = canvas()
for y in range(289, 326):                                        # 绿色, 但一格绿一格白(不是实心长方形)
    for x in range(58, 233):
        if (x // 2 + y // 2) % 2 == 0:
            sparse[y][x] = GREEN
st, cx, cy, green, dark, secs = state_of(sparse)
check(st == 'plain', '3 绿色但不是实心长方形: 不算按钮', '%s green=%d' % (st, green))

icons = canvas()
rect(icons, 20, 40, 70, 90, GREEN)
rect(icons, 220, 300, 270, 350, GREEN)
st, cx, cy, green, dark, secs = state_of(icons)
check(st == 'plain', '3 两个离得远的绿色方块(各 50x50): 不算按钮', '%s green=%d' % (st, green))

# ---------- 4. 当命令运行 ----------
p = os.path.join(TMP, 'cli.png')
wx_screen.write_png(p, WW, WH, 3, 2, [bytes(c for px in row for c in px) for row in login])
r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'wx_screen.py'), p], capture_output=True)
out = r.stdout.decode('utf-8', 'replace').strip()
check(r.returncode == 0 and out.startswith('state=button cx=145 cy=307 green=6475 dark='), '4 当命令运行: 输出一行 键=值', '%d %r' % (r.returncode, out[:90]))
r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'wx_screen.py'), os.path.join(TMP, 'no_such.png')], capture_output=True)
check(r.returncode == 2 and r.stdout == b'' and b'STOP' in r.stderr, '4 当命令运行: 读不了的图 -> 退出码 2, 标准输出是空的', '%d %r' % (r.returncode, r.stdout[:60]))
r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'wx_screen.py')], capture_output=True)
check(r.returncode == 2, '4 当命令运行: 不给参数 -> 退出码 2')

print('\nFAILED_CASES %d' % bad)
sys.exit(1 if bad else 0)
