#!/usr/bin/env python3
"""在模拟器上验证 App 1.3.0 的"查询全部经由服务器"和重试规则(2026-11-30)。
前提: 模拟器已经启动; 本机的 tests/server/test_server.py(带模拟的平台)和 tests/server/fault_proxy.py 在另外两个终端里运行着。
脚本自己把调试版装进模拟器(先卸载旧的), 把服务器地址设成 http://10.0.2.2:18735/?key=selftest-key-0123456789(经过故障代理)。
每个场景: 设置故障 -> 操作 App -> 反复读界面上的文字、故障代理的日志、模拟平台的日志 -> 核对。
没有通过的项打印"失败", 最后打印 FAILED_CASES n; 没通过的场景截图到 tests/emulator/shots/retry_<场景>*.png。

用法(在项目根目录): python -I tests/app/retry_test.py [词]      只跑名字里带这个词的场景
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from xml.sax.saxutils import escape

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, 'tests', 'app'))
sys.path.insert(0, HERE)
import drive           # 操作模拟器、读界面上的文字
import prefs           # 改 App 的设置

ADB = drive.ADB
PKG = drive.PKG
APK = os.path.join(ROOT, 'android', 'app', 'build', 'outputs', 'apk', 'debug', 'app-debug.apk')
WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service').replace('\\', '/')
RELAY = 'http://10.0.2.2:18735/?key=selftest-key-0123456789'
LIST = json.load(open(os.path.join(ROOT, 'server', 'school_piles.json'), encoding='utf-8'))     # 全校名单: 仓库里的正本(测试服务启动时抄到运行目录)
N_PILES = len(LIST)                 # 1.3.1 起名单在服务器上维护, 全校页的台数就是它的长度
# 名单里放在默认位置(学校中心)的桩: 模拟平台的"附近设备"不返回它们(同真实的平台), 令牌服务每次向平台重新问概况之后按编号各补查 1 次
N_BYID = sum(1 for p in LIST if (p['lat'], p['lng']) == (39.96, 116.316))
SCHOOL_N = '共 %d 台' % N_PILES
LIST_FILE = WORK + '/server/school_piles.json'      # 测试服务读的名单文件(改它 = 服务器上换了名单)
# 装的应当是哪个版本: 从 build.gradle.kts 里读, 不在这里另写一份
_g = open(os.path.join(ROOT, 'android', 'app', 'build.gradle.kts'), encoding='utf-8').read()
EXPECT_NAME = re.search(r'[Vv]ersionName"\)\.orNull \?\: "([^"]+)"', _g).group(1)
EXPECT_V = 'versionCode=%s' % re.search(r'[Vv]ersionCode"\)\.orNull \?\: "(\d+)"', _g).group(1)
PLOG = WORK + '/fault_proxy.log'
MLOG = WORK + '/mock_platform.log'
STATUS, OVERVIEW = '/platform/chargingBike.do', '/platform/getNearDevice.do'
bad = 0
shots = set()
only = sys.argv[1] if len(sys.argv) > 1 else ''


def check(ok, name, detail=''):
    global bad
    bad += not ok
    print(('  ok  ' if ok else '  失败 ') + name, detail, flush=True)


def queue(*actions):
    open(WORK + '/fault_queue.txt', 'w', encoding='utf-8', newline='\n').write(''.join(a + '\n' for a in actions))


def mode(m):
    if m:
        open(WORK + '/fault_mode.txt', 'w', encoding='utf-8').write(m + '\n')
    elif os.path.exists(WORK + '/fault_mode.txt'):
        os.remove(WORK + '/fault_mode.txt')


def control(obj):
    open(WORK + '/mock_platform.control', 'w').write(json.dumps(obj))


def lines(path):
    try:
        return open(path, encoding='utf-8').read().splitlines()
    except OSError:
        return []


def mark(path):
    return len(lines(path))


def since(path, m):
    return lines(path)[m:]


def actions(log, api):
    """日志里问某个接口的请求, 按顺序列出 (动作, 结果)"""
    out = []
    for l in log:
        if api not in l:
            continue
        m = re.search(r'-> (\w+): ([^,]*?)(?:, |\d+ 毫秒|$)', l)
        out.append((m.group(1), m.group(2).strip()) if m else ('?', l[-40:]))
    return out


def texts():
    """界面上的文字。界面一直在动(转圈)时 uiautomator 偶尔读不成: 重试 3 次, 都不行就返回空(下一次再读)"""
    for _ in range(3):
        try:
            return drive.texts()
        except Exception:
            time.sleep(0.5)
    return []


def nodes():
    for _ in range(3):
        try:
            return drive.nodes()
        except Exception:
            time.sleep(0.5)
    return []


def ensure_home():
    """全校页开着就关掉, 回到首页"""
    for _ in range(3):
        if not any(n[1] == '关闭' for n in nodes()):
            return True
        try:
            drive.tapdesc('关闭')
        except Exception:
            pass
        time.sleep(1)
    return not any(n[1] == '关闭' for n in nodes())


def tap_desc(desc):
    try:
        return drive.tapdesc(desc)
    except Exception:
        return False


def tap_part(part):
    for _ in range(3):
        try:
            return drive.tap_part(part)
        except Exception:
            time.sleep(0.5)
    return None


def shot(name):
    key = (name,)
    if key in shots:
        return
    shots.add(key)
    try:
        drive.shot('retry_' + name)
    except Exception as e:      # 截图失败不影响测试结果
        print('   (截图失败: %r)' % e)


def wait_texts(pred, timeout):
    """反复读界面, 直到 pred(文字列表) 为真。返回 (那一时刻的文字列表, 用时秒); 超时返回 ([], 用时)"""
    t0 = time.time()
    last = []
    while time.time() - t0 < timeout:
        last = texts()
        if pred(last):
            return last, time.time() - t0
        time.sleep(0.2)
    return [], time.time() - t0


def watch(pred, timeout):
    """反复读界面直到 pred 为真或超时。返回 (期间见到的所有不同的文字, 用时秒, 最后是否满足)"""
    t0 = time.time()
    seen = set()
    ok = False
    while time.time() - t0 < timeout:
        ts = texts()
        seen.update(ts)
        if pred(ts):
            ok = True
            break
        time.sleep(0.2)
    return seen, time.time() - t0, ok


def wait_log(m, pred, timeout):
    """反复读故障代理的日志(第 m 行之后), 直到 pred 为真或超时。返回 (那段日志, 用时秒)"""
    t0 = time.time()
    log = since(PLOG, m)
    while time.time() - t0 < timeout:
        log = since(PLOG, m)
        if pred(log):
            break
        time.sleep(0.3)
    return log, time.time() - t0


def adb(*a):
    r = subprocess.run([ADB, *a], capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def fresh_prefs(extra=''):
    """停掉 App, 把它的设置整个换成只有服务器地址(和 extra 里写的项)。下次启动会预置 4 台桩"""
    drive.stop()
    prefs.write('<?xml version="1.0" encoding="utf-8" standalone="yes" ?>\n<map>\n'
                '    <string name="relayUrl">%s</string>\n%s</map>\n' % (escape(RELAY), extra))


def open_school():
    ensure_home()
    if not tap_part('全校充电桩'):
        return False
    return bool(drive.wait_text(SCHOOL_N, 20))


def cards_done(ts, visible=1):
    """首页: 屏幕上看得见的卡片都不在加载、没有在重试、没有失败, 并且至少有 visible 张显示出了空闲数。
    (模拟器一屏只放得下两三张卡片, 看不见的那几张这里管不到)"""
    return (sum(1 for t in ts if t.startswith('空闲 ') or t.startswith('已满 ')) >= visible
            and not any('正在重试' in t or '刷新失败' in t or '点击右上角刷新按钮' in t for t in ts))


def first_card_refresh():
    """首页第一张卡片的刷新按钮(屏幕上第一个说明是"刷新"的按钮)"""
    return tap_desc('刷新')


def retry_numbers(texts_):
    return sorted({int(m.group(1)) for t in texts_ for m in [re.search(r'正在重试（第 (\d+) 次', t)] if m})


def retry_reasons(texts_):
    return sorted({t.split('：', 1)[1] for t in texts_ if '正在重试' in t and '：' in t})


# ---------------- 场景 ----------------

def setup():
    drive.stop()
    adb('uninstall', PKG)
    rc, out = adb('install', '-r', APK)
    check(rc == 0, '安装调试版 %s' % EXPECT_NAME, out[-60:])
    v = drive.version()
    check(EXPECT_V in v, '装上的是 %s' % EXPECT_NAME, v)
    drive.launch(settle=1)           # 刚装好的 App 还没有自己的设置文件: 先启动一次, 等它把设置文件建出来
    for _ in range(60):
        try:
            prefs.read()
            break
        except SystemExit:
            time.sleep(0.5)
    drive.stop()
    # 旧版本存过平台令牌: 先放进两个假的, 启动后应当被清掉
    fresh_prefs('    <string name="openId">o-old-fake</string>\n    <string name="authorization">a-old-fake</string>\n'
                '    <long name="credUpdatedAt" value="1700000000000" />\n')


def s_start():
    m, mm = mark(PLOG), mark(MLOG)
    drive.launch(settle=1)
    # 冷启动要几秒才发请求: 先等故障代理看到启动时那 11 个请求(4 次按设备号查编号、4 次查状态、取现场记录、查新版本、取全校名单), 再看界面和设置
    log, el = wait_log(m, lambda log: (len(actions(log, 'getChargingBikeByQrCode.do')) >= 4 and len(actions(log, STATUS)) >= 4
                                       and any('GET /fixes' in l for l in log) and any('GET /app/latest' in l for l in log)
                                       and any('GET /piles' in l for l in log)), 60)
    a = actions(log, 'getChargingBikeByQrCode.do')
    check(len(a) == 4 and all(x == ('ok', '200') for x in a), '启动: 先按设备号查 GID, 4 次都是 200(经由服务器)', '%.1f 秒 %s' % (el, a))
    a = actions(log, STATUS)
    check(len(a) == 4 and all(x == ('ok', '200') for x in a), '启动: 再查 4 台的实时状态, 都是 200', str(a))
    ts, el = wait_texts(lambda ts: cards_done(ts, visible=2) and any(t == '%d 台' % N_PILES for t in ts), 30)
    check(len(ts) > 0, '启动后预置的桩显示出了空闲数(一屏看得见两三张; 4 台的请求都成功由上面两条证明)', '%.1f 秒' % el)
    if not ts:
        shot('start')
    check(any('GET /fixes' in l and 'ok: 200' in l for l in log) and any('GET /app/latest' in l and 'ok: 200' in l for l in log), '启动: 现场记录和版本信息也取到了', '')
    check(not any('GET /token' in l for l in log), 'App 没有再向服务器取令牌(GET /token 一次都没有)', '')
    check(actions(log, '/piles') == [('ok', '200')], '启动: 全校名单是从服务器取的(GET /piles 一次, 200); 首页入口写着 %d 台' % N_PILES,
          str(actions(log, '/piles')))
    xml = prefs.read()
    check('openId' not in xml and 'authorization' not in xml and 'credUpdatedAt' not in xml, '旧版本存在本机的令牌已被清掉', '')
    ml = [json.loads(l) for l in since(MLOG, mm)]
    check(len(ml) == 8 and all(l['authorization'] == 'a-test' and l['form'].get('openId') == 'o-test' for l in ml), '模拟平台收到 8 个请求, 带的都是令牌服务自己的令牌', str(len(ml)))


def s_card_refresh():
    """首页: 单张卡片刷新一次, 正常"""
    check(ensure_home(), '回到首页', '')
    wait_texts(lambda ts: cards_done(ts, visible=2), 30)      # 等启动时的那一批请求都结束
    m = mark(PLOG)
    check(first_card_refresh(), '首页: 点了第一张卡片的刷新', '')
    ts, el = wait_texts(cards_done, 20)
    a = actions(since(PLOG, m), STATUS)
    check(len(ts) > 0 and a == [('ok', '200')], '卡片刷新: 只发了 1 个状态请求, 成功', '%.1f 秒 %s' % (el, a))


def s_school():
    m = mark(PLOG)
    t0 = time.time()
    ok = open_school()
    check(ok, '全校页: 打开后显示"%s"' % SCHOOL_N, '%.1f 秒' % (time.time() - t0))
    if not ok:
        shot('school')
        return
    a = actions(since(PLOG, m), OVERVIEW)
    check(a == [('ok', '200')], '全校页只发了 1 个概况请求', str(a))
    ensure_home()


def s_retry_success():
    if not open_school():
        check(False, '全校页没有打开', '')
        return
    queue(*[OVERVIEW[1:] + ':' + a for a in ('503', 'close', 'truncate', '504')])
    m = mark(PLOG)
    t0 = time.time()
    tap_desc('刷新空闲数')
    seen, el, ok = watch(lambda ts: not any('正在重试' in t for t in ts) and time.time() - t0 > 3 and any(SCHOOL_N in t for t in ts), 45)
    nums = retry_numbers(seen)
    check(ok and el < 25, '4 次失败后第 5 次成功: 最终显示新的概况', '%.1f 秒' % el)
    check(3 in nums and 4 in nums and max(nums or [0]) == 4, '界面上写明了正在重试、第几次(读一次界面要 1~2 秒, 第 1、2 次各只停留 1、2 秒, 不要求一定读到)', str(nums))
    reasons = retry_reasons(seen)
    check(any('HTTP 504' in r for r in reasons) and any('没有收完服务器的回复' in r for r in reasons),
          '重试的那一行写了原因(第 3 次"没有收完服务器的回复"、第 4 次"HTTP 504"各停留 4 秒和 8 秒, 读到了; 第 1、2 次各只停留 1 秒和 2 秒, 不要求读到)', str(reasons)[:200])
    a = actions(since(PLOG, m), OVERVIEW)
    check([x[0] for x in a] == ['503', 'close', 'truncate', '504', 'ok'] and a[-1] == ('ok', '200'), '故障代理看到的: 503、断开、截断、504, 然后正常', str(a))
    check(actions(since(PLOG, m), '/fixes') == [('ok', '200')], '同时发的"取现场记录"没有受影响(故障只对概况接口生效)', '')
    if not ok:
        shot('retry_success')
    ensure_home()


def s_429():
    if not open_school():
        check(False, '全校页没有打开', '')
        return
    queue(OVERVIEW[1:] + ':429')
    m = mark(PLOG)
    t0 = time.time()
    tap_desc('刷新空闲数')
    ts, el = wait_texts(lambda ts: any('故意回 429' in t and '刷新失败' in t for t in ts), 15)
    check(len(ts) > 0 and el < 6, '429: 很快就显示服务器给的原因, 不重试', '%.1f 秒' % el)
    check(not any('正在重试' in t for t in ts), '429: 界面上没有出现"正在重试"', '')
    a = actions(since(PLOG, m), OVERVIEW)
    check(a == [('429', '已回')], '429: 只发了 1 个请求', str(a))
    if not ts:
        shot('429')
    ensure_home()


def s_code02():
    if not open_school():
        check(False, '全校页没有打开', '')
        return
    time.sleep(10.5)                   # 打开全校页时刚取过一次概况, 服务器上缓存 10 秒: 等它过期, 这次刷新才会真的去问模拟平台
    control({'code': '02'})
    m, mm = mark(PLOG), mark(MLOG)
    tap_desc('刷新空闲数')
    ts, el = wait_texts(lambda ts: any('令牌已过期' in t and '刷新失败' in t for t in ts), 15)
    control({})
    check(len(ts) > 0 and el < 6, '平台回 code 02: 显示"服务器上的令牌已过期", 不重试', '%.1f 秒 %s' % (el, [t[:40] for t in ts if '令牌' in t][:1]))
    check(not any('正在重试' in t for t in ts), 'code 02: 界面上没有出现"正在重试"', '')
    a = actions(since(PLOG, m), OVERVIEW)
    check(a == [('ok', '200')], 'code 02: 只发了 1 个请求(HTTP 200, 平台的 code 在里面)', str(a))
    check(len(since(MLOG, mm)) == 1, '模拟平台只被问了 1 次(令牌没换, 服务器没有再试)', str(len(since(MLOG, mm))))
    if not ts:
        shot('code02')
    ensure_home()


def s_limit45():
    if not open_school():
        check(False, '全校页没有打开', '')
        return
    mode('hang')
    m = mark(PLOG)
    t0 = time.time()
    tap_desc('刷新空闲数')
    seen, el, ok = watch(lambda ts: any('45 秒上限' in t for t in ts), 75)
    mode(None)
    check(ok and 43 <= el <= 52, '一直不回应: 45 秒上限处停下并写明原因', '%.1f 秒' % el)
    check(1 in retry_numbers(seen) and 2 in retry_numbers(seen), '等待期间重试过(界面上一共看到第 1、2 次)', str(retry_numbers(seen)))
    check(any('已到 45 秒上限' in t for t in seen), '原因里写了"已到 45 秒上限"', str([t for t in seen if '上限' in t][:1]))
    a = actions(since(PLOG, m), OVERVIEW)
    check([x[0] for x in a] == ['hang'] * 3, '故障代理看到 3 个概况请求都挂着没回(第 3 个在 45 秒处被 App 掐断)', str(a))
    cut = [float(x) for x in re.findall(r'App 在 ([\d.]+) 秒后断开', '\n'.join(since(PLOG, m)))]
    check(len(cut) >= 3 and cut[0] > 14 and cut[1] > 14, '前两次是 App 等满 15 秒读超时后自己断开的(第三次在 45 秒处被掐断, 由上面那条"原因里写了 45 秒上限"证明)', str(cut))
    if not ok:
        shot('limit45')
    ensure_home()


def s_cancel():
    check(ensure_home(), '回到首页', '')
    wait_texts(cards_done, 20)
    queue(STATUS[1:] + ':hang', STATUS[1:] + ':ok')
    m = mark(PLOG)
    t_tap1 = time.time()
    check(first_card_refresh(), '首页: 点了第一张卡片的刷新', '')
    time.sleep(2.5)
    ts = texts()
    check(not any('正在重试' in t for t in ts), '第一个请求挂着的时候还没有开始重试', '')
    tap_desc('刷新')
    t_tap2 = time.time()
    time.sleep(3)
    log = since(PLOG, m)
    cut = [float(x) for x in re.findall(r'App 在 ([\d.]+) 秒后断开', '\n'.join(log))]
    check(len(cut) >= 1 and cut[0] < 14 and cut[0] <= (t_tap2 - t_tap1) + 1.5,
          '再次点刷新(第一次点之后 %.1f 秒点的, 中间读界面要几秒): 挂着的第一个请求立刻被取消(%.1f 秒时断开, 没有等到 15 秒超时)'
          % (t_tap2 - t_tap1, cut[0] if cut else -1), str(cut))
    a = actions(log, STATUS)
    check(('ok', '200') in a and a[-1] == ('ok', '200'), '第二个请求正常完成', str(a))
    time.sleep(4)
    a2 = actions(since(PLOG, m), STATUS)
    check(a2 == a, '之后 4 秒内没有再发请求(第一个请求被取消后不会再来一次重试)', str(a2))
    ts = texts()
    check(cards_done(ts), '界面上没有重试提示, 也没有失败提示', str([t[:40] for t in ts if '重试' in t or '失败' in t][:2]))


def s_refuse():
    check(ensure_home(), '回到首页', '')
    wait_texts(cards_done, 20)
    # "拒绝连接"模式: 新连接一建立就被断开, App 手里已有的保持连接上来请求时也被断开, 所以每次重试都要新建连接、都会被拒绝
    mode('refuse')
    m = mark(PLOG)
    t_tap = time.time()
    check(first_card_refresh(), '首页: 点了第一张卡片的刷新', '')
    t_tap = time.time()                       # 点下去的时刻(点之前要读一次界面, 所以放在点之后记)
    # 6.5 秒后恢复(定时器): 读界面一次要 1~2 秒, 不能靠 sleep, 不然重试的过程已经过去了才去看界面。
    # 第 3 次重试最早在点下去 3.5 秒左右发出、停留 4 秒, 6.5 秒恢复保证它一定被拒绝、界面上一定读得到"第 3 次"
    threading.Timer(6.5, lambda: mode(None)).start()
    seen, el, ok = watch(lambda ts: cards_done(ts) and time.time() - t_tap > 7, 40)
    nums = retry_numbers(seen)
    check(ok, '连不上(新连接一建立就断开): 重试; 6.5 秒后恢复, 之后的重试成功', '%.1f 秒 %s' % (el, nums))
    # 读一次界面要 1~2 秒, 停留 2 秒的那一行偶尔会跨过去(2026-12-02 读到了第 1、3 次, 漏了第 2 次, 而代理日志证明三次重试都发了):
    # 要求一定读得到停留 4 秒的第 3 次, 并且至少还读到一条
    check(3 in nums and len(nums) >= 2, '界面上写了正在重试、第几次(至少两条, 其中一定有停留 4 秒的第 3 次)', str(nums))
    log = since(PLOG, m)
    check(any('refuse' in l for l in log) and actions(log, STATUS)[-1] == ('ok', '200'), '故障代理看到: 先断开、再拒绝几次, 最后一次 200', str([l.split('-> ')[-1][:30] for l in log if STATUS in l or 'refuse' in l]))
    if not ok:
        shot('refuse')


def s_502():
    if not open_school():
        check(False, '全校页没有打开', '')
        return
    time.sleep(10.5)                   # 服务器上概况的缓存留 10 秒: 先等它过期, 这次刷新才会真的去问模拟平台
    control({'close': True})
    m, mm = mark(PLOG), mark(MLOG)

    # 模拟平台在故障代理看到第 3 个 502 之后再恢复(后台线程等日志, 不按估好的时间): App 前 3 次请求只能拿到 502, 第 4 次成功
    def recover():
        wait_log(m, lambda log: [x[1] for x in actions(log, OVERVIEW)] == ['502'] * 3, 30)
        control({})

    threading.Thread(target=recover, daemon=True).start()
    tap_desc('刷新空闲数')
    # 界面从点下去那一刻就开始读: "正在重试"的每一行只停留 1~4 秒, 读一次界面要 1~2 秒, 中间不能先睡一会儿再看
    # (2026-11-30 原先点完先睡 6.5 秒再看, 那时第 3 次重试只剩 1 秒多, 读不到, 误报过一次)

    def done(ts):                   # 读到的必须是真实的界面(有 SCHOOL_N)、不在重试、并且日志里概况接口已经以 200 结束
        return (bool(ts) and any(SCHOOL_N in t for t in ts)
                and not any('正在重试' in t or '刷新失败' in t for t in ts)
                and actions(since(PLOG, m), OVERVIEW)[-1:] == [('ok', '200')])

    seen, el, ok = watch(done, 40)
    reasons = retry_reasons(seen)
    check(ok, '平台不通(模拟平台断开连接): 服务器回 502, App 重试; 平台恢复后成功', '%.1f 秒 %s' % (el, sorted(retry_numbers(seen))))
    check(reasons and all('HTTP 502' in r for r in reasons), '重试的那一行写了"服务器返回异常，HTTP 502"(读到的每一行都是)', str(reasons)[:120])
    a = actions(since(PLOG, m), OVERVIEW)
    check([x[1] for x in a] == ['502'] * 3 + ['200'], 'App 收到 502、502、502, 第 4 次 200: 看到 502 才重试', str(a))
    ml = since(MLOG, mm)
    # 3 个 502 各 2 次(服务器立刻重试过一次) + 最后成功 1 次 = 7; 成功之后服务器对名单里附近查询没有的桩按编号各补查 1 次
    check(len(ml) == 7 + N_BYID, '模拟平台收到 7 个请求: 每个 502 背后是服务器立刻重试过一次(2 个), 最后成功 1 个; 之后补查 %d 次' % N_BYID, str(len(ml)))
    if not ok:
        shot('502')
    ensure_home()


def s_no_server():
    ensure_home()
    fresh_prefs()
    prefs.write(prefs.read().replace('<string name="relayUrl">%s</string>' % RELAY, '<string name="relayUrl"></string>'))
    m = mark(PLOG)
    drive.launch(settle=1)
    ts, el = wait_texts(lambda ts: sum(1 for t in ts if '还没有填服务器地址' in t) >= 4, 20)
    check(len(ts) > 0, '还没有填服务器地址: 每张卡片都写明要去设置里填写', '%.1f 秒' % el)
    check(since(PLOG, m) == [], '没有配置地址时一个请求都没有发', str(len(since(PLOG, m))))
    if not ts:
        shot('no_server')
    drive.stop()
    fresh_prefs()
    drive.launch(settle=1)
    wait_texts(cards_done, 30)


def cold_start():
    """停掉 App 再启动(冷启动), 等首页的卡片显示出状态。返回故障代理日志的标记"""
    drive.stop()
    m = mark(PLOG)
    drive.launch(settle=1)
    wait_texts(lambda ts: cards_done(ts, visible=2), 40)
    return m


def open_school_page():
    ensure_home()
    return tap_part('全校充电桩')


def s_piles_304():
    """取到过一次名单之后再冷启动: App 带着手里那份的版本去问, 名单没有变, 服务器回 304(没有正文)"""
    m = cold_start()
    log, el = wait_log(m, lambda log: any('GET /piles' in l for l in log), 30)
    line = [l for l in log if 'GET /piles' in l]
    check(len(line) == 1 and '-> ok: 304' in line[0] and '应答 0 字节' in line[0],
          '取到过名单之后再冷启动: 带着版本去问(GET /piles 一次), 服务器回 304、没有正文', str(line)[:110])
    check(bool(open_school_page()), '打开全校页', '')
    ts, el = wait_texts(lambda ts: any(SCHOOL_N in t for t in ts), 20)
    check(len(ts) > 0 and not any('名单没有' in t for t in ts), '304 之后名单还在, 页面上没有"没有取到/没有更新"的提示', '%.1f 秒' % el)
    ensure_home()


def s_piles_changed():
    """服务器上换了名单(没有发新安装包): 下一次冷启动拿到的是新名单, 全校页按新名单显示"""
    three = sorted(LIST, key=lambda p: p['name'])[:3]
    gone = LIST[-1]['name']           # 新名单里没有的一台
    backup = open(LIST_FILE, 'rb').read()
    try:
        open(LIST_FILE, 'w', encoding='utf-8', newline='\n').write(json.dumps(three, ensure_ascii=False, indent=1) + '\n')
        m = cold_start()
        log, el = wait_log(m, lambda log: any('GET /piles' in l and 'ok: 200' in l for l in log), 30)
        check(any('GET /piles' in l and 'ok: 200' in l for l in log), '服务器上的名单换了: 冷启动时 GET /piles 回 200(整份新名单)', '%.1f 秒' % el)
        ts, el = wait_texts(lambda ts: any(t == '3 台' for t in ts), 20)
        check(len(ts) > 0, '首页入口写的是新名单的台数(3 台)', '%.1f 秒' % el)
        check(bool(open_school_page()), '打开全校页', '')
        ts, el = wait_texts(lambda ts: any('共 3 台' in t for t in ts), 20)
        check(len(ts) > 0 and not any(gone in t for t in ts), '全校页按新名单显示: "共 3 台", 名单外的桩不在了',
              '%.1f 秒 %s' % (el, [t for t in ts if '共 ' in t][:1]))
        ensure_home()
    finally:
        open(LIST_FILE, 'wb').write(backup)
    # 名单换回来了: 再冷启动一次, 拿到的又是完整的名单
    m = cold_start()
    wait_log(m, lambda log: any('GET /piles' in l and 'ok: 200' in l for l in log), 30)
    ts, el = wait_texts(lambda ts: any(t == '%d 台' % N_PILES for t in ts), 20)
    check(len(ts) > 0, '名单换回来之后再冷启动: 又是 %d 台' % N_PILES, '%.1f 秒' % el)


def s_piles_stale():
    """本机有上一次的名单, 这一次取不到: 全校页照常显示上一次的名单, 顶部写明"没有更新"和原因; 恢复后点"重试"就好了"""
    queue(*['piles:close'] * 6)          # 第一次加 5 次重试都失败(连接被断开)
    m = cold_start()
    log, el = wait_log(m, lambda log: len(actions(log, '/piles')) >= 6, 60)
    a = actions(log, '/piles')
    check(len(a) == 6 and all(x == ('close', '断开连接') for x in a), '取名单失败时按规则重试: 一共 6 个请求都被断开', '%.1f 秒 %s' % (el, str(a)[:60]))
    check(bool(open_school_page()), '打开全校页', '')
    ts, el = wait_texts(lambda ts: any('全校名单没有更新' in t and '已重试 5 次' in t for t in ts) and any(SCHOOL_N in t for t in ts), 20)
    check(len(ts) > 0, '全校页: 照常显示上一次的名单(%s), 顶部写明"全校名单没有更新"和原因(已重试 5 次)' % SCHOOL_N,
          '%.1f 秒 %s' % (el, [t[:60] for t in ts if '名单没有更新' in t][:1]))
    queue()
    # 按文字精确等于"重试"去找按钮: 提示那一行写着"已重试 5 次", 也含"重试"两个字, 按"包含"去找会点到提示文字
    # (2026-12-02 第 c 轮就是这样点空的, 代理日志里点按之后没有任何请求)
    check(bool(drive.tap('重试')), '点了"重试"按钮', '')
    ts, el = wait_texts(lambda ts: any(SCHOOL_N in t for t in ts) and not any('名单没有更新' in t or '正在重试' in t for t in ts), 30)
    # 本机这份名单就是最新的: 重试时带着版本去问, 服务器回 304(不是 200), 提示消失、名单还在
    # (2026-12-02 第一次正式跑时这里写的是要求 200, 判了不符合; 界面对、日志也对, 错的是这一行预期)
    check(len(ts) > 0 and actions(since(PLOG, m), '/piles')[-1] == ('ok', '304'), '重试之后: 服务器回 304(名单没有变), 提示消失, 名单还在',
          '%.1f 秒 %s' % (el, str(actions(since(PLOG, m), '/piles')[-1:])))
    ensure_home()


def s_piles_fail_first():
    """本机还没有名单(新装的 App), 取名单一直失败: 全校页写明"没有取到"和原因, 给"重试"; 恢复后点重试拿到名单"""
    ensure_home()
    drive.stop()
    xml = prefs.read()
    xml = re.sub(r'\s*<string name="schoolPiles">.*?</string>', '', xml, flags=re.S)
    xml = re.sub(r'\s*<long name="schoolPilesAt" value="\d+" />', '', xml)
    prefs.write(xml)
    queue(*['piles:503'] * 6)
    m = mark(PLOG)
    drive.launch(settle=1)
    log, el = wait_log(m, lambda log: len(actions(log, '/piles')) >= 6, 60)
    check(bool(open_school_page()), '打开全校页', '')
    ts, el = wait_texts(lambda ts: any('全校名单没有取到' in t and '已重试 5 次' in t and 'HTTP 503' in t for t in ts), 20)
    check(len(ts) > 0 and not any(SCHOOL_N in t or '没有匹配' in t for t in ts),
          '本机还没有名单、服务器一直回 503: 全校页写明"全校名单没有取到"、原因(已重试 5 次, HTTP 503), 没有台数、没有"没有匹配"',
          '%.1f 秒 %s' % (el, [t[:70] for t in ts if '名单没有取到' in t][:1]))
    queue()
    # 按文字精确等于"重试"去找按钮: 提示那一行写着"已重试 5 次", 也含"重试"两个字, 按"包含"去找会点到提示文字
    # (2026-12-02 第 c 轮就是这样点空的, 代理日志里点按之后没有任何请求)
    check(bool(drive.tap('重试')), '点了"重试"按钮', '')
    ts, el = wait_texts(lambda ts: any(SCHOOL_N in t for t in ts) and not any('名单没有取到' in t or '正在重试' in t for t in ts), 30)
    check(len(ts) > 0, '重试之后取到了名单: 全校页显示 %s' % SCHOOL_N, '%.1f 秒' % el)
    ensure_home()


SCENARIOS = [('start', s_start), ('card_refresh', s_card_refresh), ('school', s_school), ('retry_success', s_retry_success),
             ('429', s_429), ('code02', s_code02), ('limit45', s_limit45), ('cancel', s_cancel), ('refuse', s_refuse),
             ('502', s_502),
             ('piles_304', s_piles_304), ('piles_changed', s_piles_changed), ('piles_stale', s_piles_stale), ('piles_fail_first', s_piles_fail_first),
             ('no_server', s_no_server)]

setup()
for name, fn in SCENARIOS:
    if only and only not in name:
        continue
    print('== %s  (%s)' % (name, time.strftime('%H:%M:%S')), flush=True)
    mode(None); queue(); control({})
    if only and name not in ('start', 'no_server'):
        # 单独跑一个场景时 App 还没有启动(启动场景负责启动它): 先启动并等启动时那一批请求结束
        drive.launch(settle=1)
        wait_texts(lambda ts: cards_done(ts) or any(SCHOOL_N in t for t in ts), 40)
    try:
        fn()
    except Exception as e:
        check(False, '场景 %s 没有跑完' % name, '%r' % e)
        shot(name + '_crash')
mode(None); queue(); control({})
print('FAILED_CASES', bad)
sys.exit(1 if bad else 0)
