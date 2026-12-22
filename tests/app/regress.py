#!/usr/bin/env python3
"""回归: 在模拟器里装的 App 上把原有的几项功能各走一遍(做了"App 内更新"之后, 在最终的包上再跑一遍用)。
前提: 模拟器已启动, 装着要测的版本(先用 pm path 确认在); 本机的测试用令牌服务(tests/server/test_server.py)在运行。
每次重开模拟器之后, 只跑后面几步之前要先 `python -I tests/emulator/mock.py setup`(模拟定位来源不会跨重启保留),
否则排序用的不是指定的位置, 距离会和独立计算对不上。setup 出错时以退出码 1 结束, prepare 里"重建模拟定位来源"这一项记为失败并停下(不跑后面的几步)
(2026-12-04 之前它出错也以 0 结束: 那一次 adb shell 的模拟定位许可被系统设置里的"重置应用偏好设置"清掉, 来源没建起来, 这一项却被记成通过, 后面 8 项跟着失败)。
  python -I tests/app/regress.py prepare   App 的设置换成只有服务器地址(指向测试服务, 首页回到预置的 4 台桩); 授予定位权限; 给测试服务写一份位置表(用仓库里的名单 server/school_piles.json, 测试服务把它当服务器上的名单);
                                              重建模拟定位来源; 从全校页加入 3 台桩(首页预置的桩没有编号和坐标, 排不了序);
                                              加入前后核对首页原有卡片的状态和"更新于"时间都没有变(2026-12-03 起)
  python -I tests/app/regress.py school    全校页按距离排序, 全部行与独立计算逐行比对
  python -I tests/app/regress.py home      首页按距离排序, 与独立计算比对(要在 school 之后跑: 那时首页的桩才排得到屏幕上方)
  python -I tests/app/regress.py record    记录位置: 定位、上传, 核对测试服务里有这条记录
  python -I tests/app/regress.py misc      查看地图、改名、删除
  python -I tests/app/regress.py crashes   崩溃和 ANR 的条数
  python -I tests/app/regress.py all       按上面的顺序全部跑一遍(最后是 crashes)
每一步打印"通过"或"失败"以及原因。退出码: 0 全部通过; 1 有没通过的。
注意: 从 1.3.0 起测试服务带着一个模拟的充电桩平台(tests/server/mock_platform.py), 首页卡片的状态是模拟的数据;
之前(测试服务没有平台令牌)卡片的状态是"令牌已过期", 那是当时的测试环境造成的。
模拟器连续运行几个小时之后冷启动会变得很慢(2026-11-30 实测: 同一个包 11 秒, 重启模拟器之后 1.6 秒), 所以这里一律等条件、不睡固定的秒数;
跑之前最好把模拟器重启一次。
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests', 'app'))
import drive                                       # noqa: E402
import prefs                                       # noqa: E402

RELAY = 'http://10.0.2.2:18734/?key=selftest-key-0123456789'
KEY = 'selftest-key-0123456789'
LAT, LNG = '39.9568', '116.3138'                   # 排序用的位置(WGS-84), 与以前回归用的一样
WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service')
NO_INFO = re.compile('还没有这台桩的信息|平台没有登记这台桩的位置')     # 首页卡片上"这台桩没有坐标"的两种写法
bad = []


def report(ok, name, detail=''):
    bad.append(not ok)
    print(('  通过  ' if ok else '  失败  ') + name, detail, flush=True)


class Stop(Exception):
    """某一步出了不该带着往下跑的错: 内容是原因, main() 打印之后停下(不跑后面的几步)"""


def run(*args):
    """在项目根目录运行一个脚本, 返回 (退出码, 输出)"""
    r = subprocess.run([sys.executable, '-I'] + list(args), cwd=ROOT, capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def foreground():
    return drive.sh('dumpsys', 'window', '|', 'grep', '"mCurrentFocus"', '|', 'cut', '-c1-120')


APP_WINDOW = drive.PKG + '/' + drive.PKG + '.MainActivity'


def relaunch(timeout=40):
    """启动(或调回)App, 等到它的主窗口真正获得焦点(启动画面那个窗口不算)。返回是否等到"""
    drive.launch(1)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if APP_WINDOW in foreground():
            return True
        time.sleep(0.5)
    return False


def close_overlay():
    """关掉盖在首页上的一层(右上角的关闭按钮); 已经在首页时什么都不做"""
    drive.tapdesc('关闭')
    time.sleep(1.2)


def row_nodes():
    """首页卡片: [(名称, y, 查看位置按钮, 更多按钮)]"""
    ns = drive.nodes()
    out = []
    for t, d, x, y in ns:
        if d or not t:
            continue
        btn = [n for n in ns if n[1] == '查看位置' and abs(n[3] - y) < 40]
        more = [n for n in ns if n[1] == '更多' and abs(n[3] - y) < 40]
        if btn and more:
            out.append((t, y, btn[0], more[0]))
    return out


def home_cards():
    """首页屏幕上每张卡片此刻显示的: {名称: '状态 | 更新于 HH:MM:SS'}(没有显示出状态时状态那一段是 '')。
    卡片每刷新一次"更新于"就变, 所以用它判断加入桩前后原有卡片有没有被重新查询"""
    ns = drive.nodes()
    out = {}
    ys = sorted(n[3] for n in ns if n[1] == '刷新')
    for i, y in enumerate(ys):
        y2 = ys[i + 1] if i + 1 < len(ys) else y + 700
        region = [n2 for n2 in ns if y - 80 <= n2[3] < y2 - 80 and n2[0]]
        name = region[0][0] if region else ''
        st = next((n2[0] for n2 in region if n2[0].startswith(('空闲 ', '已满 '))), '')
        upd = next((n2[0] for n2 in region if n2[0].startswith('更新于 ')), '')
        if name:
            out[name] = '%s | %s' % (st, upd)
    return out


def prepare():
    print('== 准备')
    # 刚装上的 App 还没有设置文件: 先启动一次, 等它建出来(2026-11-30 卸载重装之后直接跑, set-relay 读不到文件, 地址没设上)
    if 'evcharge.xml' not in drive.sh('run-as', drive.PKG, 'ls', 'shared_prefs/'):
        drive.launch(1)
        for _ in range(60):
            if 'evcharge.xml' in drive.sh('run-as', drive.PKG, 'ls', 'shared_prefs/'):
                break
            time.sleep(0.5)
        drive.stop()
    # 设置整个换成只有服务器地址(指向测试服务): 首页回到预置的 4 台桩(之前几轮加进来的桩不在了, 全校页最上面几行才加得进去),
    # 下次启动 App 重新预置这 4 台
    drive.stop()
    prefs.write('<?xml version="1.0" encoding="utf-8" standalone="yes" ?>\n<map>\n    <string name="relayUrl">%s</string>\n</map>\n' % escape(RELAY))
    report('relayUrl' in prefs.read(), 'App 的设置换成了只有服务器地址(指向测试服务), 首页回到预置的 4 台桩')
    # 定位权限: 刚装上的 App 没有这个权限, 一排序系统就弹询问, 脚本会一直等。这里直接授予(权限询问本身的测试见以前的记录)
    drive.sh('pm', 'grant', drive.PKG, 'android.permission.ACCESS_COARSE_LOCATION')
    drive.sh('pm', 'grant', drive.PKG, 'android.permission.ACCESS_FINE_LOCATION')
    print('  信息  已授予定位权限(pm grant)')
    pl = piles()
    table = {'fetchedAt': int(time.time() * 1000), 'center': '116.316,39.960', 'radiusMeters': 1500, 'count': len(pl),
             'devices': {p['gid']: {'lat': p['lat'], 'lng': p['lng'], 'address': p['address'], 'name': p['name']} for p in pl}}
    os.makedirs(WORK, exist_ok=True)
    open(os.path.join(WORK, 'server', 'data', 'devices.json'), 'w', encoding='utf-8').write(json.dumps(table, ensure_ascii=False, separators=(',', ':')))
    report(True, '测试服务的位置表', '%d 台' % len(pl))
    rc, out = run('tests/emulator/mock.py', 'setup')
    report(rc == 0, '重建模拟定位来源', out.replace('\n', ' | '))
    if rc != 0:
        # 后面按距离排序、记录位置都要用模拟定位来源, 建不起来就不用再跑(继续跑只会得到一串"没有取到位置", 把真正的原因埋掉)
        raise Stop('模拟定位来源没有建起来(原因见上一行), 不再继续')
    drive.stop()
    t0 = time.time()
    ok = relaunch()
    report(ok, 'App 在前台', '%.1f 秒 %s' % (time.time() - t0, drive.version()))
    ok = ok and drive.wait_text('全校充电桩', 30)
    report(ok, '首页显示出来')
    # 2026-12-03 起"加入我的桩"不再重建卡片列表(App 1.3.3; 之前加入之后其他卡片的状态会被清空): 加入之前记下原有卡片的状态, 加入之后对照
    before = {}
    for _ in range(40):
        before = home_cards()
        if len(before) >= 2 and all(v.split(' | ')[0] and v.split(' | ')[1] for v in before.values()):
            break
        time.sleep(1)
    report(len(before) >= 2 and all(v.split(' | ')[0] for v in before.values()), '加入之前: 首页原有的卡片都显示出了状态', str(before))
    report(ok and drive.tap('全校充电桩'), '打开全校页')
    time.sleep(3.0)
    added = []
    # 逐行试: 加进去之后这一行会变成"已在我的桩里", 所以每一轮都找还没加过的行
    for y in [n[3] for n in drive.nodes() if n[1] == '展开']:
        if len(added) >= 3:
            break
        ns = drive.nodes()
        btn = [n for n in ns if n[1] == '展开' and abs(n[3] - y) < 20]
        if not btn:
            continue
        name = [n[0] for n in ns if n[0] and abs(n[3] - y) < 40 and n[0] != '—']
        drive.sh('input', 'tap', str(btn[0][2]), str(y))
        time.sleep(1.2)
        if drive.tap('加入我的桩'):
            added.append(name[0] if name else '?')
            time.sleep(1.0)
        col = [n for n in drive.nodes() if n[1] == '收起']
        if col:
            drive.sh('input', 'tap', str(col[0][2]), str(col[0][3]))
            time.sleep(1.0)
    report(len(added) == 3, '从全校页加入 3 台桩', '、'.join(added) or '一台也没加进去')
    close_overlay()
    report('com.jumpwang.evcharge' in foreground(), '关掉全校页, 回到首页')
    after = {}
    for _ in range(10):                      # 不等任何刷新: 回到首页就读
        after = home_cards()
        if all(after.get(k) for k in before):
            break
        time.sleep(0.5)
    same = all(after.get(k) == before[k] for k in before)
    report(same, '从全校页加入桩之后: 原有卡片的状态还在、"更新于"的时间没变(没有被清空, 也没有重新查询)',
           '' if same else '%s -> %s' % (before, after))
    return added


def piles():
    """全校名单(仓库里的正本; 1.3.1 起服务器上维护的就是它)"""
    return json.load(open(os.path.join(ROOT, 'server', 'school_piles.json'), encoding='utf-8'))


def expected():
    """独立计算: {名称: 距离文字}; 以及按次序的 [(名次, 距离文字, 名称)]"""
    path = os.path.join(tempfile.gettempdir(), 'evcharge_expect_fix.txt')
    rc, out = run('tests/app/expect_fix.py', LAT, LNG)
    open(path, 'w', encoding='utf-8').write(out + '\n')
    rows = [l.split('\t') for l in out.splitlines() if l.strip()]
    return path, {r[2]: r[1] for r in rows}, rows


def school():
    print('== 全校页按距离排序')
    relaunch()
    report(drive.tap('全校充电桩'), '打开全校页')
    time.sleep(3.0)
    rc, out = run('tests/emulator/school.py', 'sort', LAT, LNG)
    report(rc == 0, '排序操作', out.splitlines()[-1][:120] if out else '')
    exp_path, _, rows = expected()
    report(len(rows) == len(piles()), '独立计算', '%d 行' % len(rows))
    rc, out = run('tests/app/collect_fix.py')
    got_path = os.path.join(tempfile.gettempdir(), 'evcharge_collect_fix.txt')
    open(got_path, 'w', encoding='utf-8').write(out + '\n')
    rc, out = run('tests/app/cmp_sort.py', exp_path, got_path)
    report(rc == 0, 'App 里的 %d 行与独立计算逐行比对' % len(piles()), out.replace('\n', ' | ')[-160:])
    close_overlay()


def home():
    print('== 首页按距离排序')
    relaunch()
    rc, out = run('tests/emulator/home.py', 'default')
    time.sleep(1.0)
    rc, out = run('tests/emulator/home.py', 'sort', LAT, LNG)
    report(rc == 0, '排序操作')
    time.sleep(1.0)
    rc, out = run('tests/emulator/home.py', 'rows')
    _, dist, rows = expected()
    got = []
    for l in out.splitlines():
        parts = re.split(r'\s{2,}', l.strip(), maxsplit=1)
        if len(parts) == 2 and parts[0] != '-':
            got.append((parts[1], parts[0]))
    want = [(r[2], r[1]) for r in rows if r[2] in dict(got)]
    report(len(got) >= 2 and got == want, '首页有坐标的卡片按距离排在前面的部分', 'App: %s; 独立计算: %s' % (got, want))
    # 没有坐标的桩排在最后并写明原因: 还没有编号的写"还没有这台桩的信息", 有编号但平台没登记位置的写"平台没有登记这台桩的位置"
    # (测试服务带着模拟平台之后, 预置的桩都查得到编号, 所以是后一种)。同一屏里它们必须都在有距离的卡片后面
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    first_no = next((i for i, l in enumerate(lines) if NO_INFO.search(l)), None)
    last_dist = max([i for i, l in enumerate(lines) if re.search(r'\d+ 米', l)] or [-1])
    order_ok = first_no is None or first_no > last_dist
    # 有坐标的卡片多时一屏装不下, 往下滚到看见为止; 读完滚回顶部(后面的步骤从第一张卡片开始)
    no_info = [l for l in lines if NO_INFO.search(l)]
    ups = 0
    while not no_info and ups < 6:
        drive.sh('input', 'swipe', '540', '1900', '540', '700', '500')
        ups += 1
        time.sleep(1.5)
        no_info = [t for t in drive.texts() if NO_INFO.search(t)]
    for _ in range(ups):
        drive.sh('input', 'swipe', '540', '700', '540', '2100', '500')
        time.sleep(1.0)
    report(len(no_info) >= 1 and order_ok, '没有信息的桩排在后面并写明原因', '%d 台 %s%s' % (len(no_info), no_info[:1], '' if order_ok else '; 顺序不对'))


def record():
    print('== 记录位置')
    relaunch()
    rows = row_nodes()
    if not rows:
        report(False, '首页上有带坐标的卡片')
        return
    name, y, _, more = rows[0]
    drive.sh('input', 'tap', str(more[2]), str(more[3]))
    time.sleep(1.2)
    report(drive.tap('记录这台桩的位置'), '卡片菜单里的"记录这台桩的位置"', name)
    time.sleep(2.0)
    ts = drive.texts()
    report(any(t == '现场记录' for t in ts) and all(k in ' '.join(ts) for k in ('名字（选填）', '开始定位', '上传的内容和规则')), '记录页面的说明都在')
    rc, out = run('tests/app/locate.py', '开始定位', '5')
    ts = drive.texts()
    line = [t for t in ts if t.startswith('这次的位置')]
    report(rc == 0 and line and '精度约 5 米' in line[0], '定位', line[0] if line else out[-160:])
    def records():
        """测试服务里现场记录的总条数。/fixes 按桩返回"记录最多的一组"的条数 n 和其余各组的条数 others, 两者相加是这台桩的全部条数。
        以前数的是有记录的桩有几台: 同一台桩再传一条(同一位置, 归进同一组)时台数不变, 只有测试服务里还没有这台桩的记录时才成立
        (2026-12-04 同一台测试服务上的第三次回归在这里失败, 上传本身是成功的)"""
        fx = json.loads(urllib.request.urlopen('http://127.0.0.1:18734/fixes?key=' + KEY, timeout=5).read().decode('utf-8'))['fixes']
        return sum(v['n'] + v['others'] for v in fx.values())
    before = records()
    report(drive.tap('上传：把这里记为这台桩的位置'), '点上传')
    ts = drive.wait(lambda ts: any('已上传' in t or '没有成功' in t for t in ts), 20)
    after = records()
    ok = [t for t in ts if '已上传' in t]
    report(bool(ok), '上传之后的提示', ok[0] if ok else (ts[:3] or '15 秒内没有出现结果'))
    report(after == before + 1, '测试服务里多了一条记录', '%d -> %d 条' % (before, after))
    close_overlay()


def misc():
    print('== 查看地图、改名、删除')
    relaunch()
    close_overlay()          # 上一轮可能把地图或别的页面留着
    # 从列表顶部开始: 排在前面的是有坐标的卡片(要在 school、home 之后跑), 没有坐标的预置桩点"查看位置"只会弹提示
    drive.sh('input', 'swipe', '540', '700', '540', '2100', '500')
    time.sleep(1.5)
    rows = row_nodes()
    if not rows:
        report(False, '首页上有带坐标的卡片')
        return
    name, y, btn, _ = rows[0]
    drive.sh('input', 'tap', str(btn[2]), str(btn[3]))
    time.sleep(3.5)
    ts = drive.texts()
    # 地图页面一定有的: 桩名、"用地图App打开"、底下的来源说明(这台桩有现场记录时是"位置来自现场记录…"并带图例, 没有时是"平台登记的位置…"但没有图例)
    src = [t for t in ts if '位置来自' in t or '平台登记的位置' in t]
    report(name in ts and any(t == '用地图App打开' for t in ts) and bool(src),
           '查看位置打开地图', src[:1] or ts[:4])
    close_overlay()
    rc, out = run('tests/emulator/home_rename.py', name, 'append:x')
    report(rc == 0 and name + 'x' in drive.texts(), '改名', out.replace('\n', ' ')[-100:])
    rc, out = run('tests/emulator/home_del.py', name + 'x')
    ts = drive.texts()
    report(rc == 0 and name + 'x' not in ts, '删除', out.replace('\n', ' ')[-100:])


def crashes():
    print('== 崩溃')
    crash = drive.sh('logcat', '-b', 'crash', '-d', '-v', 'brief')
    n = sum('com.jumpwang.evcharge' in l for l in crash.splitlines())
    anr = sum('ANR in com.jumpwang.evcharge' in l for l in drive.sh('logcat', '-d', '-v', 'brief', '-t', '30000').splitlines())
    report(n == 0 and anr == 0, '崩溃和 ANR', '崩溃 %d 条, ANR %d 条' % (n, anr))


STEPS = {'prepare': prepare, 'school': school, 'home': home, 'record': record, 'misc': misc, 'crashes': crashes}


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    names = list(STEPS) if sys.argv[1:] == ['all'] else sys.argv[1:]
    if not names or any(n not in STEPS for n in names):
        print(__doc__)
        return 1
    try:
        for n in names:
            STEPS[n]()
    except Stop as e:
        print('\n停下: %s' % e)
    print('\n结果: %s' % ('全部通过' if not any(bad) else '有 %d 项没通过' % sum(bad)))
    return 1 if any(bad) else 0


sys.exit(main())
