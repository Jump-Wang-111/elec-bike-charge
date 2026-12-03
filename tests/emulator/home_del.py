"""删除首页上名字完全等于<名称>的那台场地(通过卡片上的 更多 -> 删除 -> 确认)。用法: python -I home_del.py <名称>"""
import os
import subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 项目根目录
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))   # tests/<子目录>/ 上三层是项目根目录
import android_sdk                          # noqa: E402
ADB = android_sdk.adb()                     # platform-tools 里的 adb, 位置从 android/local.properties 读
import ui
name = sys.argv[1]
n = ui.nodes()
y0 = [y for x, y, t, d in n if t == name][0]
x, y = [(x, y) for x, y, t, d in n if d == '更多' and abs(y - y0) < 16][0]
subprocess.run([ADB, 'shell', 'input', 'tap', str(x), str(y)]); time.sleep(1.2)
print(ui.run('taptext', '删除')); time.sleep(1.2)
print(ui.run('taptext', '删除')); time.sleep(2)
