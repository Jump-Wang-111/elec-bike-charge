"""独立计算"按距离排序"应有的结果, 用来和 App 显示的比对。
换算用第三方实现 coord_convert, 不用 App 的公式; 距离同时给出 App 用的球面公式和椭球面精确值。
用法: python -I expect.py <纬度 WGS-84> <经度 WGS-84> [home|school]"""
import os
import json, math, sys
# 换算用第三方实现 coord_convert, 解压在本目录的 pylib 里。没有的话重新下载:
#   pip download --no-deps --dest pylib coord-convert eviltransform geographiclib
#   再从下载的包里解压出 cc、geo 两个目录
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pylib', 'cc'))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pylib', 'geo'))
import coord_convert.transform as CC
from geographiclib.geodesic import Geodesic
R = 6371008.8
lat, lng, which = float(sys.argv[1]), float(sys.argv[2]), (sys.argv[3] if len(sys.argv) > 3 else 'school')
g = CC.wgs2gcj(lng, lat)                       # (经度, 纬度)
print('换算成 GCJ-02: 纬度 %.6f 经度 %.6f (偏移 纬度 %+.6f 经度 %+.6f)' % (g[1], g[0], g[1]-lat, g[0]-lng))
def hav(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2-p1)/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(math.radians(b[1]-a[1])/2)**2
    return 2*R*math.asin(math.sqrt(h))
def fmt(m):
    return '%d 米' % round(m) if m < 1000 else '%.1f 公里' % (m/1000)
piles = json.load(open(os.path.join(ROOT, 'android', 'app', 'src', 'main', 'assets', 'school_piles.json'), encoding='utf-8'))
HOME = [('理工大学研究生2号公寓楼北侧西部设备二', 39.955753, 116.30991),
        ('理工大学求是楼南侧', 39.959774, 116.31928),
        ('理工大学光电院教学楼北侧', None, None),
        ('理工大学信息科学实验楼南侧', 39.955513, 116.318756)]
rows = HOME if which == 'home' else [(e['name'], e['lat'], e['lng']) for e in piles]
out = []
for name, plat, plng in rows:
    if plat is None:
        out.append((float('inf'), name, None, None))
    else:
        h = hav((g[1], g[0]), (plat, plng))
        x = Geodesic.WGS84.Inverse(g[1], g[0], plat, plng)['s12']
        out.append((h, name, h, x))
out.sort(key=lambda r: (r[0], r[1]))
for i, (h, name, _, x) in enumerate(out):
    print('%2d. %-10s %-34s %s%s' % (i+1, fmt(h) if h != float('inf') else '(没有位置)', name,
          ('未取整 %.3f 米  ' % h) if h != float('inf') else '', ('椭球面精确值 %s' % fmt(x)) if x else ''))
