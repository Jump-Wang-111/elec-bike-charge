#!/usr/bin/env python3
"""在模拟器上验证"扫码添加充电桩"认两种码(App 1.3.2): 设备码(链接里 q=)和插口码(链接里 c=)。
走的是用户真实走的路: 首页"添加充电桩" -> 从相册选一张二维码的照片 -> App 解码 -> "添加"时经服务器向平台核实 -> 卡片出现、显示状态。
每一步都到三处核对: 界面上的文字、App 的设置文件里存的记录、模拟平台收到的查询(tests/app/mock_platform.log)。

前提: 模拟器已启动, 装着要测的版本; 本机的测试服务(tests/server/test_server.py)和故障代理(tests/server/fault_proxy.py)在运行,
App 的服务器地址是 http://10.0.2.2:18735/?key=selftest-key-0123456789; 测试用的二维码图片已经生成(tests/app/qr_images.py)。
相册: 每个用例之前先把测试用的图片从相册里删掉, 只推进这一张, 系统的选图界面里最新的照片排在第一个。
用例(每个都从冷启动开始):
  1 真实的照片   用户师弟拍的第二食堂的照片(暗、码小; 文件不在时如实写"跳过")
  2 插口码       生成的 c= 码 -> "识别成功：插口码 …(对应一台充电桩)" -> 添加 -> 卡片"理工大学第二食堂"
  3 设备码       生成的 q= 码 -> "识别成功：设备码 …" -> 添加 -> 卡片是对应的那台
  4 重复添加     已经加过的插口码再扫一次: 提示"这台充电桩已经加过了", 不能再添加
  5 平台不认识   平台回"设备未注册": 对话框里写明, 没有添加
  6 不是充电桩的二维码: 提示"不是充电桩二维码（或没识别出来）"
  7 启动时解析   设置里只有一条记录: 插口码、没有编号 -> 启动后按插口码解析, 卡片显示状态
  8 旧格式的记录 记录里没有"码的类型"这一项(1.3.2 之前存的) -> 照旧当设备码解析
用法(在项目根目录): python -I tests/app/qr_test.py
退出码: 0 全部符合; 1 有不符合的。截图存在 tests/emulator/shots/qr_*.png
"""
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from xml.sax.saxutils import escape

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, 'tests', 'app'))
sys.path.insert(0, HERE)
import drive
import prefs
import qr_images

WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service').replace('\\', '/')
MLOG = WORK + '/mock_platform.log'
RELAY = 'http://10.0.2.2:18735/?key=selftest-key-0123456789'
LINK = 'http://wx.99cda.com/cda-wx/wb.do?w=gh_9221e49e6f4a&'
QR_C, QR_C_GID, QR_C_NAME = '0000000000054473', 'FFFF000102048259', '理工大学第二食堂'
# 预置的 4 台之一(信息科学实验楼南侧)。模拟平台对设备码给的编号是按码算出来的(真实的对应关系只有真实的平台知道),
# 名字是"模拟的桩 加编号末 6 位"(见 mock_platform.py); 这里按同样的算法算出期望值
QR_D = '0400000000013703'
QR_D_GID = 'FFFF' + format(int(QR_D) & 0xFFFFFFFFFFFF, '012X')
QR_D_NAME = '模拟的桩 ' + QR_D_GID[-6:]
bad = 0
skipped = []


def check(ok, name, detail=''):
    global bad
    bad += (not ok)
    print(('  ok  ' if ok else '  失败 ') + name, detail, flush=True)


def nodes():
    for _ in range(3):                   # 界面在动时 uiautomator 偶尔读不成: 重试
        try:
            return drive.nodes()
        except Exception:
            time.sleep(0.5)
    return []


def texts():
    return [n[0] for n in nodes() if n[0]]


def wait(pred, timeout, step=1.0):
    """反复读界面(pred 收到文字列表), 直到 pred 为真。返回 (那一时刻的文字列表, 用时秒); 超时返回 ([], 用时)"""
    t0 = time.time()
    last = []
    while time.time() - t0 < timeout:
        last = texts()
        if pred(last):
            return last, time.time() - t0
        time.sleep(step)
    return [], time.time() - t0


def focus():
    return drive.sh('dumpsys', 'window', '|', 'grep', '"mCurrentFocus"', '|', 'cut', '-c1-140')


def card_texts(name):
    """首页上名字是 name 的那张卡片区域里的状态文字(空闲 N/M、已满 M); 卡片不在屏幕上返回 None"""
    ns = nodes()
    head = [n for n in ns if n[0] == name]
    if not head:
        return None
    y = head[0][3]
    btns = sorted(n[3] for n in ns if n[1] == '刷新' and n[3] >= y - 80)
    y2 = btns[1] if len(btns) > 1 else 10 ** 6
    region = [n[0] for n in ns if y - 80 <= n[3] < y2 - 80]
    return [t for t in region if t.startswith(('空闲 ', '已满 '))], [t for t in region if '失败' in t or '正在重试' in t or '点右上角刷新' in t]


def set_stations(stations):
    """把 App 的桩列表换成 stations(字典的列表), 别的设置不动。App 要先停掉"""
    t = prefs.read()
    line = '<string name="stations">%s</string>' % escape(json.dumps(stations, ensure_ascii=False))
    if '<string name="stations">' in t:
        t = re.sub(r'<string name="stations">.*?</string>', lambda m: line, t, flags=re.S)
    else:
        t = t.replace('</map>', '    ' + line + '\n</map>')
    prefs.write(t)


def stations():
    """App 的桩列表(字典的列表)"""
    m = re.search(r'<string name="stations">(.*?)</string>', prefs.read(), re.S)
    return json.loads(html.unescape(m.group(1))) if m else None


def mark_log():
    """模拟平台日志现在的行数(之后只看新增的)"""
    try:
        return sum(1 for l in open(MLOG, encoding='utf-8') if l.strip())
    except OSError:
        return 0


def qr_calls(m):
    """日志里第 m 行之后, 模拟平台收到的扫码查询: [(类型, 码), ...]"""
    out = []
    try:
        lines = [l for l in open(MLOG, encoding='utf-8') if l.strip()]
    except OSError:
        return out
    for l in lines[m:]:
        try:
            o = json.loads(l)
        except ValueError:
            continue
        if o.get('api') == 'getChargingBikeByQrCode.do':
            out.append((o['form'].get('qrCodeType'), o['form'].get('qrCode')))
    return out


def adb(*a):
    r = subprocess.run([drive.ADB, '-s', 'emulator-5554', *a], capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def only_photo(name):
    """相册里只留这一张测试图片(先删掉全部测试图片和它们在相册里的记录, 再推进这一张), 返回它的本机路径"""
    names = list(qr_images.FILES) + ['real_photo.jpg']
    wheres = ','.join("'%s'" % n for n in names)
    adb('shell', 'content', 'delete', '--uri', 'content://media/external/images/media', '--where', '_display_name IN (%s)' % wheres)
    adb('shell', 'rm', '-f', *['/sdcard/Pictures/' + n for n in names])
    local = qr_images.path(name)
    rc, out = adb('push', local, '/sdcard/Pictures/' + name)
    assert rc == 0, out
    adb('shell', 'am', 'broadcast', '-a', 'android.intent.action.MEDIA_SCANNER_SCAN_FILE', '-d', 'file:///sdcard/Pictures/' + name)
    for _ in range(20):
        rc, out = adb('shell', 'content', 'query', '--uri', 'content://media/external/images/media', '--projection', '_display_name')
        if name in out and not any(n in out for n in names if n != name):
            return local
        time.sleep(0.5)
    raise SystemExit('相册里没有及时出现 %s(或别的测试图片没有删掉): %s' % (name, out[-300:]))


def pick_photo():
    """在系统的选图界面里点最新的那张"""
    ts, el = wait(lambda ts: any('添加充电桩' == t for t in ts), 20)
    check(bool(drive.tap('添加充电桩')), '打开"添加充电桩"对话框', '')
    check(bool(drive.tap_part('从相册选择二维码照片')), '点了"从相册选择二维码照片"', '')
    t0 = time.time()
    while time.time() - t0 < 20 and 'photopicker' not in focus().lower():
        time.sleep(0.5)
    check('photopicker' in focus().lower(), '系统的选图界面出现了', '%.1f 秒' % (time.time() - t0))
    hit = []
    for _ in range(20):
        hit = [n for n in nodes() if n[1].startswith('Photo taken on')]
        if hit:
            break
        time.sleep(0.5)
    check(bool(hit), '选图界面里有照片', '')
    if hit:
        drive.sh('input', 'tap', str(hit[0][2]), str(hit[0][3]))


def decoded(kind, code):
    """对话框里"识别成功"的那一行应当是什么"""
    return '识别成功：插口码 %s（对应一台充电桩）' % code if kind == 'channel' else '识别成功：设备码 %s' % code


def wait_card(name, timeout=40):
    """等首页上这张卡片显示出状态。返回 (状态文字列表, 问题文字列表, 用时)"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        c = card_texts(name)
        if c and c[0] and not c[1]:
            return c[0], c[1], time.time() - t0
        time.sleep(1)
    c = card_texts(name) or ([], ['卡片不在屏幕上'])
    return c[0], c[1], time.time() - t0


def case_add(title, image, kind, code, expect, stations=None):
    """从相册选图、识别、添加。expect(kind, code, 日志标记) 里做这个用例自己的核对。
    stations 不是 None 时先把 App 的桩列表换成它(None = 沿用上一个用例留下的)"""
    print('== ' + title)
    drive.stop()
    if stations is not None:
        set_stations(stations)
    only_photo(image)
    m = mark_log()
    drive.launch(settle=1)
    wait(lambda ts: any(t == '添加充电桩' for t in ts), 40)
    pick_photo()
    ts, el = wait(lambda ts: any('识别成功' in t or '不是充电桩' in t for t in ts), 40)
    check(len(ts) > 0, '照片选回 App 之后 30 秒内对话框给出了识别结果', '%.1f 秒 %s' % (el, [t for t in ts if '识别' in t or '不是' in t][:1]))
    if not ts:
        drive.shot('qr_fail_' + title[:6])
        return
    expect(kind, code, m)
    drive.shot('qr_' + title[:6])


def expect_added(name, gid, kind, code):
    """核对: 识别的文字、"添加"之后卡片、设置里的记录、模拟平台收到的查询"""
    def f(kind_, code_, m):
        check(decoded(kind, code) in texts(), '对话框里写着"识别成功：%s %s"' % ('插口码' if kind == 'channel' else '设备码', code), '')
        check(bool(drive.tap('添加')), '点了"添加"', '')
        st, prob, el = wait_card(name)
        check(bool(st) and not prob, '首页出现了卡片"%s", 显示出了状态' % name, '%.1f 秒 %s %s' % (el, st[:1], prob[:1]))
        rec = [s for s in (stations() or []) if s.get('qrDevice') == code]
        check(len(rec) == 1 and rec[0].get('qrType') == kind and rec[0].get('gid') == gid and rec[0].get('operatorId') == '100664' and rec[0].get('name') == name,
              '设置里的记录: 码、码的类型(%s)、解析出的编号和运营商、自动取的名字' % kind, str({k: rec[0].get(k) for k in ('qrDevice', 'qrType', 'gid', 'operatorId', 'name')} if rec else None))
        calls = qr_calls(m)
        check(calls and all(c == (kind, code) for c in calls) and len(calls) == 2, '模拟平台收到 2 次扫码查询(对话框核实一次、刷新一次), 类型都是 %s' % kind, str(calls))
    return f


def main():
    print('装的是: %s' % ' '.join(drive.version().split()))
    t = prefs.read()
    r = re.search(r'<string name="relayUrl">([^<]*)', t)
    check(r and html.unescape(r.group(1)) == RELAY, 'App 的服务器地址指向故障代理(测试服务)', '')
    real = qr_images.path('real_photo.jpg')
    # 1 真实的照片
    if os.path.exists(real):
        case_add('1 真实的照片(师弟拍的)', 'real_photo.jpg', 'channel', QR_C, expect_added(QR_C_NAME, QR_C_GID, 'channel', QR_C), stations=[])
    else:
        skipped.append('1 真实的照片: 文件不在(%s)' % real)
        print('== 1 真实的照片: 跳过, 文件不在')
    # 2 插口码
    case_add('2 生成的插口码', 'qr_channel.png', 'channel', QR_C, expect_added(QR_C_NAME, QR_C_GID, 'channel', QR_C), stations=[])
    # 3 设备码
    case_add('3 生成的设备码', 'qr_device.png', 'device', QR_D, expect_added(QR_D_NAME, QR_D_GID, 'device', QR_D), stations=[])
    # 4 重复添加: 上一例的记录还在, 再扫同一个设备码
    def expect_dup(kind_, code_, m):
        check(decoded(kind_, code_) in texts() and any('这台充电桩已经加过了' in t and QR_D_NAME in t for t in texts()), '再扫已经加过的码: 提示"这台充电桩已经加过了：「%s」"' % QR_D_NAME,
              str([t for t in texts() if '已添加' in t][:1]))
        ns = nodes()
        add = [n for n in ns if n[0] == '添加']
        # 不能再添加: 点"添加"没有任何效果(记录数不变、对话框还在)
        n0 = len(stations() or [])
        if add:
            drive.sh('input', 'tap', str(add[0][2]), str(add[0][3]))
        time.sleep(3)
        check(len(stations() or []) == n0 and any(t == '添加充电桩' for t in texts()), '这时的"添加"按钮不起作用: 没有新记录, 对话框还在', '')
    case_add('4 重复添加', 'qr_device.png', 'device', QR_D, expect_dup)
    # 5 平台不认识的插口码
    def expect_unknown(kind_, code_, m):
        check(decoded(kind_, code_) in texts(), '识别出了插口码', '')
        n0 = len(stations() or [])
        check(bool(drive.tap('添加')), '点了"添加"', '')
        ts, el = wait(lambda ts: any('没能通过平台核实这个码' in t for t in ts), 30)
        check(any('没能通过平台核实这个码' in t and '设备未注册' in t for t in ts), '对话框里写明"没能通过平台核实这个码（设备未注册）"', '%.1f 秒 %s' % (el, [t for t in ts if '找不到这台充电桩' in t][:1]))
        check(len(stations() or []) == n0, '没有添加', '')
        calls = qr_calls(m)
        check(calls == [('channel', '0000000000000001')], '模拟平台收到 1 次扫码查询, 类型 channel', str(calls))
        drive.sh('input', 'keyevent', '4')            # 关掉对话框
    case_add('5 平台不认识的插口码', 'qr_channel_unknown.png', 'channel', '0000000000000001', expect_unknown, stations=[])
    # 6 不是充电桩的二维码
    def expect_not(kind_, code_, m):
        check(any('不是充电桩二维码' in t for t in texts()), '提示"不是充电桩二维码（或没识别出来）"', str([t for t in texts() if '不是' in t][:1]))
        check(qr_calls(m) == [], '没有向服务器发查询', '')
        drive.sh('input', 'keyevent', '4')
    case_add('6 不是充电桩的二维码', 'qr_other.png', None, None, expect_not, stations=[])
    # 7 启动时按插口码解析
    print('== 7 启动时解析(记录里只有插口码, 没有编号)')
    drive.stop()
    set_stations([{'id': 11, 'name': '充电桩4473号', 'qrDevice': QR_C, 'qrType': 'channel'}])
    m = mark_log()
    drive.launch(settle=1)
    st, prob, el = wait_card(QR_C_NAME)
    check(bool(st) and not prob, '启动后按插口码解析出编号, 卡片"%s"显示出状态' % QR_C_NAME, '%.1f 秒 %s %s' % (el, st[:1], prob[:1]))
    rec = (stations() or [{}])[0]
    check(rec.get('gid') == QR_C_GID and rec.get('operatorId') == '100664' and rec.get('qrType') == 'channel' and rec.get('deviceName') == QR_C_NAME,
          '设置里的记录补上了编号、运营商、平台上的名字; 码的类型还是 channel', str({k: rec.get(k) for k in ('qrDevice', 'qrType', 'gid', 'operatorId', 'deviceName')}))
    calls = qr_calls(m)
    check(calls == [('channel', QR_C)], '模拟平台收到 1 次扫码查询, 类型 channel', str(calls))
    # 8 旧格式的记录(没有"码的类型"这一项)
    print('== 8 旧格式的记录(1.3.2 之前存的, 没有"码的类型")')
    drive.stop()
    set_stations([{'id': 12, 'name': '充电桩3703号', 'qrDevice': QR_D}])
    m = mark_log()
    drive.launch(settle=1)
    st, prob, el = wait_card(QR_D_NAME)
    check(bool(st) and not prob, '照旧当设备码解析, 卡片"%s"显示出状态' % QR_D_NAME, '%.1f 秒 %s %s' % (el, st[:1], prob[:1]))
    rec = (stations() or [{}])[0]
    check(rec.get('gid') == QR_D_GID and rec.get('qrType') == 'device', '记录里的编号补上了, 码的类型记成了 device', str({k: rec.get(k) for k in ('qrDevice', 'qrType', 'gid')}))
    calls = qr_calls(m)
    check(calls == [('device', QR_D)], '模拟平台收到 1 次扫码查询, 类型 device', str(calls))
    drive.stop()
    # 收尾: 相册里的测试图片删掉
    only_photo_cleanup()


def only_photo_cleanup():
    names = list(qr_images.FILES) + ['real_photo.jpg']
    wheres = ','.join("'%s'" % n for n in names)
    adb('shell', 'content', 'delete', '--uri', 'content://media/external/images/media', '--where', '_display_name IN (%s)' % wheres)
    adb('shell', 'rm', '-f', *['/sdcard/Pictures/' + n for n in names])


try:
    main()
except Exception as e:
    check(False, '测试没有跑完', '%r' % e)
    try:
        drive.shot('qr_crash')
    except Exception:
        pass
finally:
    if skipped:
        print('跳过的用例: %s' % skipped)
    print('FAILED_CASES', bad)
sys.exit(1 if bad else 0)
