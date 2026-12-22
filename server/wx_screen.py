#!/usr/bin/env python3
"""看一张微信窗口的截图, 判断它处在哪个界面, 给出该不该点、点哪里。给 wechat_keepalive.sh 用; 它自己不截屏、不点鼠标。

用法: python3 -I wx_screen.py <窗口的截图.png>
      截图是 ImageMagick 的 import 写出来的那种 PNG(8 位、不隔行; 颜色是 RGB、RGBA、灰度或者调色板都行), 画面正好是窗口那一块
标准输出一行(键=值, 空格分开; qx、qy、qs 是二维码那一块在窗口里的位置和大小, wechat_keepalive.sh 截二维码时用):
    state=button cx=<列> cy=<行> green=<绿色像素数> dark=<深色比例> qx=52 qy=62 qs=192   有一个绿色的大按钮: 该点, (cx, cy) 是它在窗口里的中心(像素)
    state=qr cx=0 cy=0 green=… dark=… qx=52 qy=62 qs=192                         二维码那一块里有足够多的深色像素: 要人扫码, 不能点
    state=plain cx=0 cy=0 green=… dark=… qx=52 qy=62 qs=192                        两者都不是: 不点
退出码: 0 看完了(三种 state 之一); 2 读不了这张图, 或者用法不对

判断的依据(2026-12-22 量的, 图是服务器上留下的两张真实截图):
    绿色像素: G >= 120, G - R >= 60, G - B >= 30
        登录界面(Enter Weixin 按钮):      6099 个, 占 175x37 的一块, 中心在窗口里的 (145, 307), 平均颜色 R2 G195 B118
        等待手机确认的界面(转圈 + Entering): 376 个, 分散在 96x19 的一块里, 平均颜色 R58 G207 B145
      所以"按钮"的要求是: 绿色像素不少于 1500 个, 并且其中至少有 25 行每行不少于 60 个绿色像素、至少有 80 列每列不少于 20 个
      (一整块实心的长方形才算, 不小于大约 80x25; 一行字、一个图标不算)。中心取这些像素的列、行的中位数, 不用外框的正中
    二维码: 窗口内从 (52, 62) 开始的 192x192 那一块(封禁那一次人工扫码时量过的位置)里, 灰度不到 90 的像素占的比例
        登录界面 0.003(是昵称那几个字), 等待确认界面 0.000; 二维码大约 0.4。比例不低于 0.20 就当成二维码
        **这一条没有在真的二维码界面上试过**(手里没有那种截图): 只对着按这个位置画出来的二维码验证过。
        认不出二维码也不要紧: 结果是 plain, 脚本同样不点、同样存图、同样不报告"已请求登录"
只用标准库(zlib、struct)。自检: selftest_wx_screen.py; 演练: tests/tools/rehearse_keepalive.py。
"""
import struct
import sys
import zlib

GREEN_MIN = 120          # G
GREEN_RED = 60           # G - R
GREEN_BLUE = 30          # G - B
BUTTON_PIXELS = 1500
BUTTON_ROWS, BUTTON_ROW_PIXELS = 25, 60
BUTTON_COLS, BUTTON_COL_PIXELS = 80, 20
QR_X, QR_Y, QR_SIZE = 52, 62, 192
QR_DARK = 90             # 灰度
QR_RATIO = 0.20


class BadImage(Exception):
    """读不了这张图: 消息就是原因"""


def read_png(path):
    """读一张 PNG。返回 (宽, 高, 取像素的函数 get(x, y) -> (r, g, b))"""
    with open(path, 'rb') as f:
        b = f.read()
    if b[:8] != b'\x89PNG\r\n\x1a\n':
        raise BadImage('不是 PNG 文件')
    pos, idat, plte, head = 8, [], None, None
    while pos + 12 <= len(b):
        ln, typ = struct.unpack('>I4s', b[pos:pos + 8])
        data = b[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b'IHDR':
            head = struct.unpack('>IIBBBBB', data)
        elif typ == b'PLTE':
            plte = data
        elif typ == b'IDAT':
            idat.append(data)
        elif typ == b'IEND':
            break
    if head is None or not idat:
        raise BadImage('PNG 里缺 IHDR 或者图像数据')
    w, h, depth, ctype, _, _, interlace = head
    if depth != 8 or interlace != 0 or ctype not in (0, 2, 3, 4, 6):
        raise BadImage('只认 8 位、不隔行的 PNG(这张是 %d 位, 颜色类型 %d, 隔行 %d)' % (depth, ctype, interlace))
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    stride = w * bpp
    try:
        raw = zlib.decompress(b''.join(idat))
    except zlib.error as e:
        raise BadImage('PNG 的图像数据解不开: %s' % e)
    if len(raw) < (stride + 1) * h:
        raise BadImage('PNG 的图像数据不完整')
    rows, prev, p = [], bytearray(stride), 0
    for _ in range(h):
        ft = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if ft == 1:                                     # Sub: 每个字节加上它左边同一个通道的值
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif ft == 2:                                   # Up: 加上上一行同一个位置的值
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif ft == 3:                                   # Average: 加上左邻和上邻的平均
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
        elif ft == 4:                                   # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(prev[i] - c), abs(a - c), abs(a + prev[i] - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else prev[i] if pb <= pc else c)) & 255
        elif ft != 0:
            raise BadImage('PNG 里的行的过滤方式不对(%d)' % ft)
        rows.append(line)
        prev = line

    def get(x, y):
        o = x * bpp
        if ctype == 2:
            t = rows[y]
            return t[o], t[o + 1], t[o + 2]
        if ctype == 6:
            t = rows[y]
            return t[o], t[o + 1], t[o + 2]
        if ctype == 3:
            i = rows[y][o] * 3
            return plte[i], plte[i + 1], plte[i + 2]
        v = rows[y][o]                                  # 灰度(带不带透明通道都一样)
        return v, v, v
    return w, h, get


def write_png(path, w, h, bpp, ctype, pixels, filt=0, plte=None):
    """写一张 PNG(8 位、不隔行)。pixels 是每一行的字节串组成的列表; filt 是行的过滤方式(0 到 4 的一个数, 或者给出每一行方式的列表);
    颜色类型 3 时 plte 是调色板(RGB 三字节一项, 最多 256 项)。
    只给自检和演练用: 过滤这一步和 read_png 里去掉过滤正好相反, 所以两边能互相核对"""
    def paeth(a, b, c):
        pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
        return a if pa <= pb and pa <= pc else b if pb <= pc else c

    raw, prev = bytearray(), bytes(w * bpp)
    for y in range(h):
        f = filt[y] if isinstance(filt, (list, tuple)) else filt
        line = pixels[y]
        out = bytearray()
        for i in range(w * bpp):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            v = line[i] if f == 0 else line[i] - a if f == 1 else line[i] - b if f == 2 else line[i] - ((a + b) >> 1) if f == 3 else line[i] - paeth(a, b, c)
            out.append(v & 255)
        raw.append(f)
        raw += out
        prev = line

    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    data = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, ctype, 0, 0, 0))
    if ctype == 3:
        data += chunk(b'PLTE', plte)
    with open(path, 'wb') as f:
        f.write(data + chunk(b'IDAT', zlib.compress(bytes(raw), 6)) + chunk(b'IEND', b''))


def analyze(w, h, get):
    """返回 (state, cx, cy, 绿色像素数, 二维码那一块里深色像素的比例)"""
    xs, ys = [], []
    row_n = [0] * h
    col_n = [0] * w
    for y in range(h):
        for x in range(w):
            r, g, b = get(x, y)
            if g >= GREEN_MIN and g - r >= GREEN_RED and g - b >= GREEN_BLUE:
                xs.append(x)
                ys.append(y)
                row_n[y] += 1
                col_n[x] += 1
    green = len(xs)
    if green >= BUTTON_PIXELS and sum(n >= BUTTON_ROW_PIXELS for n in row_n) >= BUTTON_ROWS \
            and sum(n >= BUTTON_COL_PIXELS for n in col_n) >= BUTTON_COLS:
        xs.sort()
        ys.sort()
        return 'button', xs[green // 2], ys[green // 2], green, 0.0
    x0, y0 = min(QR_X, w), min(QR_Y, h)
    x1, y1 = min(QR_X + QR_SIZE, w), min(QR_Y + QR_SIZE, h)
    area = max(1, (x1 - x0) * (y1 - y0))
    dark = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = get(x, y)
            if (r + g + b) // 3 < QR_DARK:
                dark += 1
    ratio = dark / area
    return ('qr' if ratio >= QR_RATIO else 'plain'), 0, 0, green, ratio


def main(argv):
    if len(argv) != 1:
        print(__doc__)
        return 2
    try:
        w, h, get = read_png(argv[0])
    except (OSError, BadImage, struct.error) as e:
        print('STOP: 读不了 %s: %s' % (argv[0], e), file=sys.stderr)
        return 2
    state, cx, cy, green, dark = analyze(w, h, get)
    print('state=%s cx=%d cy=%d green=%d dark=%.3f qx=%d qy=%d qs=%d' % (state, cx, cy, green, dark, QR_X, QR_Y, QR_SIZE))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
