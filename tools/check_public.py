#!/usr/bin/env python3
"""提交之前、公开之前跑一遍: 确认 Git 里没有密钥和密码、没有不公开的值、没有禁止入库的文件、提交说明里也没有。
只报告"在哪个提交的哪个文件(哪一行)里出现了", 不显示内容本身。

查什么:
  1. 密钥和密码: 从本机不入库的文件里读出来(config/secrets.json 的 ssh.password、token_key; config/notify.json 的 password),
     到 Git 的内容里找。这些文件不在版本记录里, 要查的是它们的值有没有被抄进别的文件
  2. 服务器的地址(SSH 的"地址:端口"、公网中转的"地址:端口"、公网中转的端口)
  3. 内网地址(10.x.x.x、172.16-31.x.x、192.168.x.x); ALLOW_IP 里的是例外
  4. 带本机用户名的路径(C:\\Users\\<用户名>、/c/Users/<用户名>、/home/<用户名>)
  5. 长得像平台令牌(22 位 base64 加两个等号)、像微信 openId(o 开头共 28 位)、像微信帐号的 wxid(wxid_ 开头)、像微信小程序 AppID(wx 开头共 18 位十六进制; 已知的那几个写法不算, 见 APPID_KNOWN)的字符串
  6. 禁止入库的文件(名单在 FORBIDDEN_START、FORBIDDEN_END、FORBIDDEN_FILES 里, 理由见 .gitignore)
  7. 提交说明: 同样查 1 到 5

用法(在项目根目录):
  python -I tools/check_public.py --staged     只查已经暂存、还没提交的内容(提交之前)
  python -I tools/check_public.py              查全部提交(所有分支和标签)里的全部文件和每一条提交说明, 再加上暂存区(公开之前)
退出码: 0 干净; 1 发现问题; 2 没法检查(不在 Git 仓库里、读不到本机的配置等)
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                         # tools/ -> 项目根目录
CONFIG = os.path.join(ROOT, 'config', 'secrets.json')
NOTIFY = os.path.join(ROOT, 'config', 'notify.json')
ALLOW_IP = {'10.0.2.2'}                              # 模拟器访问本机用的地址(安卓模拟器里 10.0.2.2 就是宿主机)
# 不论在哪个提交里都不该有的路径。前缀、后缀、确切名字
FORBIDDEN_START = ['research/data/', 'tests/fixtures/', 'tests/emulator/shots/', '.zcode/', 'server-deploy/', 'research/maptiles/',
                   'research/mp/', 'research/rt_test/', 'research/test_unpack/', 'research/images/', 'android/tools/',
                   'android/app/build/', 'android/build/', 'android/.gradle/', 'android/.kotlin/', 'server/venv/', 'server/conf/',
                   'server/data/', 'server/app/', 'server/backup/']
FORBIDDEN_END = ['.mbtiles', '.apk', '.apk.idsig', '.pyc', 'android/local.properties', 'config/secrets.json', 'config/notify.json',
                 'server/secrets.json', 'server/notify.json', 'server/platform.json']
FORBIDDEN_FILES = {'config/朋友配置二维码.png': '里面是含密钥的服务器地址', '朋友配置二维码.png': '里面是含密钥的服务器地址'}
IP_ERE = r'(^|[^0-9.])(10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|192\.168\.[0-9]{1,3}\.[0-9]{1,3}|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3})([^0-9.]|$)'
IP_ANY = re.compile(r'(?<![0-9.])(?:10\.[0-9]{1,3}\.[0-9]{1,3}|192\.168\.[0-9]{1,3}|172\.(?:1[6-9]|2[0-9]|3[01])\.[0-9]{1,3})\.[0-9]{1,3}(?![0-9.])')
# 微信小程序的 AppID(wx 加 16 位十六进制)。它是小程序的公开标识, 不是凭据。2026-12-22 GitHub 的密钥扫描为它们报了两条警报(契约文档第九章),
# 所以这里也认这种形状: 不在 APPID_KNOWN 里的一律报出来让人看一眼(是不是又一个平台的标识混了进来)
APPID = r'(^|[^A-Za-z0-9_])wx[0-9a-f]{16}([^A-Za-z0-9_]|$)'
APPID_RE = re.compile(r'(?<![A-Za-z0-9_])wx[0-9a-f]{16}(?![A-Za-z0-9_])')
# 已知的两个值, 用 SHA-256 记(2026-12-22 核对: 全部提交里出现过的 AppID 形状的值只有这两个):
#   充电平台"车充安充电助手"小程序的 AppID —— server/platform_check.py 解密小程序包要用它, server/renew.py 用它找这个小程序的日志
#   平台公众号的"原始 ID" —— 只在接口文档的旧版本里出现过, 现在的文档里没有
APPID_KNOWN = {'ee1d12136dee7b7b93aea22aab32cd0a3b04a8acc37f76760544312bafce58c0',
               'c01fc933612ca2de0f25622a4ad18ed630595c15d13157d6affae3e769f3fe50'}


def appid_ok(content):
    """这一行里长得像 AppID 的值是不是都在已知的那两个里"""
    return all(hashlib.sha256(m.group(0).encode()).hexdigest() in APPID_KNOWN for m in APPID_RE.finditer(content))


SHAPES = [('平台的令牌', r'[\"\x27`][A-Za-z0-9+/]{22}==[`\x27"]'), ('微信的 openId', r'(^|[^A-Za-z0-9_])o[A-Za-z0-9_-]{27}([^A-Za-z0-9_-]|$)'),
          # 2026-12-05 审计发现 qr_images.py 的旧版本里带着本机微信文件目录的路径(里面有微信帐号的 wxid), 第一次清理历史时漏了这一类。
          # 目录名是 wxid_ 开头、后面还可能再带下划线(wxid_…_58e5), 所以中间的下划线也要算进去
          ('微信帐号的 wxid', r'(^|[^A-Za-z0-9_])wxid_[A-Za-z0-9_]{6,}([^A-Za-z0-9_]|$)', None),
          ('微信小程序的 AppID', APPID, appid_ok)]
bad = 0


def report(why, where):
    global bad
    bad += 1
    print('!! %-34s %s' % (why, where))


def git(*args, ok=(0,)):
    """在项目根目录执行一条 git 命令, 返回 (退出码, 输出)。输出按 UTF-8 解码, 不打印"""
    r = subprocess.run(['git', '-c', 'core.quotepath=false', *args], cwd=ROOT, capture_output=True)
    if r.returncode not in ok:
        raise RuntimeError('git %s 失败(退出码 %d): %s' % (args[0], r.returncode, r.stderr.decode('utf-8', 'replace')[-200:]))
    return r.returncode, r.stdout.decode('utf-8', 'replace')


def needles():
    """不公开的值(字符串的列表)和它们的说明。读不到 config/secrets.json 时抛 RuntimeError"""
    if not os.path.exists(CONFIG):
        raise RuntimeError('没有 config/secrets.json: 照 config/secrets.example.json 复制一份再填(它不入库)')
    with open(CONFIG, encoding='utf-8') as f:
        c = json.load(f)
    out = []
    for label, v in (('SSH 密码', c.get('ssh', {}).get('password')), ('令牌服务密钥', c.get('token_key'))):
        if isinstance(v, str) and v:
            out.append((label, v))
    ssh, relay = c.get('ssh', {}), c.get('relay_url', '')
    if ssh.get('host'):
        out.append(('SSH 的地址', ssh['host']))
        if ssh.get('port'):
            out.append(('SSH 的"地址:端口"', '%s:%s' % (ssh['host'], ssh['port'])))
    m = re.match(r'https?://([^/:]+):(\d+)', relay or '')
    if m:
        out.append(('公网中转的"地址:端口"', '%s:%s' % m.groups()))
        out.append(('公网中转的端口', m.group(2)))
    if os.path.exists(NOTIFY):
        try:
            with open(NOTIFY, encoding='utf-8') as f:
                for lab, v in (('邮箱密码', json.load(f).get('password')), ('邮箱账号', json.load(open(NOTIFY, encoding='utf-8')).get('user'))):
                    if isinstance(v, str) and v and len(v) >= 6:
                        out.append((lab, v))
        except (OSError, ValueError):
            pass
    user = os.environ.get('USERNAME') or os.path.basename(os.environ.get('USERPROFILE') or '')
    if user:
        for form in ('C:\\Users\\' + user, 'C:/Users/' + user, '/c/Users/' + user, '/home/' + user):
            out.append(('带本机用户名的路径', form))
    return out


def scan_fixed(label, revs, nd, kind):
    """用 git grep -F 找不公开的值。revs 为空列表时查暂存区"""
    if not nd:
        return
    fd, patterns = tempfile.mkstemp(prefix='evcharge_patterns_')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(b'\n'.join(v.encode() for _, v in nd))
        batches = [revs[i:i + 150] for i in range(0, len(revs), 150)] or [[]]
        seen = set()
        for batch in batches:
            args = ['grep', '-I', '-l', '-F', '-f', patterns] + (batch if batch else ['--cached'])
            _, out = git(*args, ok=(0, 1))
            for line in out.splitlines():
                if line:
                    seen.add(line if batch else '(暂存区):' + line)
        for item in sorted(seen):
            report(kind, item)
    finally:
        os.remove(patterns)
    print('-- %s: %s' % (label, '没有' if not seen else '%d 处(见上)' % len(seen)))


def shape_allow(shape):
    """一条规则的第 3 项(可以不写): 判断"这一行是不是已知写法"的函数; 没有的话就是 None"""
    return shape[2] if len(shape) > 2 else None


def scan_regex(label, revs, name, pattern, allow_ip=False, allow=None):
    """用 git grep -E 找长得像某种东西的字符串。只报告位置, 不显示内容。allow 是一个函数: 这一行不算问题的(已知的值)"""
    batches = [revs[i:i + 150] for i in range(0, len(revs), 150)] or [[]]
    seen = set()
    for batch in batches:
        args = ['grep', '-I', '-n', '-E', '-e', pattern] + (batch if batch else ['--cached'])
        _, out = git(*args, ok=(0, 1))
        for line in out.splitlines():
            if not line:
                continue
            try:
                rev, path, lineno, content = (line.split(':', 3) if batch else ('', *line.split(':', 2)))
            except ValueError:
                continue
            if allow_ip and not (set(IP_ANY.findall(content)) - ALLOW_IP):
                continue                                 # 这一行里的内网地址都是例外
            if allow is not None and allow(content):
                continue                                 # 这一行是已知的那几个写法
            seen.add(('%s:%s' % (rev[:10], path) if rev else '(暂存区):' + path) + ' 第 %s 行' % lineno)
    for item in sorted(seen):
        report(name + '(需要人工看一眼)', item)
    print('-- %s: %s' % (label, '没有' if not seen else '%d 处(见上)' % len(seen)))


def forbidden(path):
    if path in FORBIDDEN_FILES:
        return FORBIDDEN_FILES[path]
    for s in FORBIDDEN_START:
        if path.startswith(s):
            return '第三方数据、密钥、构建产物或只在本机才有的东西'
    for e in FORBIDDEN_END:
        if path.endswith(e):
            return '地图瓦片、安装包、本机配置或密钥'
    if re.match(r'^[^/]+\.bat$', path):
        return '早期在电脑上启动各组件的脚本'
    return None


def main():
    staged_only = '--staged' in sys.argv[1:]
    inside = subprocess.run(['git', 'rev-parse', '--is-inside-work-tree'], cwd=ROOT, capture_output=True)
    if inside.returncode != 0:
        print('没法检查: 项目根目录不是 Git 仓库(%s)' % ROOT)
        return 2
    try:
        nd = needles()
    except (RuntimeError, ValueError) as e:
        print('没法检查: %s' % e)
        return 2
    _, out = git('rev-list', '--all')
    revs = [] if staged_only else [r for r in out.split() if r]
    print('检查范围: %s' % ('暂存区' if not revs else '%d 个提交 + 暂存区' % len(revs)))
    print('不公开的值: 从本机不入库的文件里读到 %d 项(%s)' % (len(nd), '、'.join(sorted(set(l for l, _ in nd)))))
    scopes = [(revs, '全部提交'), ([], '暂存区')] if revs else [([], '暂存区')]
    for r, lab in scopes:
        scan_fixed(lab, r, nd, '不公开的值')
        scan_regex(lab, r, '内网地址', IP_ERE, allow_ip=True)
        for shape in SHAPES:
            scan_regex(lab, r, shape[0], shape[1], allow=shape_allow(shape))
    # 禁止入库的文件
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
    n = 0
    for p in sorted(paths):
        why = forbidden(p)
        if why:
            n += 1
            report('禁止入库的文件(%s)' % why, '%s(%s)' % (p, paths[p]))
    print('-- 禁止入库的文件: %s(检查了 %d 个路径)' % ('没有' if not n else '%d 个(见上)' % n, len(paths)))
    # 提交说明
    if revs:
        _, out = git('log', '--all', '--format=%H%x00%B%x00')
        parts = out.split('\0')
        n = 0
        for i in range(0, len(parts) - 1, 2):
            h, body = parts[i], parts[i + 1]
            hit = [lab for lab, v in nd if v in body]
            hit += [shape[0] for shape in SHAPES
                    if any(re.search(shape[1], l) for l in body.split('\n') if not shape_allow(shape) or not shape_allow(shape)(l))]
            if set(IP_ANY.findall(body)) - ALLOW_IP:
                hit.append('内网地址')
            if hit:
                n += 1
                report('提交说明里有 ' + '、'.join(sorted(set(hit))), '提交 ' + h[:10])
        print('-- 提交说明: %s(检查了 %d 条)' % ('没有' if not n else '%d 条(见上)' % n, len(revs)))
    print('结果: %s' % ('干净' if bad == 0 else '发现 %d 处问题, 不要提交或推送' % bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
