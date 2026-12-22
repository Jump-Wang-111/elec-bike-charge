#!/usr/bin/env python3
"""演练 server/wechat_keepalive.sh(自动登录脚本): 真的用 bash 运行它, 但不截真的屏、不点真的鼠标、不连服务器。
把 xdotool、import、python3 三个命令换成假的放在 PATH 的最前面(fake_wx_import.py 按"屏幕的样子"画出被截的那一块),
两张国放在临时目录里(环境变量 WX_SHOT_DIR)。每个情境核对: 打印的结果、退出码、点了几下、点在哪里、存下来的图。

情境:
   1. 主窗口在: 什么都不做
   2. 没有微信窗口
   3. 登录界面(2026-12-02 那一次的位置): 点在绿色按钮上, 点完变成"等手机确认" -> login_requested
   4. 登录界面, 按钮不在老脚本写死的那个位置: 点在按钮实际所在的地方
   5. 先是提示框的 OK, 再是登录按钮: 点两下, 各点在各的位置上
   6. 二维码界面: 不点, 报告 qr_code_required, 二维码那一块单独存了一张 192x192 的图
   7. 窗口比二维码那一块还小: 不点, 报告 qr_code_required, 写明没有存下来
   8. 等手机确认的界面(这次运行没点过): 不点, 报告 nothing_to_click
   9. 认不出的界面(全白): 不点
  10. 点了两下之后界面上还有按钮: 停下, 报告 button_still_there
  11. 截图不成功
  12. 找到了窗口但取不到它的位置和大小
  13. 假的 import 遇到不是这种写法的调用要拒绝(不悄悄照做)
  14. (只在本机、给了目录时) 服务器上留下的两张真实截图(整屏 1280x800): 登录界面 -> 点在按钮上 -> 等待确认
用法(在项目根目录):
  python -I tests/tools/rehearse_keepalive.py                     不需要 root; CI 也跑
  python -I tests/tools/rehearse_keepalive.py --real-shots <目录>  目录里有 before.png、after.png(图上有帐号的昵称, 不入库)
退出码: 0 全部通过; 1 有没通过的; 2 用法不对
需要 bash(Git Bash、Linux、WSL 都行)和 Python 3。2026-12-22 写成时在 Windows 和 WSL 里各跑过一遍。
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'server'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wx_screen  # noqa: E402,F401

SCRIPT = os.path.join(ROOT, 'server', 'wechat_keepalive.sh')
GREEN = (2, 195, 118)                 # 登录按钮的平均颜色(2026-12-02 量过)
PENDING = (58, 207, 145)              # 等待确认界面上转圈和那一行字的颜色
W = tempfile.mkdtemp(prefix='evcharge_rehearse_keepalive_')
atexit.register(shutil.rmtree, W, True)        # 中途抛异常而退出时也删掉临时目录
BIN = os.path.join(W, 'bin')
SHOTS = os.path.join(W, 'shots')
WIN_PNG = os.path.join(SHOTS, 'wx_keepalive_window.png')
QR_PNG = os.path.join(SHOTS, 'wx_keepalive_qr.png')


def posix(p):
    return p.replace('\\', '/')


STUBS = {
    'xdotool': r'''W=__W__
echo "xdotool $*" >> "$W/calls.log"
case "$1" in
  search) [ -f "$W/no_window" ] && exit 1; echo 123456 ;;
  getwindowgeometry)
    [ -f "$W/geometry" ] || exit 1
    read -r w h x y < "$W/geometry"
    printf 'WINDOW=123456\nX=%s\nY=%s\nWIDTH=%s\nHEIGHT=%s\nSCREEN=0\n' "$x" "$y" "$w" "$h" ;;
  mousemove) echo "$2 $3" >> "$W/clicks.log" ;;
  *) exit 1 ;;
esac''',
    'import': r'''W=__W__
echo "import $*" >> "$W/calls.log"
exec __PY__ -I __FAKE__ "$W" "$@"''',
    # 这台机器上 python3 这个名字可能指向别的东西(Windows 上是应用商店的占位程序): 统一指到跑这份演练的解释器
    'python3': r'''exec __PY__ "$@"''',
}


def reset():
    """清空工作目录, 重新放好假命令"""
    for f in os.listdir(W):
        p = os.path.join(W, f)
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    os.makedirs(BIN)
    os.makedirs(SHOTS)
    for name, body in STUBS.items():
        body = body.replace('__W__', posix(W)).replace('__PY__', posix(sys.executable))
        body = body.replace('__FAKE__', posix(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fake_wx_import.py')))
        with open(os.path.join(BIN, name), 'w', encoding='utf-8', newline='\n') as f:
            f.write('#!/bin/bash\n' + body + '\n')
        os.chmod(os.path.join(BIN, name), 0o755)


ENV = dict(os.environ, WX_SHOT_DIR=posix(SHOTS))
ENV['PATH'] = posix(BIN) + os.pathsep + ENV.get('PATH', '')

n = bad = 0


def ok(cond, name, out=None):
    global n, bad
    n += 1
    bad += not cond
    print(('ok %2d ' if cond else 'FAIL %d ') % n + name)
    if not cond and out is not None:
        print('     ' + str(out).replace('\n', '\n     '))


def screen(x, y, rects=(), qr=None, ring=None, text=None):
    """一张屏幕的样子。长方形们都用窗口里的坐标, 这里换成整块屏幕上的坐标(窗口的左上角在 (x, y)):
    rects 每项 [x0, y0, x1, y1, r, g, b]; qr、text 是 [x0, y0, x1, y1] 加颜色; ring 是 [cx, cy, 半径] 加颜色"""
    s = {'rects': [[a + x, b + y, c + x, d + y] + list(col) for a, b, c, d, *col in rects]}
    if qr:
        s['qr'] = [qr[0] + x, qr[1] + y, qr[2] + x, qr[3] + y]
    if text:
        s['text'] = [text[0] + x, text[1] + y, text[2] + x, text[3] + y] + list(text[4:7])
    if ring:
        s['ring'] = [ring[0] + x, ring[1] + y] + list(ring[2:6])
    return s


def login(x, y, btn=(58, 289, 233, 326), col=GREEN):
    """登录界面: 灰色头像、昵称、绿色按钮(默认在 2026-12-02 量到的位置)"""
    return screen(x, y, [(104, 76, 188, 160, 224, 224, 224), (126, 194, 166, 208, 34, 34, 34), btn + col,
                         (60, 353, 128, 367, 90, 110, 140), (200, 353, 264, 367, 90, 110, 140)])


def pending(x, y):
    """等手机确认的界面: 转圈加一行字"""
    return screen(x, y, [(104, 76, 188, 160, 224, 224, 224)], ring=(104, 195, 8) + PENDING, text=(120, 188, 194, 203) + PENDING)


def qr_screen(x, y):
    return screen(x, y, [(104, 170, 188, 230, 224, 224, 224)], qr=(52, 62, 244, 254))


def run(geom, screens=(), no_window=False, geometry='', import_fails=False):
    """准备一个情境, 运行脚本。geom 是 (宽, 高, X, Y); screens 是每一张屏幕的样子(点过几下之后该是哪一张);
    geometry: '' 照 geom 写假 xdotool 的回答, 'none' 不写(假的 xdotool 取不到窗口的位置), 其它是写进去的原文。
    返回: 退出码 rc、标准输出 out、标准错误 err、点过的地方 clicks、假命令收到的调用 calls、存下来的窗口图分析的结果"""
    reset()
    if geom is not None and geometry != 'none':
        with open(os.path.join(W, 'geometry'), 'w', encoding='utf-8', newline='\n') as f:
            f.write('%d %d %d %d' % geom if not geometry else geometry)
    if no_window:
        open(os.path.join(W, 'no_window'), 'w').close()
    if import_fails:
        open(os.path.join(W, 'import_fails'), 'w').close()
    for i, s in enumerate(screens):
        with open(os.path.join(W, 'screen_%d.json' % i), 'w', encoding='utf-8') as f:
            json.dump(s, f)
    r = subprocess.run(['bash', posix(SCRIPT)], env=ENV, capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=120, cwd=ROOT)
    clicks = []
    if os.path.exists(os.path.join(W, 'clicks.log')):
        with open(os.path.join(W, 'clicks.log'), encoding='utf-8') as f:
            clicks = [tuple(int(v) for v in line.split()) for line in f if line.strip()]
    calls = []
    if os.path.exists(os.path.join(W, 'calls.log')):
        with open(os.path.join(W, 'calls.log'), encoding='utf-8') as f:
            calls = [line.rstrip('\n') for line in f if line.strip()]
    seen = None
    if os.path.exists(WIN_PNG):
        w, h, get = wx_screen.read_png(WIN_PNG)
        seen = (w, h) + wx_screen.analyze(w, h, get)
    return dict(rc=r.returncode, out=r.stdout, err=r.stderr, clicks=clicks, calls=calls, seen=seen)


def imports(res):
    return [c for c in res['calls'] if c.startswith('import ')]


WIN = 'import -window root -crop 292x396+%d+%d +repage %s' % (0, 0, posix(WIN_PNG))     # 下面每个情境按自己的位置填
SHOT = posix(SHOTS)

# ---------- 1. 主窗口在 ----------
r = run((913, 667, 181, 67))
ok(r['rc'] == 0 and r['out'] == 'RESULT=main_window_present (913x667)\n', '1 主窗口在: 退出码 0, 结果 main_window_present (913x667)', r)
ok(r['err'] == '' and r['clicks'] == [] and not any(c.startswith('import') for c in r['calls']) and not os.path.exists(WIN_PNG),
   '1 主窗口在: 不截图、不点、标准错误是空的', r)

# ---------- 2. 没有窗口 ----------
r = run(None, no_window=True)
ok(r['rc'] == 1 and r['out'] == 'RESULT=no_weixin_window\n' and r['err'] == '' and r['clicks'] == [], '2 没有微信窗口: 退出码 1, 结果 no_weixin_window', r)

# ---------- 3. 登录界面(2026-12-02 的位置) ----------
X, Y = 494, 202
r = run((292, 396, X, Y), [login(X, Y), pending(X, Y)])
ok(r['rc'] == 0 and r['out'] == 'RESULT=login_requested buttons=1 window=292x396@%d,%d\n' % (X, Y), '3 登录界面: 退出码 0, 结果 login_requested buttons=1', r)
ok(r['clicks'] == [(X + 145, Y + 307)], '3 登录界面: 点了一下, 点在按钮上(窗口里的 145,307 + 窗口位置)', r['clicks'])
ok(imports(r) == ['import -window root -crop 292x396+%d+%d +repage %s/wx_keepalive_window.png' % (X, Y, SHOT)] * 2,
   '3 登录界面: 只截窗口那一块, 截了两次(点之前、点之后)', r['calls'])
ok(r['seen'] is not None and r['seen'][:2] == (292, 396) and r['seen'][2] == 'plain', '3 登录界面: 最后存下来的窗口图是 292x396, 是等待确认的界面', r['seen'])

# ---------- 4. 按钮不在老脚本写死的位置 ----------
X, Y = 300, 150
r = run((292, 396, X, Y), [login(X, Y, btn=(40, 100, 215, 137)), pending(X, Y)])
ok(r['rc'] == 0 and r['out'].startswith('RESULT=login_requested buttons=1 window=292x396@300,150'), '4 按钮不在写死的位置: 退出码 0, login_requested', r)
ok(r['clicks'] == [(X + 127, Y + 118)], '4 按钮不在写死的位置: 点在按钮实际所在的地方(127,118), 不是 (146,233) 也不是 (146,306)', r['clicks'])

# ---------- 5. 先是提示框的 OK, 再是登录按钮 ----------
X, Y = 493, 201
r = run((292, 396, X, Y), [screen(X, Y, [(100, 245, 190, 275) + GREEN]), login(X, Y), pending(X, Y)])
ok(r['rc'] == 0 and r['out'] == 'RESULT=login_requested buttons=2 window=292x396@%d,%d\n' % (X, Y), '5 提示框的 OK 再登录按钮: 退出码 0, login_requested buttons=2', r)
ok(r['clicks'] == [(X + 145, Y + 260), (X + 145, Y + 307)], '5 提示框的 OK 再登录按钮: 两下各点在各的按钮上', r['clicks'])
ok(len(imports(r)) == 3, '5 提示框的 OK 再登录按钮: 截了三次图(每一下之前一次, 最后一下之后一次)', r['calls'])

# ---------- 6. 二维码界面 ----------
X, Y = 494, 202
r = run((292, 396, X, Y), [qr_screen(X, Y)])
ok(r['rc'] == 1 and r['out'] == 'RESULT=qr_code_required window=292x396@%d,%d\n' % (X, Y) and r['err'] == '',
   '6 二维码界面: 退出码 1, 结果 qr_code_required', r)
ok(r['clicks'] == [], '6 二维码界面: 不点', r['clicks'])
ok(imports(r) == ['import -window root -crop 292x396+%d+%d +repage %s/wx_keepalive_window.png' % (X, Y, SHOT),
                  'import -window root -crop 192x192+%d+%d +repage %s/wx_keepalive_qr.png' % (X + 52, Y + 62, SHOT)],
   '6 二维码界面: 截窗口一次, 再单独截二维码那一块(窗口里的 52,62 开始的 192x192)', r['calls'])
dark = 0.0
size = None
if os.path.exists(QR_PNG):
    w, h, get = wx_screen.read_png(QR_PNG)
    size = (w, h)
    dark = sum(1 for yy in range(h) for xx in range(w) if sum(get(xx, yy)) // 3 < 90) / (w * h)
ok(size == (192, 192) and dark > 0.3, '6 二维码界面: 二维码那张图是 192x192, 里面是二维码(深色占 %.0f%%)' % (dark * 100), '%s %.2f' % (size, dark))

# ---------- 7. 窗口比二维码那一块还小 ----------
X, Y = 10, 10
r = run((150, 200, X, Y), [screen(X, Y, qr=(52, 62, 150, 200))])
ok(r['rc'] == 1 and r['out'] == '二维码那一块没有存下来: 窗口比它小\nRESULT=qr_code_required window=150x200@10,10\n' and r['clicks'] == []
   and not os.path.exists(QR_PNG), '7 窗口太小: 不点, 报告 qr_code_required, 写明二维码那一块没有存下来', r)

# ---------- 8. 等手机确认的界面直接出现 ----------
X, Y = 494, 202
r = run((292, 396, X, Y), [pending(X, Y)])
ok(r['rc'] == 1 and r['clicks'] == [] and r['out'].startswith('RESULT=nothing_to_click window=292x396@%d,%d green=' % (X, Y)),
   '8 等待确认的界面(没点过): 不点, 退出码 1, 结果 nothing_to_click', r)
g = int(r['out'].split('green=')[1].split()[0]) if 'green=' in r['out'] else -1
ok(150 < g < 900, '8 等待确认的界面: 报告里绿色像素的个数是转圈和那一行字的(%d), 不到按钮的数' % g)

# ---------- 9. 认不出的界面 ----------
r = run((292, 396, X, Y), [screen(X, Y)])
ok(r['rc'] == 1 and r['clicks'] == [] and r['out'] == 'RESULT=nothing_to_click window=292x396@%d,%d green=0 dark=0.000\n' % (X, Y),
   '9 全白的窗口: 不点, 退出码 1, nothing_to_click green=0 dark=0.000', r)

# ---------- 10. 点了两下之后还有按钮 ----------
r = run((292, 396, X, Y), [login(X, Y), screen(X, Y, [(100, 245, 190, 275) + GREEN]), login(X, Y)])
ok(r['rc'] == 1 and r['out'] == 'RESULT=button_still_there buttons=2 window=292x396@%d,%d\n' % (X, Y), '10 点了两下还有按钮: 退出码 1, 结果 button_still_there buttons=2', r)
ok(r['clicks'] == [(X + 145, Y + 307), (X + 145, Y + 260)], '10 点了两下还有按钮: 正好点了两下就停下, 不点第三下', r['clicks'])

# ---------- 11. 截图不成功 ----------
r = run((292, 396, X, Y), [login(X, Y)], import_fails=True)
ok(r['rc'] == 1 and r['out'] == 'RESULT=screenshot_failed\n' and r['clicks'] == [] and not os.path.exists(WIN_PNG),
   '11 截图不成功: 退出码 1, 结果 screenshot_failed, 没点', r)

# ---------- 12. 取不到窗口的位置 ----------
for geometry in ('none', 'abc def'):
    r = run((292, 396, X, Y), [login(X, Y)], geometry=geometry)
    ok(r['rc'] == 1 and r['out'] == 'RESULT=no_window_geometry\n' and 'unbound' not in r['err'] and r['clicks'] == [] and not imports(r),
       '12 取不到窗口的位置(%s): 退出码 1, 结果 no_window_geometry, 没点、没截图' % ('xdotool 什么都没回答' if geometry == 'none' else '回答的不是数字'), r)

# ---------- 13. 假的 import 只认这一种写法 ----------
reset()
fake = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fake_wx_import.py')
r2 = subprocess.run([sys.executable, '-I', fake, W, '-window', 'root', os.path.join(SHOTS, 'x.png')],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
ok(r2.returncode == 1 and not os.path.exists(os.path.join(SHOTS, 'x.png')), '13 假的 import: 不带 -crop 的调用被拒绝(退出码 1, 不写文件)', r2.stderr)

# ---------- 14. 真实截图(只在本机) ----------
if len(sys.argv) == 3 and sys.argv[1] == '--real-shots':
    X, Y = 494, 202
    before, after = (os.path.join(sys.argv[2], nm) for nm in ('before.png', 'after.png'))
    r = run((292, 396, X, Y), [{'image': before}, {'image': after}])
    ok(r['rc'] == 0 and r['out'] == 'RESULT=login_requested buttons=1 window=292x396@%d,%d\n' % (X, Y), '14 真实截图: 登录界面 -> 退出码 0, login_requested buttons=1', r)
    ok(r['clicks'] == [(X + 145, Y + 307)], '14 真实截图: 点在真实按钮的中心(窗口里的 145,307)', r['clicks'])
    ok(r['seen'] is not None and r['seen'][2] == 'plain' and 150 < r['seen'][5] < 900, '14 真实截图: 点完之后的图是等待确认的界面(转圈加一行字, 绿色像素 %d 个)' % (r['seen'][5] if r['seen'] else -1), r['seen'])
elif len(sys.argv) != 1:
    print(__doc__)
    sys.exit(2)

print('\n共 %d 项, 没通过 %d 项' % (n, bad))
sys.exit(1 if bad else 0)
