#!/usr/bin/env python3
"""在全局搜索面板的截图里定位"车充安充电助手"(小程序)条目所在行。

用法: find_mp_icon.py <搜索框竖条.ppm> <面板条目区.ppm>     (由 poke.sh 用 ImageMagick 裁出)
输出: 条目中心行相对面板条目区顶部的偏移, 如 "156 width=100 icons=2"; 找不到输出 NOT_FOUND reason=...

步骤:
  1. 搜索框必须是聚焦状态(边框为绿色), 即面板确实弹出了。面板没弹出时左栏是聊天列表,
     "Weixin Team"等聊天图标也是微信绿, 不做这道检查会误报。
  2. 在图标列(面板条目区的最左 19 列, 只含图标左半)里按微信绿找出所有图标区块。
     裁剪列只取图标左半: 图标右侧与建议里绿色高亮的关键词在 x 上重叠, 裁宽会误报。
  3. 面板里可能同时出现带同一图标的"车充安"服务号(2026-11-23 小号注册后出现), 以及排列顺序
     不固定的"最近使用的小程序"和"搜索建议"。目标条目的文字最长(7个字), 所以在图标右侧统计
     每个条目文字的总宽度, 取最宽者。
"""
import sys


def green(r, g, b):
    return g > 140 and g - r > 60 and g - b > 40


def load_ppm(path):
    data = open(path, 'rb').read()
    tokens, pos = [], 0
    while len(tokens) < 4:
        while pos < len(data) and data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b'#':
            while data[pos:pos + 1] not in (b'\n', b'\r'):
                pos += 1
            continue
        start = pos
        while pos < len(data) and not data[pos:pos + 1].isspace():
            pos += 1
        tokens.append(data[start:pos])
    pos += 1  # maxval 后的单个空白
    w, h = int(tokens[1]), int(tokens[2])
    return w, h, data[pos:pos + w * h * 3]


def px(buf, w, x, y):
    i = (y * w + x) * 3
    return buf[i], buf[i + 1], buf[i + 2]


def main():
    _, _, box = load_ppm(sys.argv[1])
    focused = any(green(*box[i:i + 3]) and box[i + 1] > 170 for i in range(0, len(box), 3))
    if not focused:
        print("NOT_FOUND reason=search_box_not_focused")
        return

    w, h, p = load_ppm(sys.argv[2])
    ICON_X0, ICON_W = 1, 19        # 图标左半列
    TEXT_X0, TEXT_X1 = 40, w - 1   # 图标右侧的文字区
    hits = [y for y in range(h)
            if sum(1 for x in range(ICON_X0, ICON_X0 + ICON_W) if green(*px(p, w, x, y))) >= 3]
    groups, cur = [], []
    for y in hits:
        if cur and y - cur[-1] > 4:
            groups.append(cur)
            cur = []
        cur.append(y)
    if cur:
        groups.append(cur)
    groups = [g for g in groups if g[-1] - g[0] >= 12]   # 图标高约 36px

    widths = []
    for g in groups:
        cols = set()
        for y in range(max(0, g[0] - 3), min(h, g[-1] + 4)):
            for x in range(TEXT_X0, TEXT_X1):
                r, gg, b = px(p, w, x, y)
                if abs(r - 247) + abs(gg - 247) + abs(b - 247) > 110:   # 与白/浅灰背景明显不同
                    cols.add(x)
        widths.append((max(cols) - min(cols) if cols else -1, g))
    if not widths:
        print("NOT_FOUND reason=no_icon rows=%d" % len(hits))
        return
    widths.sort(key=lambda t: t[0], reverse=True)
    best_w, best_g = widths[0]
    if best_w < 75:
        print("NOT_FOUND reason=no_long_name icons=%d widths=%s" % (len(widths), [t[0] for t in widths]))
        return
    print(f"{best_g[0] + (best_g[-1] - best_g[0]) // 2} width={best_w} icons={len(widths)} "
          f"widths={[t[0] for t in widths]}")


main()
