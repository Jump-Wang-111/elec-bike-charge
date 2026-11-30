"""本地回归测试(不连服务器): find_mp_icon.py 在各种界面截图上的定位结果。
截图样本为 2026-11-23 服务器虚拟屏的真实截图(主窗口位于 181,67)。用法: 在 research 目录下 python -I mitm/selftest.py
(截图路径相对于本文件的上一级目录; 复制到别处运行会找不到图片)
续期结果的判定逻辑不在这里测: evcharge-renew.sh 已于 2026-11-30 被 renew.py 取代, 见 selftest_renew.py、selftest_push.py。
"""
import os
import subprocess
import sys
import tempfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
X, Y = 181, 67  # 样本截图中主窗口左上角
PY = sys.executable


def as_ppm(png, box):
    im = Image.open(os.path.join(HERE, '..', png) if not os.path.isabs(png) else png).convert('RGB').crop(box)
    return b'P6\n%d %d\n255\n' % im.size + im.tobytes()


def run_locator(png):
    """按 poke.sh 的裁剪方式喂给 find_mp_icon.py。"""
    strip = as_ppm(png, (X + 171, Y + 40, X + 172, Y + 80))          # 搜索框竖条
    col = as_ppm(png, (X + 90, Y + 83, X + 90 + 170, Y + 83 + 480))   # 面板条目区(与 poke.sh 一致)
    # find_mp_icon.py 读文件, 用标准输入不支持 -> 写临时文件
    tmp = tempfile.mkdtemp()
    ps = [os.path.join(tmp, n) for n in ('box.ppm', 'col.ppm')]
    open(ps[0], 'wb').write(strip)
    open(ps[1], 'wb').write(col)
    return subprocess.run([PY, '-I', os.path.join(HERE, 'find_mp_icon.py')] + ps,
                          capture_output=True).stdout.decode().strip()


def main():
    bad = 0

    def check(ok, name, out):
        nonlocal bad
        bad += (not ok)
        print(('PASS' if ok else 'FAIL'), name.ljust(26), '->', out)

    print('== 定位 find_mp_icon.py ==')
    for name, png, should_hit in [
            ('搜索面板聚焦+有条目', 'mitm/wx_poke_search.png', True),
            ('搜索面板聚焦+有条目(另一次)', 'mitm/wx_p1.png', True),
            ('聚焦, 最近使用排在上方', 'mitm/wx_fail_search.png', True),
            ('聚焦, 面板里另有同图标的服务号', 'mitm/wx_reg_search.png', True),
            ('聚焦但无最近使用条目', 'wx_search.png', False),
            ('聊天列表, 面板未弹出', 'mitm/wx_q2.png', False),
            ('收藏视图', 'mitm/wx_poke2.png', False),
            ('登录后初始界面', 'mitm/wx_p0.png', False)]:
        out = run_locator(png)
        check((not out.startswith('NOT_FOUND')) == should_hit, name, out)

    print('FAILED_CASES', bad)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
