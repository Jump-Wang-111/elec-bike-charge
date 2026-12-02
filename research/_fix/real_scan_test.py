#!/usr/bin/env python3
"""在模拟器上对真实服务器走一遍"扫码添加充电桩"(App 1.3.2 认插口码), 用的是用户师弟拍的真实照片(第二食堂 2 号插口)。
除了这一步必要的查询(经服务器向平台核实插口码、查这台桩的状态)之外不写任何东西; 照片只推进模拟器的相册, 用完删掉。
做法: 桩列表清空 -> 首页"添加充电桩" -> 从相册选这张照片 -> 对话框应写"识别成功：插口码 0000000000054473（属于一台充电桩）"
      -> "添加" -> 卡片应自动叫"理工大学第二食堂"(平台上的设备名)并显示出状态 -> 设置里的记录: 码、类型 channel、编号 FFFF000102048259。
前提: 模拟器已启动, 装着要测的版本; research/_upd/set_real_relay.py 能把服务器地址指向真实服务器(密钥不显示);
      照片在(不在就如实写跳过, 退出码 2)。
用法(在项目根目录): python -I research/_fix/real_scan_test.py
退出码: 0 全部符合; 1 有不符合的; 2 照片不在
"""
import html
import json
import os
import re
import subprocess
import sys
import time
from xml.sax.saxutils import escape

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, 'research', '_upd'))
sys.path.insert(0, HERE)
import drive
import prefs
import qr_images

QR_C, QR_C_GID, QR_C_NAME = '0000000000054473', 'FFFF000102048259', '理工大学第二食堂'
bad = 0


def check(ok, name, detail=''):
    global bad
    bad += (not ok)
    print(('  ok  ' if ok else '  失败 ') + name, detail, flush=True)


def texts():
    for _ in range(3):
        try:
            return drive.texts()
        except Exception:
            time.sleep(0.5)
    return []


def wait(pred, timeout, step=1.0):
    t0 = time.time()
    last = []
    while time.time() - t0 < timeout:
        last = texts()
        if pred(last):
            return last, time.time() - t0
        time.sleep(step)
    return [], time.time() - t0


def card(name):
    ns = drive.nodes()
    head = [n for n in ns if n[0] == name]
    if not head:
        return None
    y = head[0][3]
    region = [n[0] for n in ns if y - 80 <= n[3] < y + 900]
    return [t for t in region if t.startswith(('空闲 ', '满员 ', '离线'))], [t for t in region if '失败' in t or '正在重试' in t]


def adb(*a):
    r = subprocess.run([drive.ADB, '-s', 'emulator-5554', *a], capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def set_stations(stations):
    t = prefs.read()
    line = '<string name="stations">%s</string>' % escape(json.dumps(stations, ensure_ascii=False))
    t = re.sub(r'<string name="stations">.*?</string>', lambda m: line, t, flags=re.S) if '<string name="stations">' in t \
        else t.replace('</map>', '    ' + line + '\n</map>')
    prefs.write(t)


def stations():
    m = re.search(r'<string name="stations">(.*?)</string>', prefs.read(), re.S)
    return json.loads(html.unescape(m.group(1))) if m else None


photo = qr_images.path('real_photo.jpg')
if not os.path.exists(photo):
    print('跳过: 照片不在(%s)' % photo)
    sys.exit(2)

drive.stop()
print('== 准备')
r = subprocess.run([sys.executable, '-I', os.path.join(ROOT, 'research', '_upd', 'set_real_relay.py')], capture_output=True)
out = (r.stdout + r.stderr).decode('utf-8', 'replace').strip()
check(r.returncode == 0, '服务器地址已改成真实服务器', out.splitlines()[-1] if out else '')
set_stations([])
names = list(qr_images.FILES) + ['real_photo.jpg']
adb('shell', 'content', 'delete', '--uri', 'content://media/external/images/media', '--where',
    '_display_name IN (%s)' % ','.join("'%s'" % n for n in names))
adb('shell', 'rm', '-f', *['/sdcard/Pictures/' + n for n in names])
rc, o = adb('push', photo, '/sdcard/Pictures/real_photo.jpg')
check(rc == 0, '照片推进模拟器的相册', o[-60:])
adb('shell', 'am', 'broadcast', '-a', 'android.intent.action.MEDIA_SCANNER_SCAN_FILE', '-d', 'file:///sdcard/Pictures/real_photo.jpg')

print('== 添加')
drive.launch(settle=1)
ts, el = wait(lambda ts: '添加充电桩' in ts, 60)
check(len(ts) > 0, '首页显示出来', '%.1f 秒' % el)
check(bool(drive.tap('添加充电桩')), '打开"添加充电桩"对话框', '')
check(bool(drive.tap_part('从相册选择二维码照片')), '点了"从相册选择二维码照片"', '')
hit = []
t0 = time.time()
while time.time() - t0 < 20 and not hit:
    hit = [n for n in drive.nodes() if n[1].startswith('Photo taken on')]
    time.sleep(0.5)
check(bool(hit), '选图界面里有照片', '')
if hit:
    drive.sh('input', 'tap', str(hit[0][2]), str(hit[0][3]))
want = '识别成功：插口码 %s（属于一台充电桩）' % QR_C
ts, el = wait(lambda ts: want in ts, 40)
check(want in ts, '对话框里写着"%s"' % want, '%.1f 秒' % el)
check(bool(drive.tap('添加')), '点了"添加"', '')
t0 = time.time()
st, prob = [], ['卡片还没有出现']
while time.time() - t0 < 60:
    c = card(QR_C_NAME)
    if c and c[0] and not c[1]:
        st, prob = c
        break
    prob = c[1] if c else prob
    time.sleep(1)
check(bool(st) and not prob, '首页出现了卡片"%s", 经真实服务器查到了状态' % QR_C_NAME, '%.1f 秒 %s %s' % (time.time() - t0, st[:1], prob[:1]))
rec = [s for s in (stations() or []) if s.get('qrDevice') == QR_C]
check(len(rec) == 1 and rec[0].get('qrType') == 'channel' and rec[0].get('gid') == QR_C_GID and str(rec[0].get('operatorId')) == '100664'
      and rec[0].get('name') == QR_C_NAME, '设置里的记录: 插口码、类型 channel、编号 %s、运营商 100664、名字取平台上的设备名' % QR_C_GID,
      str({k: rec[0].get(k) for k in ('qrDevice', 'qrType', 'gid', 'operatorId', 'name')} if rec else stations()))
drive.shot('real_scan_added')
drive.stop()
adb('shell', 'content', 'delete', '--uri', 'content://media/external/images/media', '--where', "_display_name IN ('real_photo.jpg')")
adb('shell', 'rm', '-f', '/sdcard/Pictures/real_photo.jpg')
print('FAILED_CASES', bad)
sys.exit(1 if bad else 0)
