"""从离线瓦片包里拼出地图图片, 用来核对桩的位置。用法:
  python -I pos_map.py <zoom> <纬度 GCJ-02> <经度 GCJ-02> <半宽像素> <输出.png> [--piles] [--osm <osm.json>]
--piles 把预置名单里的桩按平台坐标画成红点并编号(按纬度从南到北 1..52); --osm 把 OpenStreetMap 里有名字的建筑轮廓画成蓝线并写名字。
也可以 import: page(z, lat, lng, half) 返回 (图片, 换算函数 px(纬度, 经度) -> (x, y))。"""
import io, json, math, os, sqlite3, sys
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
DB = os.path.join(ROOT, 'android', 'app', 'src', 'main', 'assets', 'campus_v2.mbtiles')
FONT = 'C:/Windows/Fonts/msyh.ttc'


def px(lat, lng, z):
    n = 256 * 2 ** z
    return (lng + 180) / 360 * n, (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n


def page(z, lat, lng, half):
    """拼一张以 (lat, lng) 为中心、宽高 2*half 像素的图。返回 (图片对象, 换算函数)。"""
    cx, cy = px(lat, lng, z)
    x0, y0 = int(cx - half), int(cy - half)
    x1, y1 = x0 + 2 * half, y0 + 2 * half
    c = sqlite3.connect(DB)
    img = Image.new('RGB', (x1 - x0, y1 - y0), (250, 248, 244))
    for tx in range(x0 // 256, (x1 - 1) // 256 + 1):
        for ty in range(y0 // 256, (y1 - 1) // 256 + 1):
            # 包里的 tile_row 是 TMS 编号(自南向北), 显示用的是 XYZ 编号(自北向南)
            row = (1 << z) - 1 - ty
            r = c.execute('select tile_data from tiles where zoom_level=? and tile_column=? and tile_row=?', (z, tx, row)).fetchone()
            if r:
                img.paste(Image.open(io.BytesIO(r[0])).convert('RGB'), (tx * 256 - x0, ty * 256 - y0))
    c.close()
    return img, (lambda a, b: (px(a, b, z)[0] - x0, px(a, b, z)[1] - y0))


def font(size):
    return ImageFont.truetype(FONT, size)


if __name__ == '__main__':
    z, lat, lng, half = int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
    img, at = page(z, lat, lng, half)
    d = ImageDraw.Draw(img)
    if '--osm' in sys.argv:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from osm_campus import wgs2gcj, rings
        data = json.load(open(sys.argv[sys.argv.index('--osm') + 1], encoding='utf-8'))
        for e in data['elements']:
            t = e.get('tags', {})
            rs = rings(e)
            if not rs or not t.get('name') or t.get('highway') or t.get('railway') or t.get('route'):
                continue
            pts = [wgs2gcj(p[0], p[1]) for r in rs for p in r]
            if max(abs(p[0]-lat) for p in pts) > 0.01 or max(abs(p[1]-lng) for p in pts) > 0.014:
                continue
            for r in rs:
                xy = [at(*wgs2gcj(p[0], p[1])) for p in r]
                d.line(xy, fill=(0, 90, 220), width=2)
            clat = sum(p[0] for p in pts)/len(pts)
            clng = sum(p[1] for p in pts)/len(pts)
            x, y = at(clat, clng)
            d.text((x, y), t['name'], fill=(0, 60, 190), font=font(15), anchor='mm')
    if '--piles' in sys.argv:
        with open(os.path.join(ROOT, 'android', 'app', 'src', 'main', 'assets', 'school_piles.json'), encoding='utf-8') as f:
            piles = sorted(json.load(f), key=lambda p: (p['lat'], p['lng']))
        for i, p in enumerate(piles, 1):
            x, y = at(p['lat'], p['lng'])
            d.ellipse([x-5, y-5, x+5, y+5], fill=(220, 30, 30), outline=(255, 255, 255))
            d.text((x+7, y-1), str(i), fill=(200, 0, 0), font=font(16), anchor='lm', stroke_width=2, stroke_fill=(255, 255, 255))
    out = sys.argv[5]
    img.save(out)
    print(out, img.size)
