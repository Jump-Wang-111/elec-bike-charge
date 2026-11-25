"""把 App 上读到的行(collect_school.py 的输出)和 expect.py 的独立计算逐行比对。
用法: python -I compare.py <app_rows.txt> <expect_output.txt> [--exact]
名称和先后顺序必须完全一致。距离: 带 --exact 时必须逐字相同; 不带时允许差 1 米(输入的位置只精确到小数点后 6 位时用),
      并且每一个差 1 米的行, 独立计算的值都要落在四舍五入的分界线(±0.06 米)附近, 否则算不一致"""
import re, sys
exact = '--exact' in sys.argv[3:]
app = [l.rstrip('\n').split('\t') for l in open(sys.argv[1], encoding='utf-8')]
exp = []
for l in open(sys.argv[2], encoding='utf-8'):
    m = re.match(r'^ *(\d+)\. (\S+ \S+)\s+(.+?)\s+未取整 ([\d.]+) 米\s+椭球面精确值 (\S+ \S+)$', l)
    if m:
        exp.append((m.group(3).strip(), m.group(2), m.group(5), float(m.group(4))))
def metres(s):
    v, unit = s.split()
    return float(v) * (1000 if unit == '公里' else 1)
print('App 上的行数 %d, 独立计算的行数 %d' % (len(app), len(exp)))
bad = 0; near = 0
for i, (a, e) in enumerate(zip(app, exp)):
    if a[0] != e[0]:
        bad += 1; print('第 %d 行名称或先后不一致: App=%s | 计算=%s' % (i + 1, a, e[0]))
        continue
    if a[1] != e[1]:
        diff = metres(a[1]) - metres(e[1])
        frac = abs((e[3] % 1) - 0.5)
        if not exact and abs(diff) <= 1.0001 and frac < 0.06:
            near += 1; continue
        bad += 1; print('第 %d 行距离不一致: App=%s | 计算=%s (差 %.0f 米, 分界线附近 %s)' % (i + 1, a[1], e[1], diff, frac < 0.06))
print('名称和先后顺序逐行一致:', bad == 0 and len(app) == len(exp) or all(a[0] == e[0] for a, e in zip(app, exp)))
print('距离逐行%s一致: %s (其中落在四舍五入分界线附近、显示差 1 米的 %d 行)' % ('逐字' if exact else '', bad == 0 and len(app) == len(exp), near))
print('最前 5 行: ' + ' | '.join('%s %s' % tuple(a) for a in app[:5]))
print('最后 3 行: ' + ' | '.join('%s %s' % tuple(a) for a in app[-3:]))
sys.exit(0 if bad == 0 and len(app) == len(exp) else 1)
