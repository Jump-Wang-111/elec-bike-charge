#!/usr/bin/env python3
"""提交之前、推到远程之前跑一遍: 确认 Git 里没有密钥和密码, 也没有禁止入库的文件。
只报告"在哪个提交的哪个文件里出现了", 不显示密钥和密码本身。

密钥和密码从哪里来: 从不入库的凭据文件里读(research/deploy_server.py、research/mitm/_server_token_store.py、
research/server_deploy_info.txt)。这三个文件不在版本记录里, 要查的是它们的内容有没有被抄进别的文件。
另外查两种长相的字符串: 平台的令牌(22 位 base64 加两个等号)和微信的 openId(o 开头共 28 位)。

用法(在项目根目录):
  python -I research/tools/check_no_secrets.py            检查全部提交里的全部文件, 再加上已经暂存的内容
  python -I research/tools/check_no_secrets.py --staged   只检查已经暂存、还没提交的内容(还没有提交过时也是这样)
退出码: 0 干净; 1 发现问题; 2 没法检查(不在 Git 仓库里、读不到凭据文件等)
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))          # research/tools -> 项目根目录
# 不入库的凭据文件, 以及从里面取密钥、密码的办法: assign = 形如 PWD = "..." 的赋值; key = 形如 key: ... 的一行
SECRET_SOURCES = [
    ('research/deploy_server.py', 'assign'),
    ('research/mitm/_server_token_store.py', 'assign'),
    ('research/server_deploy_info.txt', 'key'),
    ('research/mitm/_notify_secret.json', 'json'),      # json: 取 "password": "..." 里的值
]
# 这些名字的赋值算是秘密。地址、用户名、端口、主机密钥指纹不算
SECRET_NAMES = re.compile(r'^(?:[A-Z_]*(?:PWD|PASSWORD|PASS|KEY|TOKEN|SECRET))\s*=\s*["\']([^"\']*)["\']', re.M)
HEX32 = re.compile(r'\b[0-9a-f]{32}\b')
# 长得像令牌、像 openId 的字符串(令牌的样例通常写在引号或反引号里)
SHAPES = [
    ('平台的令牌', r'[\"\'`][A-Za-z0-9+/]{22}==[`\'"]'),
    ('微信的 openId', r'\bo[A-Za-z0-9_-]{27}\b'),
]
# 禁止入库的文件
FORBIDDEN_START = [
    'research/mp/', 'research/rt_test/', 'research/test_unpack/', 'research/images/', 'server-deploy/', '.zcode/',
    'android/tools/', 'android/app/build/', 'android/build/', 'android/.gradle/', 'android/.kotlin/',
]
FORBIDDEN_END = ['.mbtiles', '.apk', 'android/local.properties']
# 理由: 含密钥、密码、令牌或 cookie
FORBIDDEN_FILES = [
    'research/deploy_server.py', 'research/server_deploy_info.txt', 'research/token_pusher.py', 'research/token_server.py',
    'research/token_cache.txt', 'research/auth_response.txt', 'research/access_response.txt', 'research/cookies.txt',
    'research/hdy_cookies.txt', 'research/cj.txt', 'research/token_ttl_log.txt', 'research/pusher.log', 'research/pusher.lock',
    'research/verify_core.py', 'research/inject_renew.py', 'research/mprog_log.py',
    'research/hunt_token3.py', 'research/hunt_token4.py', 'research/token_tool.py', 'research/ttl_experiment.py',
    'research/mitm/_server_token_store.py', 'research/mitm/_vps_hostkey.txt', 'research/mitm/push_token.py',
    'research/mitm/deploy_gids.sh', 'research/mitm/deploy_devices.sh', 'research/mitm/verify_capture.py',
    'research/mitm/run_poke_test.sh', 'research/mitm/_notify_secret.json',
    '朋友配置二维码.png',                      # 图片里是含密钥的服务器地址
]


def git(*args, ok=(0,)):
    """在项目根目录执行一条 git 命令, 返回 (退出码, 输出)。输出按 UTF-8 解码"""
    r = subprocess.run(['git', '-c', 'core.quotepath=false', *args], cwd=ROOT, capture_output=True)
    if r.returncode not in ok:
        raise RuntimeError('git %s 失败(退出码 %d): %s' % (args[0], r.returncode, r.stderr.decode('utf-8', 'replace')[-200:]))
    return r.returncode, r.stdout.decode('utf-8', 'replace')


def collect_secrets():
    """从不入库的凭据文件里取出密钥和密码。返回 (字节串的集合, 读过的文件数)"""
    found, used = set(), 0
    for rel, how in SECRET_SOURCES:
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            continue
        text = open(path, encoding='utf-8').read()
        used += 1
        if how == 'assign':
            for m in SECRET_NAMES.finditer(text):
                found.add(m.group(1))
        elif how == 'json':
            for m in re.finditer(r'"password"\s*:\s*"([^"]+)"', text):
                found.add(m.group(1))
        else:
            for line in text.splitlines():
                m = re.match(r'^\s*key\s*[:=：]\s*(\S+)', line)
                if m:
                    found.add(m.group(1))
        for m in HEX32.finditer(text):          # 密钥不论出现在哪种写法里, 都算
            found.add(m.group(0))
    return {s.encode() for s in found if len(s) >= 6 and not re.match(r'^\d+\.\d+\.\d+\.\d+$', s)}, used


def forbidden(path):
    """这个路径不该入库时返回理由, 否则返回 None"""
    if path in FORBIDDEN_FILES:
        return '含密钥、密码、令牌或 cookie'
    for s in FORBIDDEN_START:
        if path.startswith(s):
            return '第三方内容、构建产物或只对本机有意义'
    for e in FORBIDDEN_END:
        if path.endswith(e):
            return '地图瓦片、安装包或本机配置, 不入库'
    return None


def scan(revs, secrets, label):
    """在给定的一批提交(或暂存区)里找密钥和密码。返回 {路径: 有多少个提交里出现了}"""
    hits = {}
    fd, patterns = tempfile.mkstemp(prefix='evcharge_patterns_')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(b'\n'.join(sorted(secrets)))
        batches = [revs[i:i + 150] for i in range(0, len(revs), 150)] or [[]]
        for batch in batches:
            args = ['grep', '-I', '-l', '-F', '-f', patterns] + (batch if batch else ['--cached'])
            rc, out = git(*args, ok=(0, 1))
            for line in out.splitlines():
                if not line:
                    continue
                p = line.split(':', 1)[1] if batch else line
                hits[p] = hits.get(p, 0) + 1
    finally:
        os.remove(patterns)
    if not hits:
        print('-- 密钥和密码(在 %s 里找): 没有' % label)
    return hits


def scan_shapes(revs, label):
    """找长得像令牌、像 openId 的字符串。返回 [(说明, 路径, 提交数)]"""
    found = []
    for name, pattern in SHAPES:
        batches = [revs[i:i + 150] for i in range(0, len(revs), 150)] or [[]]
        per_path = {}
        for batch in batches:
            args = ['grep', '-I', '-l', '-E', '-e', pattern] + (batch if batch else ['--cached'])
            rc, out = git(*args, ok=(0, 1))
            for line in out.splitlines():
                if line:
                    p = line.split(':', 1)[1] if batch else line
                    per_path[p] = per_path.get(p, 0) + 1
        for p, n in sorted(per_path.items()):
            found.append((name, p, n))
    if not found:
        print('-- 长得像令牌或 openId 的字符串(在 %s 里找): 没有' % label)
    return found


def main():
    staged_only = '--staged' in sys.argv[1:]
    try:
        inside = subprocess.run(['git', 'rev-parse', '--is-inside-work-tree'], cwd=ROOT, capture_output=True)
        if inside.returncode != 0:
            print('没法检查: 项目根目录不是 Git 仓库(%s)' % ROOT)
            return 2
        secrets, used = collect_secrets()
        if not secrets:
            print('没法检查: 没有从凭据文件里读到任何密钥或密码(读过的文件 %d 个)' % used)
            return 2
        _, out = git('rev-list', '--all')
        revs = [] if staged_only else [r for r in out.split() if r]
    except RuntimeError as e:
        print('没法检查: %s' % e)
        return 2

    bad = 0
    # 要查的范围: 提交列表为空的一轮查的是暂存区(已经 git add、还没有提交的内容)
    scopes = [('暂存区', [])] if staged_only or not revs else [('全部提交', revs), ('暂存区', [])]
    print('检查范围: %s' % '、'.join(('%d 个提交' % len(rs)) if rs else '暂存区' for _, rs in scopes))
    print('凭据: 从 %d 个不入库的文件里读到 %d 个密钥或密码' % (used, len(secrets)))

    # 1. 密钥和密码
    for scope, rs in scopes:
        hits = scan(rs, secrets, scope)
        for p, n in sorted(hits.items()):
            bad += 1
            print('!! %s: %s出现了密钥或密码' % (p, ('%d 个提交里有, ' % n) if rs else ''))

    # 2. 长得像令牌、像 openId 的字符串
    for scope, rs in scopes:
        for name, p, n in scan_shapes(rs, scope):
            bad += 1
            print('!! %s: %s有长得像%s的字符串, 需要人工看一眼' % (p, ('%d 个提交里有, ' % n) if rs else '', name))

    # 3. 禁止入库的文件
    paths = {}
    if revs:
        _, out = git('log', '--all', '--name-only', '--pretty=format:', '--no-renames')
        for p in out.splitlines():
            if p:
                paths[p] = '全部提交'
    _, out = git('ls-files', '--cached')
    for p in out.splitlines():
        if p:
            paths.setdefault(p, '暂存区')
    offenders = [(p, why) for p, where in sorted(paths.items()) for why in [forbidden(p)] if why]
    if not offenders:
        print('-- 禁止入库的文件: 没有(检查了 %d 个路径)' % len(paths))
    for p, why in offenders:
        bad += 1
        print('!! %s(%s): %s, 不该入库' % (p, paths[p], why))

    print('结果: %s' % ('干净' if bad == 0 else '发现 %d 处问题, 不要提交或推送' % bad))
    return 1 if bad else 0


sys.exit(main())
