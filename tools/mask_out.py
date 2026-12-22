#!/usr/bin/env python3
"""读服务器的输出之前先打码: 把里面可能带出的机密换成占位。打完码的结果才能读、才能留在会话记录里。
为什么要有它: 服务器的输出会带出本机凭据文件里的值(服务器的地址和端口、SSH 的密码和主机密钥、令牌服务的密钥、公网中转的地址、
邮箱的账号和密码), 也会带出只存在于服务器上的值(微信帐号的标识、平台的令牌和 openId、服务器的内网地址)。
这个脚本 2026-12-14、2026-12-22 两次因为放在临时目录里被清掉, 每次都要重写, 所以收进仓库。

做法(按顺序):
  1. 从本机不入库的 config/secrets.json、config/notify.json 里读出所有的字符串值(不显示), 在输入里一律换成 <值略>。
     长度不到 4 的不要; 键名是 user、值又不是邮箱的不要(那是登录名, 换掉它会让"属主 root"这样的输出没法读)。
     键名里带 port 的数字: 5 位的在哪里出现都换, 4 位的只换":端口"的写法; 值里带着"地址:端口"的, 端口也这样处理
  2. 这些值的片段: 开头或结尾的 8 位以上、带数字的部分也换成 <值略>(输出里只显示了一个值的前几位或后几位时用得上)
  3. 按样子换掉其余的:
       邮箱(@ 后面带点的)                            <邮箱略>
       微信帐号的标识(wxid_ 开头)                              <帐号略>
       IPv4 地址(127.0.0.1、0.0.0.0 除外); 冒号在 3 个以上的十六进制串(IPv6、MAC 地址)   <地址略>
       敏感字段后面的值: token、openId、authorization、password、secret、key、sign 后面跟着 : 或 = 的那个值;
       "Bearer …"                                              <值略>
       长的随机串: 20 位以上、由字母数字和 + = _ - 组成, 并且不是"小写的名字用 - _ . = 连起来"的样子
                  (evcharge-wechat-keepalive.timer、evcharge-mitm=active 都是这样的名字), 也不是"全大写的词用下划线连起来"的样子
                  (_NET_WM_WINDOW_TYPE_NORMAL, 每一段不超过 12 位);
                  带 / 的串里有 + 或 = 的, 或者大写、小写、数字都有的(像 base64)     <长随机串>
                  (由普通的几段组成的路径不算: backup/sync-20261222-140041/rollback.sh、…/files/README.md)
     路径、文件名(包括带大写字母的, 例如 server/README.md)、单元名、时间戳、普通的词、脚本的结果代码(RESULT=login_requested)、
     "大小@位置"(292x396@494,201)这样的窗口位置保持原样。安装脚本打印的"微信 4.1.13.29"是版本号, 不当成地址。
  4. 做完再查一遍: 已知的值或它们的片段还留在结果里, 就不输出。
每次运行之前先用编造的值把上面的规则自检一遍, 自检不过就不输出任何东西。
只在标准错误里打印每一类换了几处, 不打印被换掉的内容。

认不出来的: 不在凭据文件里、样子又不像机密的值(例如一个全是小写字母的密码); 被编码过的值; 7 位以内的片段。
被编码过的值里, 全小写的 base64, 以及"斜杠前是小写加数字、斜杠后是全大写的词"的 base64(abcdefghij12/KLMNOPQRSTUV), 会被当成名字或路径而不换(后者是 2026-12-22 给路径放行时带进来的)。
所以服务器的输出里不该出现机密, 靠的是产生输出的工具自己不打印; 这里是第二道。
换多了的(2026-12-22 核对 GitHub 的 Release 时碰到, 都被换成了 <长随机串>): 用连字符连起来、大小写混合的 HTTP 响应头(X-RateLimit-Remaining);
地址里一个点后面跟着带大写字母开头的词的几段路径(api.github.com/repos/<帐号名>)。这里不专门给它们放行: 是不是机密, 要看产生输出的那条命令打印了什么。

用法(在项目根目录):
  python -I tools/mask_out.py <输入文件> <输出文件>
  python -I tools/vps.py run "..." | python -I tools/mask_out.py - -        直接读管道: 原始输出不落盘, 结果写到标准输出
  python -I tools/mask_out.py --selftest
退出码: 0 打码完成; 2 自检没通过、结果里还留着已知的值, 或者用法不对(这几种情况都不输出打码结果)
"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                 # tools/ -> 项目根目录
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding='utf-8')

NAME_LIKE = re.compile(r'^[a-z0-9]+(?:[-_.=][a-z0-9]+)*$')           # 小写的名字: sync-20261222-113321、evcharge-renew.timer、mitmproxy-ca-cert.pem、evcharge-mitm=active
TOKENISH = re.compile(r'[A-Za-z0-9+=_-]{20,}')
SLASHY = re.compile(r'[A-Za-z0-9+/]{12,}={0,2}')
EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')            # 邮箱: @ 后面要带点(qq.com); "292x396@494,201" 这样的"大小@位置"不是邮箱
KEEP = re.compile(r'^[A-Z]{2,12}=[a-z_]+$')                  # 脚本的结果代码: RESULT=login_requested、RESULT=no_weixin_window
UPPER_NAME = re.compile(r'^_?[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$')   # 全大写、用下划线连起来的名字: _NET_WM_WINDOW_TYPE_NORMAL(X 窗口属性名, 2026-12-22 在服务器上见到)
PLAIN_PART = re.compile(r'^(?:[a-z0-9]+(?:[-_.][a-z0-9]+)*|[A-Z]{1,12})$')   # 路径里普通的一段: 小写的名字(files、selftest_wx_screen.py、sync-20261222-140041)或者 README 这样的全大写的词
WXID = re.compile(r'wxid_[\w-]+')
IPV4 = re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])')
HEXCOLON = re.compile(r'(?<![0-9A-Fa-f:])[0-9A-Fa-f:]{4,}(?![0-9A-Fa-f:])')
FIELD = re.compile(r'''(?<![A-Za-z0-9_])((?:access_?token|refresh_?token|token_?key|token|open_?id|authorization|password|passwd|secret'''
                   r'''|access_?key|api_?key|signature|sign|key)(?![A-Za-z0-9])["']?\s*[:=]\s*["']?)([^\s,"'<>&\]}]+)''', re.I)
BEARER = re.compile(r'(Bearer\s+)[A-Za-z0-9+/=_\-.]+')
CATS = ('凭据文件里的值', '凭据文件里的值的片段', '邮箱', '微信帐号标识', '地址', '敏感字段', '长随机串')


def secrets_of(root):
    """本机两份凭据文件里所有的字符串值(不显示)。返回 (要原样替换的值, 要替换的端口)"""
    values, ports = set(), set()

    def walk(o, key=''):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, str(k).lower())
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
        else:
            if isinstance(o, bool) or not isinstance(o, (str, int)):
                return
            s = str(o)
            if 'port' in key and (isinstance(o, int) or s.isdigit()):
                if len(s) >= 5:
                    values.add(s)                      # 5 位以上的端口: 在哪里出现都换(它不会是别处常见的数字)
                elif len(s) == 4:
                    ports.add(s)                       # 4 位的端口: 只换":端口"的写法
            elif len(s) >= 4 and not (key == 'user' and '@' not in s):   # 键名是 user 而值不是邮箱的, 是登录名(ssh.user), 不换
                values.add(s)
                m = re.search(r':(\d{2,5})', s) if '://' in s else None
                if m and len(m.group(1)) >= 4:             # 值里带着"地址:端口"的(公网中转的地址): 端口单独出现时也换
                    (values if len(m.group(1)) >= 5 else ports).add(m.group(1))

    for rel in ('config/secrets.json', 'config/notify.json'):
        p = os.path.join(root, *rel.split('/'))
        if os.path.exists(p):
            with open(p, encoding='utf-8') as f:
                walk(json.load(f))
    return sorted(values, key=len, reverse=True), sorted(ports)


def fragments_of(values):
    """已知机密的片段: 开头或结尾的 8 位以上、带数字的部分"""
    out = set()
    for v in values:
        base = v.split('://', 1)[1] if '://' in v else v
        for k in range(8, len(base)):
            for f in (base[:k], base[-k:]):
                if re.search(r'\d', f):
                    out.add(f)
    return sorted(out, key=len, reverse=True)


def mask(text, values, frags, ports):
    """打码。返回 (结果, 每一类换了几处)"""
    n = {}

    def c(cat, k):
        if k:
            n[cat] = n.get(cat, 0) + k

    for v in values:
        c('凭据文件里的值', text.count(v))
        text = text.replace(v, '<值略>')
    for f in frags:
        c('凭据文件里的值的片段', text.count(f))
        text = text.replace(f, '<值略>')
    for p in ports:
        text, k = re.subn(r':' + re.escape(p) + r'(?!\d)', ':<值略>', text)
        c('凭据文件里的值', k)
    text, k = EMAIL.subn('<邮箱略>', text)
    c('邮箱', k)
    text, k = WXID.subn('<帐号略>', text)
    c('微信帐号标识', k)

    def ip4(m):
        if m.group(0) in ('127.0.0.1', '0.0.0.0') or text[max(0, m.start() - 3):m.start()] == '微信 ':
            return m.group(0)
        n['地址'] = n.get('地址', 0) + 1
        return '<地址略>'
    text = IPV4.sub(ip4, text)

    def hexcolon(m):
        if m.group(0).count(':') < 3 or m.group(0) == '::1':
            return m.group(0)
        n['地址'] = n.get('地址', 0) + 1
        return '<地址略>'
    text = HEXCOLON.sub(hexcolon, text)
    text, k = FIELD.subn(lambda m: m.group(1) + '<值略>', text)
    c('敏感字段', k)
    text, k = BEARER.subn(lambda m: m.group(1) + '<值略>', text)
    c('敏感字段', k)

    def long1(m):
        s = m.group(0)
        if KEEP.match(s) or (UPPER_NAME.match(s) and all(len(p) <= 12 for p in s.strip('_').split('_'))) \
                or (NAME_LIKE.match(s) and all(len(p) <= 12 for p in re.split(r'[-_.=]', s))):
            return s
        n['长随机串'] = n.get('长随机串', 0) + 1
        return '<长随机串>'
    text = TOKENISH.sub(long1, text)

    def long2(m):                                   # 带 / 的: 路径里也会有大写字母(server/README.md), 所以只在像 base64 时才换
        s = m.group(0)                              # (有 + 或 =; 或者大写、小写、数字都有)
        if '/' not in s or s.islower() or all(PLAIN_PART.match(p) for p in s.split('/') if p):   # 开头、结尾的斜杠不算一段
            return s
        n['长随机串'] = n.get('长随机串', 0) + 1
        return '<长随机串>'
    text = SLASHY.sub(long2, text)
    return text, n


def selftest(report=None):
    """用编造的值核对每一条规则。report 是打印每一项用的函数(不传就什么都不打印, 给每次运行之前的自检用)。返回没通过的项数"""
    bad = 0

    def ok(cond, name, got=''):
        nonlocal bad
        bad += not cond
        if report:
            report('%s %s%s' % ('ok  ' if cond else 'FAIL', name, ('  -> ' + got) if got else ''))

    tmp = tempfile.mkdtemp(prefix='evcharge_mask_selftest_')
    # 编造的凭据, 样子和真的相同、值都是假的。令牌、openId、wxid、内网地址分开写成几段再拼起来, 免得公开前的检查把它们当成真的
    fake_token = 'AbCd1234EfGh' + '5678IjKl90=='
    fake_openid = 'oABCDEFGH' + 'ijklmnopqrstuvwx123'
    fake_lan = '10' + '.1.2.3'
    fake_wxid = 'wxid_' + 'ab12'
    try:
        os.makedirs(os.path.join(tmp, 'config'))
        with open(os.path.join(tmp, 'config', 'secrets.json'), 'w', encoding='utf-8') as f:
            json.dump({'ssh': {'host': '203.0.113.7', 'port': 40222, 'user': 'root', 'password': 'pw-Example1',
                               'host_key': 'SHA256:AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcd'},
                       'token_key': 'Xk9mP2qL5vN8wR4tZ7bC', 'relay_url': 'http://203.0.113.9:31280'}, f)
        with open(os.path.join(tmp, 'config', 'notify.json'), 'w', encoding='utf-8') as f:
            json.dump({'smtp_host': 'smtp.example.com', 'smtp_port': 465, 'user': 'mail-sender@example.com', 'password': 'mailpw-Example2',
                       'to': ['someone@qq.com']}, f)
        values, ports = secrets_of(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok('root' not in values and '465' not in values and '465' not in ports, '登录名和 3 位的邮箱端口不换', str((sorted(values), ports))[:120])
    ok({'40222', '31280'} <= set(values) and {'pw-Example1', 'Xk9mP2qL5vN8wR4tZ7bC', 'mailpw-Example2', 'mail-sender@example.com', 'someone@qq.com'}
       <= set(values), '密码、密钥、两个 5 位的端口、两个邮箱账号都读到了')
    frags = fragments_of(values)
    gone = [                                   # (编造的输出, 其中必须消失的写法)
        ('ssh -p 40222 root@203.0.113.7', ['40222', '203.0.113.7']),
        ('密钥的前几位: Xk9mP2qL…', ['Xk9mP2qL']),
        ('主机密钥的后半: StUvWxYz0123456789abcd', ['StUvWxYz0123456789abcd']),
        ('中转地址 http://203.0.113.9:31280/x', ['203.0.113.9', '31280']),
        ('发信邮箱 mail-sender@example.com, 收件人 someone@qq.com', ['mail-sender@example.com', 'someone@qq.com']),
        ('SMTP smtp.example.com:465', ['smtp.example.com']),
        ('主机密钥 AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcd', ['AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcd']),
        ('token=' + fake_token + ' ok', [fake_token]),
        ('"openId": "' + fake_openid + '"', [fake_openid]),
        (fake_wxid + ' 登录成功', [fake_wxid]),
        ('内网地址 ' + fake_lan, [fake_lan]),
        ('公网 198.51.100.4:31280/ping', ['198.51.100.4']),
        ('password: hunter2example', ['hunter2example']),
        ('Authorization: Bearer ab/cd+EF12345678901234', ['ab/cd+EF12345678901234']),
        ('sha256 0123456789abcdef0123456789abcdef', ['0123456789abcdef0123456789abcdef']),
        ('IPv6 2001:db8::1 结束', ['2001:db8::1']),
        ('x=' + 'qZ7' + '/Lm4Pn6Rb8Tc2Wf5Hg9jK', ['qZ7/Lm4Pn6Rb8Tc2Wf5Hg9jK']),      # 带 / 的 base64: 大写、小写、数字都有
        ('key ABCDEFGHIJKLMNOPQRST', ['ABCDEFGHIJKLMNOPQRST']),                   # 全大写但没有下划线的 20 位串: 不是名字, 照换
        ('key ABCDE_FGHIJ_KLMNOPQRSTUVW', ['ABCDE_FGHIJ_KLMNOPQRSTUVW']),           # 用下划线连起来, 但有一段 13 位(超过 12 位): 照换
        ('x=abcdefgh12/IJKL5678', ['abcdefgh12/IJKL5678']),                         # 带 / 的: 斜杠前小写加数字、斜杠后大写加数字, 不是路径的样子, 照换
        ('x=AbCd1234EfGh/IjKl90MnOpQr', ['AbCd1234EfGh/IjKl90MnOpQr']),             # 带 / 的 base64: 每一段里大小写和数字都有
    ]
    for line, secrets in gone:
        out, _ = mask(line, values, frags, ports)
        left = [s for s in secrets if s in out]
        ok(not left, '换掉  ' + line[:46], out[:110])
    stay = [                                    # 普通的内容, 必须一个字不变
        'root root 755 /opt/evcharge/token_store.py',
        '/opt/evcharge/backup/sync-20261222-113321/rollback.sh',
        'evcharge-wechat-keepalive.timer evcharge-renew.timer',
        '2026-12-22 11:30:45',
        '127.0.0.1:8080 0.0.0.0',
        'Python 3.10.12 systemd 249 一致 41 个',
        '/usr/local/share/ca-certificates/evcharge-mitm.crt',
        'selftest_token_store.py mitmproxy-ca-cert.pem',
        '/tmp/evcharge_sync_manifest.tsv',
        'uid=1000(wxuser)',
        'tokenAge 3 FAILED_CASES 0',
        '微信 4.1.13.29 已安装',
        '03:42:50 host python3[517707]: RESULT=renewed_ok',
        '访问密钥 32 位(没有显示), root:mitm 640',
        '换入 README.md CHANGELOG.md LICENSE, /opt/evcharge/README.md 一致',
        'server/README.md 里相对于 server/ 的 data/',
        'evcharge-mitm=active evcharge-redirect=active token_store=active',
        '_NET WM WINDOW TYPE(ATOM) = KDE NET WM WINDOW TYPE OVERRIDE, NET WM WINDOW TYPE NORMAL',
        '_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_NORMAL;WM_CLASS(STRING) = "com.tencent.wechatappex", "WeChatAppEx"',
        'RESULT=login_requested login_window=292x396@494,201 shot_bytes=10354',
        'RESULT=main_window_present (916x672)',
        '/opt/evcharge/_sync/sync-20261222-140041/files/README.md',               # 2026-12-22 同步时这一段被当成 base64 换过
        'python -I tools/vps.py run "bash /opt/evcharge/backup/sync-20261222-140041/rollback.sh"',
    ]
    for line in stay:
        out, _ = mask(line, values, frags, ports)
        ok(out == line, '保留  ' + line[:46], out)
    return bad


def main(src, dst):
    bad = selftest()                               # 每次运行之前先自检; 自检的输出不进标准输出(那里只能有打码后的内容)
    if bad:
        print('STOP: 打码规则的自检没通过(%d 项), 不输出任何东西' % bad, file=sys.stderr)
        return 2
    if src != '-' and not os.path.isfile(src):
        print('用法不对: 读不到输入文件 %s' % src, file=sys.stderr)
        return 2
    raw = sys.stdin.buffer.read() if src == '-' else open(src, 'rb').read()
    text = raw.decode('utf-8', 'replace')
    values, ports = secrets_of(ROOT)
    frags = fragments_of(values)
    out, n = mask(text, values, frags, ports)
    left = sum(v in out for v in values) + sum(f in out for f in frags)
    if left:
        print('STOP: 打码之后结果里还留着 %d 处凭据文件里的值或它们的片段, 不输出。把这种情况查清楚之前不要读原始输出' % left, file=sys.stderr)
        return 2
    if dst == '-':
        sys.stdout.buffer.write(out.encode('utf-8'))
    else:
        with open(dst, 'w', encoding='utf-8', newline='') as f:
            f.write(out)
    print('读到了 %d 个要替换的值、%d 个端口; 换了: %s' % (len(values), len(ports), ', '.join('%s %d 处' % (c, n[c]) for c in CATS if n.get(c)) or '没有'),
          file=sys.stderr)
    print('自检通过; 打码后的结果写在 %s' % ('标准输出' if dst == '-' else os.path.basename(dst)), file=sys.stderr)
    return 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a == ['--selftest']:
        sys.exit(1 if selftest(lambda s: print(s)) else 0)
    if len(a) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(a[0], a[1]))
