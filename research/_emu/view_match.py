"""临时测量脚本: 判断截图里显示的是离线包里的哪一块地图, 并算出画面四边的经纬度。
用法: python -I view_match.py shots/xxx.png <缩放级别 15-18>
做法: 把截图的地图区域(窗口 y 191..2134)缩小回瓦片原始尺寸(256px/张), 在该级别瓦片包拼成的整幅图里
用归一化互相关(FFT)找最匹配的位置。屏幕上一张瓦片是 672 像素, 所以缩放比是 256/672。
输出: 匹配得分(1=完全一致, 低于约 0.6 说明画面不是这一级的瓦片)、画面四边的经纬度、
      画面是否完全落在该级别的瓦片覆盖范围内。"""
import math
import sqlite3
import sys
import numpy as np
from PIL import Image

TOP, BOTTOM = 191, 2134
SCALE = 256 / 672
MBTILES = r'F:\project\elec-bike-charge\android\app\src\main\assets\campus_v2.mbtiles'


def lng_of(x, z):
    return x / 2 ** z * 360 - 180


def lat_of_y(y, z):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / 2 ** z))))


def gray(a):
    return a.astype(np.float64).mean(axis=2) if a.ndim == 3 else a.astype(np.float64)


def ncc(image, template):
    """返回 image 中每个位置与 template 的归一化互相关(有效区域), 以及其左上角坐标偏移"""
    ih, iw = image.shape
    th, tw = template.shape
    t = template - template.mean()
    tnorm = np.sqrt((t * t).sum())
    shape = (ih + th - 1, iw + tw - 1)
    fi = np.fft.rfft2(image, shape)
    ft = np.fft.rfft2(t[::-1, ::-1], shape)
    corr = np.fft.irfft2(fi * ft, shape)[th - 1:ih, tw - 1:iw]
    # 局部均值与标准差(积分图)
    ones = np.ones_like(image)
    ii = np.pad(image.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    ii2 = np.pad((image * image).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    s = ii[th:, tw:] - ii[:-th, tw:] - ii[th:, :-tw] + ii[:-th, :-tw]
    s2 = ii2[th:, tw:] - ii2[:-th, tw:] - ii2[th:, :-tw] + ii2[:-th, :-tw]
    n = th * tw
    var = s2 - s * s / n
    var[var < 1e-6] = np.inf
    return corr / (np.sqrt(var) * tnorm)


def main():
    path, z = sys.argv[1], int(sys.argv[2])
    shot = Image.open(path).convert('RGB')
    W = shot.size[0]
    view = shot.crop((0, TOP, W, BOTTOM))
    tw, th = round(W * SCALE), round((BOTTOM - TOP) * SCALE)
    tpl = gray(np.asarray(view.resize((tw, th), Image.LANCZOS)))

    db = sqlite3.connect(MBTILES)
    x0, x1, ry0, ry1 = db.execute(
        'select min(tile_column), max(tile_column), min(tile_row), max(tile_row) from tiles where zoom_level=?', (z,)).fetchone()
    y0, y1 = 2 ** z - 1 - ry1, 2 ** z - 1 - ry0
    mosaic = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256, 3), dtype=np.float64)
    for x, ry, data in db.execute('select tile_column, tile_row, tile_data from tiles where zoom_level=?', (z,)):
        y = 2 ** z - 1 - ry
        tile = np.asarray(Image.open(__import__('io').BytesIO(data)).convert('RGB'), dtype=np.float64)
        mosaic[(y - y0) * 256:(y - y0 + 1) * 256, (x - x0) * 256:(x - x0 + 1) * 256] = tile
    img = gray(mosaic)

    # 先在 1/4 尺寸上粗搜, 再在原尺寸上细化
    k = 4
    coarse = ncc(img[::k, ::k], tpl[::k, ::k])
    cy, cx = np.unravel_index(np.argmax(coarse), coarse.shape)
    best = (-2.0, 0, 0)
    for oy in range(max(0, cy * k - 6), min(img.shape[0] - th, cy * k + 6) + 1):
        for ox in range(max(0, cx * k - 6), min(img.shape[1] - tw, cx * k + 6) + 1):
            win = img[oy:oy + th, ox:ox + tw]
            w = win - win.mean()
            den = np.sqrt((w * w).sum()) * np.sqrt(((tpl - tpl.mean()) ** 2).sum())
            score = float((w * (tpl - tpl.mean())).sum() / den)
            if score > best[0]:
                best = (score, ox, oy)
    score, ox, oy = best
    # 细化可能撞到粗搜范围边界: 若最好的位置贴着拼图边缘, 说明匹配不可靠
    gx0, gy0 = x0 * 256 + ox, y0 * 256 + oy          # 画面左上角在该级别全球瓦片像素坐标
    gx1, gy1 = gx0 + tw, gy0 + th
    n = 2 ** z * 256
    west, east = lng_of(gx0 / 256, z), lng_of(gx1 / 256, z)
    north, south = lat_of_y(gy0 / 256, z), lat_of_y(gy1 / 256, z)
    cov = (lng_of(x0, z), lng_of(x1 + 1, z), lat_of_y(y1 + 1, z), lat_of_y(y0, z))
    inside = west >= cov[0] and east <= cov[1] and south >= cov[2] and north <= cov[3]
    print('%s  z=%d  匹配得分 %.3f' % (path.replace('\\', '/').split('/')[-1], z, score))
    print('  画面范围  西 %.5f  东 %.5f  南 %.5f  北 %.5f' % (west, east, south, north))
    print('  瓦片覆盖  西 %.5f  东 %.5f  南 %.5f  北 %.5f  -> 画面%s在覆盖范围内' % (cov + ('完全' if inside else '未完全',)))


main()
