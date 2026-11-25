"""把预置名单里的桩按坐标标在瓦片拼出的地图上。用法: python marks.py <zoom> <lat> <lng> <半宽像素> <输出>"""
import os
import json, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
from tiles import render
d = json.load(open(os.path.join(ROOT, 'android', 'app', 'src', 'main', 'assets', 'school_piles.json'), encoding='utf-8'))
z, lat, lng, half = int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
# 先画远处坐标换算后的对照点没有意义; 这里只画桩本身(红色)
render(z, lat, lng, half, sys.argv[5], [(e['lat'], e['lng'], (220, 30, 30)) for e in d])
