"""本地回归测试(不连服务器): find_mp_icon.py 在各种界面截图上的定位结果。
截图样本是 2026-11-23 服务器虚拟屏的真实截图(主窗口位于 181,67), 在 tests/fixtures/ 里(不入库)。
用法(在项目根目录): python -I server/selftest.py 。没有这些截图时每一项都会报找不到文件。
续期结果的判定逻辑不在这里测: 见 selftest_renew.py、selftest_push.py。
"""
import os
import subprocess
import sys
import tempfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures')      # 样本截图所在的位置(不入库)
X, Y = 181, 67  # 样本截图中主窗口左上角
PY = sys.executable


def as_ppm(png, box):
    im = Image.open(os.path.join(FIXTURES, png)).convert('RGB').crop(box)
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
            ('搜索面板聚焦+有条目', 'wx_poke_search.png', True),
            ('搜索面板聚焦+有条目(另一次)', 'wx_p1.png', True),
            ('聚焦, 最近使用排在上方', 'wx_fail_search.png', True),
            ('聚焦, 面板里另有同图标的服务号', 'wx_reg_search.png', True),
            ('聚焦但无最近使用条目', 'wx_search.png', False),
            ('聊天列表, 面板未弹出', 'wx_q2.png', False),
            ('收藏视图', 'wx_poke2.png', False),
            ('登录后初始界面', 'wx_p0.png', False)]:
        out = run_locator(png)
        check((not out.startswith('NOT_FOUND')) == should_hit, name, out)

    print('FAILED_CASES', bad)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
