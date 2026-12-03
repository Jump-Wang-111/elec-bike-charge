"""从离线瓦片包里拼出地图图片, 并标出桩的位置, 用来核对坐标系。用法:
  python tiles.py <zoom> <lat> <lng> <半宽像素> <输出.png>
以 (lat, lng) 为中心, 取覆盖该范围的瓦片拼成图, 画十字标出中心点。"""
import os
import io, math, sqlite3, sys
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录(research/coordinates/ 的上三层)
DB = os.path.join(ROOT, 'android', 'app', 'src', 'main', 'assets', 'campus_v2.mbtiles')

def px(lat, lng, z):
    n = 256 * 2 ** z
    x = (lng + 180) / 360 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y

def render(z, lat, lng, half, out, marks=()):
    cx, cy = px(lat, lng, z)
    x0, y0 = int(cx - half), int(cy - half)
    x1, y1 = int(cx + half), int(cy + half)
    tx0, tx1 = x0 // 256, (x1 - 1) // 256
    ty0, ty1 = y0 // 256, (y1 - 1) // 256
    c = sqlite3.connect(DB)
    img = Image.new('RGB', (x1 - x0, y1 - y0), (250, 248, 244))
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            # 包里的 tile_row 是 TMS 编号(自南向北), 显示用的是 XYZ 编号(自北向南)
            row = (1 << z) - 1 - ty
            r = c.execute('select tile_data from tiles where zoom_level=? and tile_column=? and tile_row=?', (z, tx, row)).fetchone()
            if not r:
                continue
            t = Image.open(io.BytesIO(r[0])).convert('RGB')
            img.paste(t, (tx * 256 - x0, ty * 256 - y0))
    d = ImageDraw.Draw(img)
    for (mlat, mlng, color) in marks:
        mx, my = px(mlat, mlng, z)
        X, Y = mx - x0, my - y0
        d.line([(X - 6, Y), (X + 6, Y)], fill=color, width=2)
        d.line([(X, Y - 6), (X, Y + 6)], fill=color, width=2)
    img.save(out)
    print(out, img.size, 'centre pixel', round(cx - x0), round(cy - y0))

if __name__ == '__main__':
    z, lat, lng, half = int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
    render(z, lat, lng, half, sys.argv[5])
