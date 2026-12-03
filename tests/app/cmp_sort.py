#!/usr/bin/env python3
"""测试用: 把 App 里读到的全校页排序结果(collect_fix.py 的输出)和独立计算(expect_fix.py 的输出)逐行比对。
用法(在项目根目录): python -I research/_fix/cmp_sort.py <expect_fix 的输出> <collect_fix 的输出>
比对名称和距离两项。退出码: 0 全部一致; 1 有不一致的行。"""
import sys


def main():
    exp = []
    for line in open(sys.argv[1], encoding='utf-8').read().splitlines():
        p = line.split('\t')
        if len(p) >= 3:
            exp.append((p[2].strip(), p[1].strip()))          # (名称, 距离)
    app, seen, dropped = [], set(), []
    for line in open(sys.argv[2], encoding='utf-8').read().splitlines():
        p = line.split('\t')
        name, d = p[0].strip(), (p[1].strip() if len(p) > 1 else '')
        if not name or name in seen:
            # 读屏的残留: 屏幕边缘只露出按钮的半行、翻页时重读到的行
            dropped.append((name, d))
            continue
        seen.add(name)
        app.append((name, d))
    bad = [(i + 1, e, a) for i, (e, a) in enumerate(zip(exp, app)) if e != a]
    print('独立计算 %d 行; App 读到 %d 行(去掉读屏残留 %d 行后 %d 行)' % (len(exp), len(app) + len(dropped), len(dropped), len(app)))
    if dropped:
        print('去掉的残留:', dropped)
    if len(exp) != len(app):
        bad.append(('行数', len(exp), len(app)))
    for i, e, a in bad[:12]:
        print('  不一致 第 %s 行: 独立计算 %s, App %s' % (i, e, a))
    print('不一致 %d 处' % len(bad))
    return 1 if bad else 0


sys.exit(main())
