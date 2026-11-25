"""本地回归测试(不连服务器):
  1. find_mp_icon.py 在各种界面截图上的定位结果
  2. evcharge-renew.sh 里对结果的判定逻辑
截图样本为 2026-11-23 服务器虚拟屏的真实截图(主窗口位于 181,67)。用法: python -I mitm/selftest.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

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


def run_classifier(state):
    src = open(os.path.join(HERE, 'evcharge-renew.sh'), encoding='utf-8').read()
    body = src.split("<<'EOF'")[1].split('EOF')[0].replace('/opt/mitm/data/last_token.json', '__P__')
    p = os.path.join(tempfile.mkdtemp(), 'last_token.json').replace('\\', '/')
    json.dump(state, open(p, 'w', encoding='utf-8'), ensure_ascii=False)
    now = int(time.time())
    r = subprocess.run([PY, '-I', '-X', 'utf8', '-c', body.replace('__P__', p), str(now), 'wechat_not_logged_in'],
                       capture_output=True)
    return r.stdout.decode('utf-8', 'replace').strip() or 'STDERR ' + r.stderr.decode('utf-8', 'replace')[-200:]


def main():
    bad = 0

    def check(ok, name, out):
        nonlocal bad
        bad += (not ok)
        print(('PASS' if ok else 'FAIL'), name.ljust(26), '->', out)

    print('== 定位 find_mp_icon.py ==')
    now = int(time.time())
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

    print('== 结果判定 evcharge-renew.sh ==')
    for name, state, want in [
            ('戳后拿到可用令牌', dict(ts=(now + 1) * 1000, probe_code='00', probe_msg='ok'), 'renewed_ok'),
            ('戳后拿到不可用令牌', dict(ts=(now + 1) * 1000, probe_code='400', probe_msg='用户不存在或已注销'), 'captured_not_usable'),
            ('戳了但没触发换令牌(日志带原因码)', dict(ts=(now - 300) * 1000, probe_code='00', probe_msg='ok'), 'exchange_not_triggered poke=wechat_not_logged_in')]:
        out = run_classifier(dict(openId='oABCDEFGHijklmnop', authorization='x', **state))
        check(want in out, name, out)

    print('== 续期脚本退出码 (evcharge-renew.sh 最后一行) ==')
    bash = shutil.which('bash')
    if bash:
        last = open(os.path.join(HERE, 'evcharge-renew.sh'), encoding='utf-8').read().strip().splitlines()[-1]
        for res, want in [('RESULT=renewed_ok openId=oABCDEFG...', 0),
                          ('RESULT=captured_not_usable code=400 msg=x', 1),
                          ('RESULT=exchange_not_triggered', 1),
                          ('RESULT=no_capture_file', 1)]:
            rc = subprocess.run([bash, '-c', 'RES=$1; ' + last, '_', res], capture_output=True).returncode
            check(rc == want, f'exit {want} <- {res[:34]}', f'exit {rc}')
    else:
        print('SKIP 未找到 bash')

    print('FAILED_CASES', bad)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
