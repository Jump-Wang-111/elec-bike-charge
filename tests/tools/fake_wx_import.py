#!/usr/bin/env python3
"""演练 server/wechat_keepalive.sh 时替身 import(截屏)用的: 按"屏幕的样子"的描述, 画出被截的那一块, 写成 PNG。
它不读真的屏幕。脚本截整块窗口、只截二维码那一块, 两种截法都由它按给出的"宽x高+X+Y"裁出来。

屏幕的样子是工作目录下的 screen_<n>.json(n 是到这时为止点过几下: 点一下, 界面就该换成下一张), 两种写法:
  {"rects": [[x0, y0, x1, y1, r, g, b], ...], "qr": [x0, y0, x1, y1], "ring": [cx, cy, 半径, r, g, b], "text": [x0, y0, x1, y1, r, g, b]}
      在整块屏幕的坐标上画: 底色是白的; rects 是几个实心的长方形; qr 是在那一块里画满 6 个像素一格、大约一半是深色的格子(像二维码);
      ring 是一个圆环; text 是一块里大约四成像素有颜色的"一行字"。这些都是照 2026-12-22 量过的真实截图的样子造的
  {"image": "<一张 1280x800 的整屏截图的路径>"}
      从这张图里裁(拿服务器上留下的真实截图演练时用)
用法(由放在 PATH 最前面的替身脚本调用):
  python3 -I fake_wx_import.py <工作目录> -window root -crop <宽>x<高>+<X>+<Y> +repage <输出文件>
退出码: 0 写好了; 1 参数不对, 或者屏幕的样子读不了; 工作目录里有 import_fails 这个文件时以 2 退出、不写文件(演练"截图不成功")
只用到标准库和同仓库的 server/wx_screen.py。
"""
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), 'server'))
import wx_screen  # noqa: E402


def lcg(seed):
    s = seed
    while True:
        s = (s * 1103515245 + 12345) & 0x7fffffff
        yield (s >> 16) & 255


def render(spec, x0, y0, w, h):
    """按描述画出屏幕上从 (x0, y0) 开始的 w x h 那一块。返回每一行的字节串(RGB)"""
    if 'image' in spec:
        iw, ih, get = wx_screen.read_png(spec['image'])
        return [bytes(c for x in range(x0, x0 + w) for c in get(x, y)) for y in range(y0, y0 + h)]
    dark = set()
    if 'qr' in spec:
        qx0, qy0, qx1, qy1 = spec['qr']
        rnd = lcg(11)
        for my in range(qy0, qy1, 6):                       # 格子从这一块的左上角开始排, 不是按屏幕上 6 的倍数对齐
            for mx in range(qx0, qx1, 6):
                if next(rnd) < 128:
                    dark.add((mx, my))
    rnd_text = None
    rows = []
    for y in range(y0, y0 + h):
        row = bytearray()
        for x in range(x0, x0 + w):
            color = (255, 255, 255)
            for r in spec.get('rects', []):
                if r[0] <= x < r[2] and r[1] <= y < r[3]:
                    color = tuple(r[4:7])
            if 'qr' in spec and spec['qr'][0] <= x < spec['qr'][2] and spec['qr'][1] <= y < spec['qr'][3]:
                qx0, qy0 = spec['qr'][0], spec['qr'][1]
                if (qx0 + (x - qx0) // 6 * 6, qy0 + (y - qy0) // 6 * 6) in dark:
                    color = (10, 10, 10)
            t = spec.get('text')
            if t and t[0] <= x < t[2] and t[1] <= y < t[3]:
                if rnd_text is None:
                    rnd_text = lcg(7)
                if next(rnd_text) < 102:
                    color = tuple(t[4:7])
            g = spec.get('ring')
            if g:
                d2 = (x - g[0]) ** 2 + (y - g[1]) ** 2
                if g[2] * g[2] - g[2] <= d2 <= g[2] * g[2] + g[2]:
                    color = tuple(g[3:6])
            row += bytes(color)
        rows.append(bytes(row))
    return rows


def main(work, argv):
    if '-crop' not in argv or argv.index('-crop') + 2 >= len(argv) or argv[-2] != '+repage':
        print('用法不对: %s' % argv, file=sys.stderr)
        return 1
    geom, out = argv[argv.index('-crop') + 1], argv[-1]
    try:
        w_s, x_s, y_s = geom.split('+')
        w, h = (int(v) for v in w_s.split('x'))
        x, y = int(x_s), int(y_s)
        clicks = os.path.join(work, 'clicks.log')
        n = 0                                               # 到这时为止点过几下(没点过就没有这个记录)
        if os.path.exists(clicks):
            with open(clicks, encoding='utf-8') as f:
                n = sum(1 for line in f if line.strip())
        with open(os.path.join(work, 'screen_%d.json' % n), encoding='utf-8') as f:
            spec = json.load(f)
        rows = render(spec, x, y, w, h)
    except (ValueError, OSError, KeyError, IndexError, wx_screen.BadImage) as e:
        print('替身 import 画不出来: %s %s' % (type(e).__name__, e), file=sys.stderr)
        return 1
    if os.path.exists(os.path.join(work, 'import_fails')):
        return 2                                            # 演练"截图不成功"
    wx_screen.write_png(out, w, h, 3, 2, rows, [i % 5 for i in range(h)])   # 每一行换一种过滤方式: 让脚本里的解码把五种都走到
    return 0


if __name__ == '__main__':
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2:]))
