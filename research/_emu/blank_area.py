"""临时检测脚本: 检测地图区域里有没有"缺失瓦片"(纯色方块)。
库对包里没有的瓦片会画一张纯色占位图(底色与网格线同色), 每块 672x672 像素(屏幕上的一张瓦片)。
做法: 地图区域切成 56 像素的小块, 小块内所有像素各通道极差 <= 1 记为"纯色", 求纯色小块组成的最大矩形。
边长 >= 560 像素(10 块)的纯色矩形判为缺失瓦片。用法: python -I blank_area.py shots/xxx.png ...
只统计地图区域(窗口 y 191..2134, 见 StationMapScreen 的布局)。"""
import sys
from PIL import Image

TOP, BOTTOM = 191, 2134
BLOCK = 56
MIN_BLOCKS = 10          # 560 像素


def analyse(path):
    im = Image.open(path).convert('RGB')
    W, _ = im.size
    px = im.load()
    nx, ny = W // BLOCK, (BOTTOM - TOP) // BLOCK
    flat = [[True] * nx for _ in range(ny)]
    for by in range(ny):
        for bx in range(nx):
            rmin = gmin = bmin = 255
            rmax = gmax = bmax = 0
            for y in range(TOP + by * BLOCK, TOP + (by + 1) * BLOCK, 2):
                for x in range(bx * BLOCK, (bx + 1) * BLOCK, 2):
                    r, g, b = px[x, y]
                    if r < rmin: rmin = r
                    if r > rmax: rmax = r
                    if g < gmin: gmin = g
                    if g > gmax: gmax = g
                    if b < bmin: bmin = b
                    if b > bmax: bmax = b
            flat[by][bx] = (rmax - rmin <= 1 and gmax - gmin <= 1 and bmax - bmin <= 1)
    # 最大全 True 矩形(直方图法)
    best = (0, 0, 0, 0, 0)      # 面积(块), 宽, 高, x, y
    heights = [0] * nx
    for by in range(ny):
        for bx in range(nx):
            heights[bx] = heights[bx] + 1 if flat[by][bx] else 0
        stack = []
        for bx in range(nx + 1):
            h = heights[bx] if bx < nx else 0
            start = bx
            while stack and stack[-1][1] >= h:
                s, sh = stack.pop()
                area = sh * (bx - s)
                if area > best[0]:
                    best = (area, bx - s, sh, s, by - sh + 1)
                start = s
            stack.append((start, h))
    return best


for path in sys.argv[1:]:
    area, bw, bh, bx, by = analyse(path)
    verdict = '缺失瓦片' if bw >= MIN_BLOCKS and bh >= MIN_BLOCKS else '无'
    print('%-40s 最大纯色矩形 %4dx%-4d 像素  位置 x=%d y=%d  -> %s' % (
        path.replace('\\', '/').split('/')[-1], bw * BLOCK, bh * BLOCK, bx * BLOCK, TOP + by * BLOCK, verdict))
