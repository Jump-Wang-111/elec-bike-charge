"""给首页上名字完全等于<旧名>的场地改名: 在名字末尾追加或删掉一个字符。
用法: python -I home_rename.py <旧名> <append:<字符>|delete-last>"""
import os
import subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
import mock
import ui
ADB = mock.ADB
old, action = sys.argv[1], sys.argv[2]
n = ui.nodes()
y0 = [y for x, y, t, d in n if t == old][0]
x, y = [(x, y) for x, y, t, d in n if d == '更多' and abs(y - y0) < 16][0]
subprocess.run([ADB, 'shell', 'input', 'tap', str(x), str(y)]); time.sleep(1.2)
ui.run('taptext', '重命名'); time.sleep(1.2)
fx, fy = [(x, y) for x, y, t, d in ui.nodes() if t == old][0]
subprocess.run([ADB, 'shell', 'input', 'tap', str(fx), str(fy)]); time.sleep(0.8)
subprocess.run([ADB, 'shell', 'input', 'keyevent', 'KEYCODE_MOVE_END']); time.sleep(0.3)
if action.startswith('append:'):
    subprocess.run([ADB, 'shell', 'input', 'text', action[7:]])
else:
    subprocess.run([ADB, 'shell', 'input', 'keyevent', 'KEYCODE_DEL'])
time.sleep(0.6)
print('field now:', [t for x, y, t, d in ui.nodes() if '实验楼' in t and t != old or t == old][:2])
ui.run('taptext', '保存'); time.sleep(1.2)
