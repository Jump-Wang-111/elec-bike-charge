#!/usr/bin/env python3
"""演练服务端安装脚本 server/setup/install.py。在 WSL(或 CI)里以 root 运行; 不联网, 不运行任何真的系统命令:
安装脚本里"执行命令的那一层"(Shell)换成假的 —— apt-get、useradd、systemctl、certutil 这些每一条调用都由演练回答并记录下来,
回答不了的就报错, 所以不会有一条真的系统命令被执行。文件、目录、属主、权限、链接都是真的, 建在 /tmp 下的临时目录里。
检查的情境:
  1 空的机器上只核对: 什么都缺, 逐项报告对; 一条改动的命令都没有
  2 空的机器上 --run: 十二步按顺序做完; 文件、目录、配置、单元链接、证书、启动都对; 访问密钥没有出现在输出里
  3 装完再运行一次 --run: 十二步都是"已经就绪", 没有任何改动, secrets.json 一个字节都没变
  4 装完只核对: 退出码 0; 通知邮箱报告为"要人做"
  5 --run 没给微信的安装包、给的不是微信的 .deb、不是 root: 退出码 2, 什么都没改
  6 装系统包失败、装依赖失败、代理启动后没有生成证书、令牌服务不应答: 停在那一步, 写明之前做了哪些改动, 后面的步骤没有做;
    排除之后重新运行, 从那一步继续
  7 已有的 secrets.json: 内容不改、不显示; 属主权限不对时只改属主权限; 内容不能用时停下
  8 已经部署过的服务器(有内容不一样的入库文件): 拒绝覆盖
  9 系统不是 Ubuntu 22.04: 标"停", --run 一步都不做
 10 微信缺系统库、虚拟环境里多出来 requirements.txt 之外的包、单元目录里有别人的文件: --run 停下, 写明原因, 不去"修"
    (虚拟环境里少包的时候按 requirements.txt 再装一遍, 这个是对的)
 11 证书库不存在时先建库再加证书; 代理换了证书时: 系统证书库换成新的, NSS 证书库里先删旧的再加新的, 重启微信
 12 安装脚本和同步工具的两份"服务器上才有的东西"名单相同; 安装的文件就是仓库 server/ 下入库的文件
用法(在 Windows 的 Git Bash 里, 项目根目录; 先 git add, 让 server/setup/ 下的文件进入暂存区):
  git ls-files server > <临时文件>
  MSYS_NO_PATHCONV=1 wsl -u root python3 /mnt/<盘>/.../tests/tools/rehearse_install.py /mnt/<盘>/.../<项目根目录> <临时文件在 WSL 里的路径>
要以 root 运行: 安装脚本只肯以 root 运行, 目录和文件的属主也要设成 root 才能核对。
"""
import atexit
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT, LIST = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import sync_server as s  # noqa: E402

_spec = importlib.util.spec_from_file_location('evinstall', os.path.join(ROOT, 'server', 'setup', 'install.py'))
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)

if os.geteuid() != 0:
    print('要以 root 运行(安装脚本只肯以 root 运行; 目录和文件的属主也要设成 root 才能核对)')
    sys.exit(2)
install.CA_WAIT_SEC = 1            # 演练里不等 60 秒
install.PING_WAIT_SEC = 1          # 演练里不等 15 秒

WORLD = tempfile.mkdtemp(prefix='evinstall_rehearsal_')
atexit.register(shutil.rmtree, WORLD, True)      # 中途抛异常而退出时也删掉临时目录
SRC = os.path.join(ROOT, 'server')
n = bad = 0


def ok(cond, name, out=None):
    """out: 脚本的输出; 没通过时把它打印出来"""
    global n, bad
    n += 1
    bad += not cond
    print(('ok %2d %s' if cond else 'FAIL %d %s') % (n, name))
    if not cond and out:
        print(out.rstrip()[-2500:])
    return bool(cond)


def write(path, data, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data.encode() if isinstance(data, str) else data)
    os.chmod(path, mode)


def meta(path):
    st = os.lstat(path)
    return '%o %d:%d' % (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid)


def pem(body):
    return '-----BEGIN CERTIFICATE-----\n%s\n-----END CERTIFICATE-----\n' % '\n'.join(body[i:i + 64] for i in range(0, len(body), 64))


BODY_A = 'Q0hBUkdFLVJIRUFSU0FMLUNFUlQtQS0tZG9ub3QtdXNl' * 5      # 假的证书主体(看起来像 base64)
BODY_B = 'Q0hBUkdFLVJIRUFSU0FMLUNFUlQtQi0tZG9ub3QtdXNl' * 5      # 代理重新生成之后的另一张


def db_of(fake):
    """假的 wxuser 的 NSS 证书库路径(sql: 开头)"""
    return 'sql:' + os.path.join(fake.users['wxuser'][2], '.pki', 'nssdb')


class Fake:
    """假的"执行命令的那一层"。每条调用记进 calls: (命令, 退出码, 当时安装目录里有没有 platform.json)"""

    def __init__(self, w, r, etc, ca):
        self.w, self.R, self.ETC, self.CA = w, r, etc, ca
        self.calls = []
        self.pkgs = set()                       # dpkg 里装好了的包(空的机器: 一个都没有)
        self.users = {}                         # 用户名 -> (uid, gid, 家目录, 登录 shell)
        self.active, self.enabled = set(), set()
        self.nss = {}                           # 证书库路径 -> {昵称: 证书主体}
        self.venv = False                       # 假的虚拟环境建了没有
        self.venv_pkgs = None                   # pip freeze 的回答(None: 还没有装依赖)
        self.fail = {}                          # 命令开头的几个词 -> (退出码, 输出): 让某一条命令失败
        self.os = {'ID': 'ubuntu', 'VERSION_ID': '22.04', 'PRETTY_NAME': 'Ubuntu 22.04.5 LTS'}
        self.uid = 0                               # 假的当前用户(演练"不是 root"时换成别的编号)
        self.no_ca = False                      # 有它: 启动代理也不生成证书
        self.no_ping = False                    # 有它: 令牌服务不应答 ping
        self.lost = []                          # ldd 的回答里找不到的库
        self.bad_listen = False                 # 有它: 8080 监听在 0.0.0.0

    # Shell 的另外几个方法
    def user(self, name):
        return self.users.get(name)

    def groups(self, name):
        return [name] if name in self.users else []

    def os_release(self):
        return dict(self.os)

    def machine(self):
        return 'x86_64'

    def euid(self):
        return self.uid

    # 执行命令
    def run(self, *cmd, env=None):
        cmd = [str(c) for c in cmd]
        has_platform = os.path.isfile(self.R + '/platform.json')
        for pre, res in self.fail.items():
            if tuple(cmd[:len(pre)]) == pre:
                self.calls.append((cmd, res[0], has_platform))
                return res
        rc, out = self.answer(cmd)
        self.calls.append((cmd, rc, has_platform))
        return rc, out

    def unit_user(self, u):
        with open(os.path.join(self.R, 'systemd', u), encoding='utf-8') as f:
            m = re.search(r'^User=(\S+)', f.read(), re.M)
        return m.group(1) if m else 'root'

    def make_ca(self, body):
        """mitmdump 第一次启动时做的事: 在 conf/ 下生成证书和私钥(以 mitm 用户的身份)"""
        for name, text in ((install.CA_NAME, pem(body)), (install.CA_KEY, '-----BEGIN PRIVATE KEY-----\n%s\n-----END PRIVATE KEY-----\n' % body)):
            p = os.path.join(self.R, 'conf', name)
            write(p, text)
            os.chown(p, *self.users[install.MITM][:2])

    def start(self, units):
        for u in units:
            if u.endswith('.timer'):
                self.active.add(u)
                continue
            user = self.unit_user(u)
            if user != 'root' and user not in self.users:
                return 1, 'Failed to start %s: User %s not found\n' % (u, user)      # systemd 的原话
            if u == 'evcharge-redirect.service' and not os.path.isfile(self.R + '/platform.json'):
                return 1, 'STOP: 读不到平台的接口地址\n'                                  # iptables.sh 的原话
            if u == 'evcharge-mitm.service':
                if not os.path.isdir(self.R + '/conf'):
                    return 1, 'Failed to start evcharge-mitm.service\n'
                if not self.no_ca:
                    self.make_ca(BODY_A)
            self.active.add(u)
        return 0, ''

    def link(self, files):
        for f in files:
            p = os.path.join(self.ETC, os.path.basename(f))
            if os.path.lexists(p) and not (os.path.islink(p) and os.path.realpath(p) == os.path.realpath(f)):
                return 1, 'Failed to link: File %s already exists\n' % p
            if not os.path.islink(p):
                os.symlink(f, p)
        return 0, 'Created symlink\n'

    def enable(self, units):
        for u in units:
            with open(os.path.join(self.R, 'systemd', u), encoding='utf-8') as f:
                m = re.search(r'^WantedBy=(\S+)', f.read(), re.M)
            if not m:
                return 1, 'The unit files have no installation config. They are not meant to be enabled\n'
            d = os.path.join(self.ETC, m.group(1) + '.wants')
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, u)
            if not os.path.lexists(p):
                os.symlink(os.path.join(self.ETC, u), p)
            self.enabled.add(u)
        return 0, 'Created symlink\n'

    def certutil(self, a):
        """certutil 以 wxuser 的身份运行。a 是 certutil 后面的参数"""
        op = a[0]
        db = a[a.index('-d') + 1]
        d = db[len('sql:'):]
        nick = a[a.index('-n') + 1] if '-n' in a else None
        certs = self.nss.setdefault(db, {})
        if op == '-N':
            if os.path.exists(d):
                return 255, 'certutil: database already exists\n'
            os.makedirs(os.path.dirname(d))
            os.makedirs(d)
            os.chown(os.path.dirname(d), *self.users[install.WXUSER][:2])     # 以 wxuser 的身份建的, 属于 wxuser
            os.chown(d, *self.users[install.WXUSER][:2])
            for f in ('cert9.db', 'key4.db', 'pkcs11.txt'):
                write(os.path.join(d, f), '')
                os.chown(os.path.join(d, f), *self.users[install.WXUSER][:2])
            return 0, ''
        if not os.path.isdir(d):
            return 255, 'certutil: Could not find cert: %s: database does not exist\n' % d
        if op == '-L':
            body = certs.get(nick)
            if body is None:
                return 255, 'certutil: Could not find cert: "%s"\n' % nick
            if '-a' in a:                                 # -a: 只输出 PEM(20 行)
                return 0, pem(body)
            # 不带 -a: 只有文字说明, 没有 PEM —— 线上的 certutil(libnss3-tools 3.98)就是这样, 2026-12-14 核对过
            return 0, 'Certificate:\n\n    Data:\n        Version: 3 (0x2)\n        Serial Number:\n            07:2e:f3:5f:a2:f8:c8:53:59:1d:03:e1:59:8b:74:af:\n' \
                       '            a8:64:3a:94\n        Signature Algorithm: PKCS #1 SHA-256 With RSA Encryption\n        Issuer: "O=mitmproxy,CN=mitmproxy"\n' \
                       '        Validity:\n            Not Before: Sat Nov 21 05:41:37 2026\n            Not After : Thu Nov 20 05:41:37 2036\n' \
                       '        Subject: "CN=mitmproxy,O=mitmproxy"\n\n        Trust Attributes:\n            Trusted CA\n'
        if op == '-A':
            f = a[a.index('-i') + 1]
            if not os.path.isfile(f) or not os.access(f, os.R_OK):
                return 255, 'certutil: Could not read cert file\n'
            certs[nick] = install.pem_body_of(f)
            return 0, ''
        if op == '-D':
            if nick not in certs:
                return 255, 'certutil: Could not find cert: "%s"\n' % nick
            del certs[nick]
            return 0, ''
        raise AssertionError('演练里没有准备 certutil %s 的回答' % op)

    def answer(self, c):
        """(退出码, 输出)。回答不了的调用直接报错: 不让任何一条真的命令有机会执行"""
        if c[:2] == ['systemctl', '--version']:
            return 0, 'systemd 249\n'
        if c[:2] == ['systemctl', 'is-active']:
            return (0, 'active\n') if c[2] in self.active else (3, 'inactive\n')
        if c[:2] == ['systemctl', 'is-enabled']:
            if c[2] in self.enabled:
                return 0, 'enabled\n'
            return (1, 'linked\n') if os.path.lexists(os.path.join(self.ETC, c[2])) else (1, 'not-found\n')
        if c[:2] == ['systemctl', 'link']:
            return self.link(c[2:])
        if c[:2] == ['systemctl', 'enable']:
            return self.enable(c[2:])
        if c[:2] == ['systemctl', 'daemon-reload']:
            return 0, ''
        if c[:2] in (['systemctl', 'start'], ['systemctl', 'restart']):
            return self.start(c[2:])
        if c[:2] == ['dpkg-query', '-W']:
            ver = ' 4.1.13.29' if '${Version}' in c[2] else ''
            out = ''.join('%s install ok installed%s\n' % (p, ver) for p in c[3:] if p in self.pkgs)
            return (0 if out else 1), out + ('' if out else "dpkg-query: no packages found matching %s\n" % ' '.join(c[3:]))
        if c[:2] == ['apt-get', 'update']:
            return 0, 'Reading package lists... Done\n'
        if c[:3] == ['apt-get', 'install', '-y']:
            for a in c[3:]:
                if a.endswith('.deb'):                 # 装"微信": 建出程序和启动它的链接(演练里这两个路径换到了临时目录下)
                    write(install.WECHAT_BIN, '', 0o755)
                    os.makedirs(os.path.dirname(install.WECHAT_LINK), exist_ok=True)
                    if not os.path.lexists(install.WECHAT_LINK):
                        os.symlink(install.WECHAT_BIN, install.WECHAT_LINK)
                    self.pkgs.add('wechat')
                else:
                    self.pkgs.add(a)
            return 0, 'Setting up ...\n'
        if c[0] == 'useradd':
            name = c[-1]
            if name in self.users:
                return 9, "useradd: user '%s' already exists\n" % name
            if name == install.MITM:
                self.users[name] = (997, 997, '/home/' + name, c[c.index('-s') + 1])
            else:
                home = os.path.join(self.w, 'home', name)
                if '-m' in c:
                    write(os.path.join(home, '.profile'), '')
                    os.chmod(home, 0o750)
                    os.chown(home, 1000, 1000)
                self.users[name] = (1000, 1000, home, c[c.index('-s') + 1])
            return 0, ''
        if c[:2] == ['getent', 'passwd']:
            u = self.users.get(c[2])
            return (0, '%s:x:%d:%d::%s:%s\n' % (c[2], u[0], u[1], u[2], u[3])) if u else (2, '')
        if c[:2] == ['id', '-nG']:
            return self.groups(c[2]) and (0, c[2] + '\n') or (1, "id: '%s': no such user\n" % c[2])
        if c[:2] == ['dpkg-deb', '-f']:
            try:
                with open(c[2], encoding='utf-8') as f:
                    fields = dict(l.split(': ', 1) for l in f.read().splitlines())
                return 0, ' '.join(fields[k] for k in c[3:]) + '\n'
            except (OSError, ValueError, KeyError):
                return 2, "dpkg-deb: '%s' is not a debian format archive\n" % c[2]
        if c[0] == 'ldd':
            out = '\tlinux-vdso.so.1 (0x00007ffc0000)\n\tlibglib-2.0.so.0 => /lib/x86_64-linux-gnu/libglib-2.0.so.0 (0x00007f0000)\n'
            return 0, out + ''.join('\t%s => not found\n' % x for x in self.lost)
        if c[:3] == [install.PYTHON, '-m', 'venv']:
            if 'python3-venv' not in self.pkgs:
                return 1, 'The virtual environment was not created successfully as ensurepip is not available\n'
            os.makedirs(os.path.join(c[3], 'bin'))
            for f in ('python', 'pip'):                      # 真的 venv 里有这两个
                write(os.path.join(c[3], 'bin', f), '', 0o755)
            write(os.path.join(c[3], 'pyvenv.cfg'), 'home = /usr/bin\n')
            self.venv = True
            return 0, ''
        if c[0] == self.R + '/venv/bin/pip':
            if c[1] == 'check':
                return (0, 'No broken requirements found.\n') if self.venv_pkgs else (1, 'mitmproxy 10.4.2 has requirement X, but you have X 1.0\n')
            if c[1] == 'freeze':
                return 0, ''.join(p + '\n' for p in sorted(self.venv_pkgs or []))
            if c[1] == 'install':
                with open(c[3], encoding='utf-8') as f:
                    self.venv_pkgs = (self.venv_pkgs or set()) | {l.strip() for l in f if '==' in l and not l.startswith('#')}   # pip 只装、不卸
                return 0, 'Successfully installed\n'
        if c[:5] == ['runuser', '-u', install.WXUSER, '--', 'certutil']:
            return self.certutil(c[5:])
        if c == ['update-ca-certificates']:
            return 0, 'Updating certificates in /etc/ssl/certs...\ndone.\n'
        if c[:4] == ['curl', '-sf', '--max-time', '3'] and c[4] == 'http://127.0.0.1:8734/ping':
            return (7, '') if self.no_ping or 'token_store.service' not in self.active else (0, '{"ok": true}\n')
        if c == ['ss', '-ltn']:
            return 0, 'State Recv-Q Send-Q Local Address:Port Peer Address:Port Process\n' + (
                'LISTEN 0 2048 %s:8080 0.0.0.0:*\n' % ('0.0.0.0' if self.bad_listen else '127.0.0.1') if 'evcharge-mitm.service' in self.active else '')
        if c == ['iptables', '-S', 'OUTPUT']:
            # 线上 iptables -S OUTPUT 的原文(xtables-nft-multi 1.8.7 会把匹配模块的写法重排, 拒绝时带 --reject-with), 2026-12-14 核对过
            return 0, ('-A OUTPUT -p tcp -m tcp --dport 8080 -m owner --uid-owner 997 -m comment --comment evcharge-mitm -j REJECT '
                       '--reject-with icmp-port-unreachable\n' if 'evcharge-redirect.service' in self.active else '')
        if c == ['iptables', '-t', 'nat', '-S', 'OUTPUT']:
            return 0, ('-A OUTPUT -d 203.0.113.7/32 -p tcp -m tcp --dport 443 -m owner ! --uid-owner 997 -m comment --comment evcharge-mitm '
                       '-j REDIRECT --to-ports 8080\n' if 'evcharge-redirect.service' in self.active else '')
        if c[:2] == ['journalctl', '-u']:
            return 0, '假的日志\n'
        raise AssertionError('演练里没有准备这条命令的回答: %r' % c)


def world():
    """一台空的机器: 没有装过任何东西。返回 (假的执行层, 命令行里固定的几个选项)。
    微信的两个路径(/usr/bin/wechat、/opt/wechat/wechat)是写死的系统路径, 演练里换成临时目录下的"""
    w = tempfile.mkdtemp(dir=WORLD)
    install.WECHAT_BIN = os.path.join(w, 'opt-wechat', 'wechat')
    install.WECHAT_LINK = os.path.join(w, 'usr-bin', 'wechat')
    r, etc, ca = os.path.join(w, 'evcharge'), os.path.join(w, 'etc-systemd'), os.path.join(w, 'ca-certificates')
    os.makedirs(etc)
    os.makedirs(ca)
    deb = os.path.join(w, 'wechat_fake.deb')
    write(deb, 'Package: wechat\nArchitecture: amd64\nVersion: 4.1.13.29\n')
    return Fake(w, r, etc, ca), ['--dir', r, '--units-at', etc, '--ca-at', ca, '--wechat-package', deb]


def run(fake, argv):
    """运行安装脚本, 返回 (退出码, 输出)"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = install.main(argv, shell=fake)
    return code, buf.getvalue()


def first(fake, *prefix):
    """第一条以这些词开头的调用是第几条; 没有时 -1"""
    for i, (c, _, _) in enumerate(fake.calls):
        if tuple(c[:len(prefix)]) == prefix:
            return i
    return -1


def cert(fake, op):
    """第一条 certutil <op> 的调用是第几条; 没有时 -1"""
    return next((i for i, (c, _, _) in enumerate(fake.calls) if 'certutil' in c and c[c.index('certutil') + 1] == op), -1)


READ_ONLY = (('dpkg-query', '-W'), ('getent', 'passwd'), ('id', '-nG'), ('systemctl', '--version'), ('systemctl', 'is-active'),
             ('systemctl', 'is-enabled'), ('ldd',), ('curl',), ('ss',), ('iptables',), ('dpkg-deb',), ('journalctl',))


def mutating(fake):
    """会改动东西的调用(只核对的情境里一条都不该有)"""
    out = []
    for c, _, _ in fake.calls:
        pip = c[0] == fake.R + '/venv/bin/pip'
        cert_l = c[0] == 'runuser' and c[c.index('certutil') + 1] == '-L'
        if any(tuple(c[:len(p)]) == p for p in READ_ONLY) or (pip and c[1] in ('check', 'freeze')) or cert_l:
            continue
        out.append(' '.join(c))
    return out


def sources():
    return install.source_files(SRC)


# ---------- 12. 两份名单相同; 装的文件就是入库的文件 ----------
ok(install.SERVER_ONLY_FILES == s.SERVER_ONLY_FILES and install.SERVER_ONLY_DIRS == s.SERVER_ONLY_DIRS,
   '名单: 安装脚本和同步工具的"服务器上才有的东西"两份名单相同')
tracked = [l[len('server/'):] for l in open(LIST, encoding='utf-8').read().split('\n') if l]
ok(sorted(sources()) == sorted(tracked), '文件: 安装脚本要装的文件就是 git ls-files server 列出的 %d 个' % len(tracked))
ok(len(install.PACKAGES) == len(set(install.PACKAGES)), '系统包: 名单里没有重复的')
units = sorted(os.listdir(os.path.join(SRC, 'systemd')))
ok(len(units) == 11, '单元: server/systemd/ 里有 11 个单元文件')

# ---------- 1. 空的机器上只核对 ----------
fake, base = world()
code, out = run(fake, base)
ok(code == 1 and '只核对' in out and '加 --run 才安装' in out, '空机器只核对: 退出码 1, 说明只核对了、加 --run 才安装', out)
for word in ('还没有装的系统包', '用户 mitm 还没有', '用户 wxuser 还没有', '还没有的目录', '还没有的文件', 'secrets.json 还没有',
             'platform.json 还没有', 'notify.json 还没有', '虚拟环境还没有建', '微信客户端还没有安装', 'systemd/ 下还没有单元文件',
             '代理的证书还没有生成', '系统证书库里还没有', '没法看它的证书库', '还没有运行'):
    ok(word in out, '空机器只核对: 报告了"%s"' % word)
ok(not mutating(fake), '空机器只核对: 没有一条改动的命令', '\n'.join(mutating(fake)))
ok(not os.path.exists(fake.R), '空机器只核对: 安装目录都没有建')

# ---------- 2. 空的机器上 --run ----------
fake, base = world()
code, out = run(fake, base + ['--run'])
ok(code == 0 and '安装完成' in out, '安装: 退出码 0, 写着安装完成', out)
steps_done = [l for l in out.splitlines() if re.match(r'^第 \d+ 步 .*: 要做$', l)]
ok(len(steps_done) == 10 and all(('第 %d 步' % k) in l for k, l in zip(range(2, 12), steps_done)),
   '安装: 第 2 到 11 步共 10 步写了"要做"(第 1 步的环境本来就满足, 第 12 步只是检查)', out)
ok(all(('第 %d 步' % k) in out for k in range(1, 13)), '安装: 十二步都核对了')
i_pkg, i_user = first(fake, 'apt-get', 'install', '-y'), first(fake, 'useradd')
i_venv, i_pip, i_deb = first(fake, install.PYTHON, '-m', 'venv'), first(fake, fake.R + '/venv/bin/pip', 'install'), first(fake, 'apt-get', 'install', '-y', fake.w + '/wechat_fake.deb')
i_link, i_reload, i_enable = first(fake, 'systemctl', 'link'), first(fake, 'systemctl', 'daemon-reload'), first(fake, 'systemctl', 'enable')
i_camake, i_add = first(fake, 'systemctl', 'start', 'evcharge-mitm.service'), cert(fake, '-A')
i_redirect, i_wechat, i_timers = (first(fake, 'systemctl', 'start', u) for u in ('evcharge-redirect.service', 'evcharge-wechat.service', 'evcharge-renew.timer'))
ok(-1 < i_pkg < i_user < i_venv < i_pip < i_deb < i_link < i_reload < i_enable < i_camake < i_add < i_redirect < i_wechat < i_timers,
   '安装: 顺序是 系统包 -> 用户 -> 建虚拟环境 -> 装依赖 -> 微信 -> 链接单元 -> daemon-reload -> 设开机启动 -> 起代理生成证书 -> 加证书 -> 起重定向 -> 起微信 -> 起定时器', out)
ok(fake.calls[i_redirect][2] is True, '安装: 启动重定向服务的时候 platform.json 已经在了')
where = {name: fake.calls[i][2] for name, i in (('系统包', i_pkg), ('用户', i_user), ('虚拟环境', i_venv), ('依赖', i_pip), ('微信', i_deb), ('链接', i_link))}
ok(all(fake.calls[i][2] is False for i in (i_pkg, i_user)) and all(fake.calls[i][2] is True for i in (i_venv, i_pip, i_deb, i_link)),
   '安装: 装系统包、建用户的时候 platform.json 还没有; 建虚拟环境之后的各步都已经有了(第 6 步在第 7 步之前)',
   '各次调用时 platform.json 在不在: %r' % where)
ok(len(install.PACKAGES) == len(fake.pkgs - {'wechat'}) and 'wechat' in fake.pkgs, '安装: PACKAGES 里的系统包和微信都装了')
ok(sorted(fake.users) == ['mitm', 'wxuser'] and fake.users['mitm'][3] == '/usr/sbin/nologin' and not os.path.exists('/home/mitm'),
   '安装: 建了 mitm(nologin, 没有家目录)和 wxuser')
ok(os.path.isdir(fake.users['wxuser'][2]) and meta(fake.users['wxuser'][2]) == '750 1000:1000', '安装: wxuser 的家目录建了')
for rel, mode, owner in install.DIRS:
    ok(meta(os.path.join(fake.R, rel)) == '%o %s' % (mode, '0:0' if owner == 'root' else '997:997'), '安装: 目录 %s 的属主和权限' % (rel or '(安装目录)'))
same = all(open(os.path.join(SRC, rel), 'rb').read() == open(os.path.join(fake.R, rel), 'rb').read() for rel in sources())
ok(same and all(meta(os.path.join(fake.R, rel)) == ('755 0:0' if rel.endswith('.sh') else '644 0:0') for rel in sources()),
   '安装: %d 个文件的内容和仓库里的一样, root:root, .sh 755 其余 644' % len(sources()))
key = json.load(open(os.path.join(fake.R, 'secrets.json'), encoding='utf-8'))['token_key']
ok(re.fullmatch(r'[0-9a-f]{32}', key) is not None and meta(fake.R + '/secrets.json') == '640 0:997', '安装: secrets.json 是 32 位十六进制的密钥, root:mitm 640')
ok(key not in out, '安装: 访问密钥没有出现在输出里')
ok(open(fake.R + '/platform.json', 'rb').read() == open(SRC + '/platform.example.json', 'rb').read() and meta(fake.R + '/platform.json') == '644 0:0',
   '安装: platform.json 是模板的内容, root:root 644')
ok(open(fake.R + '/notify.json', 'rb').read() == open(SRC + '/notify.example.json', 'rb').read() and meta(fake.R + '/notify.json') == '600 0:0',
   '安装: notify.json 是模板的内容, root:root 600')
ok(all(os.path.islink(os.path.join(fake.ETC, u)) and os.path.realpath(os.path.join(fake.ETC, u)) == os.path.join(fake.R, 'systemd', u) for u in units),
   '安装: 11 个单元文件从单元目录链接到安装目录的 systemd/')
ok(sorted(fake.enabled) == sorted(u for u in units if not (u.endswith('.service') and u.split('.')[0] in ('evcharge-renew', 'evcharge-wechat-keepalive', 'evcharge-devices'))),
   '安装: 5 个服务和 3 个定时器设为了开机启动, 3 个只被定时器触发的服务没有')
ok(first(fake, 'systemctl', 'daemon-reload') == i_reload and i_link < i_reload < i_enable,
   '安装: 链接单元之后、设为开机启动之前做了 daemon-reload')
db = 'sql:' + os.path.join(fake.users['wxuser'][2], '.pki', 'nssdb')
ok(cert(fake, '-N') > -1 and cert(fake, '-N') < i_add and fake.nss.get(db, {}).get(install.CA_NICK) == BODY_A,
   '安装: wxuser 的证书库不存在, 先建库(certutil -N)再加证书')
ok(meta(os.path.join(fake.users['wxuser'][2], '.pki')) == '700 1000:1000' and meta(db[4:]) == '700 1000:1000', '安装: .pki 和证书库目录是 700, 属于 wxuser')
ok(open(os.path.join(fake.CA, 'evcharge-mitm.crt'), 'rb').read() == open(os.path.join(fake.R, 'conf', install.CA_NAME), 'rb').read()
   and meta(os.path.join(fake.CA, 'evcharge-mitm.crt')) == '644 0:0' and first(fake, 'update-ca-certificates') > -1,
   '安装: 系统证书库里的 evcharge-mitm.crt 就是代理的证书, 并运行了 update-ca-certificates')
ok(meta(os.path.join(fake.R, 'conf', install.CA_NAME)) == '644 997:997', '安装: 代理的证书属于 mitm')
ok(first(fake, 'systemctl', 'restart', 'evcharge-wechat.service') == -1, '安装: 证书那一步微信还没有启动, 没有 重启 它')
ok(fake.active >= set(install.SERVICES) | set(install.TIMERS), '安装: 5 个服务和 3 个定时器都在运行')
ok('要人做' in out and '扫码登录' in out and 'notify.json' in out and '8734' in out and 'token_key' in out, '安装: 最后列出了要人做的四件事', out)
ok(not any(os.path.exists(os.path.join(fake.R, rel, f)) for rel in ('data', 'conf', 'app', 'piles', 'backup', 'venv', 'systemd') for f in os.listdir(os.path.join(fake.R, rel))
            if f.endswith('.install-new')), '安装: 没有留下 .install-new 临时文件')

# ---------- 3. 装完再运行一次 ----------
before = open(os.path.join(fake.R, 'secrets.json'), 'rb').read()
fake.calls.clear()
code, out = run(fake, base + ['--run'])
ok(code == 0 and out.count('已经就绪') == 12 and '要做' not in out, '重新运行: 十二步都是"已经就绪"', out)
ok(not mutating(fake), '重新运行: 没有一条改动的命令', '\n'.join(mutating(fake)))
ok(open(os.path.join(fake.R, 'secrets.json'), 'rb').read() == before and key not in out, '重新运行: secrets.json 一个字节都没变, 密钥没有显示')

# ---------- 4. 装完只核对 ----------
fake.calls.clear()
code, out = run(fake, base)
ok(code == 0 and '[没有]' not in out and '[不对]' not in out and '[停]' not in out and out.count('[要人做]') == 1,
   '装完只核对: 退出码 0, 没有"没有""不对""停", 有一行"要人做"', out)
ok('notify.json 还是模板的内容' in out and '机器上的事都就绪了; 要人做的还有 1 件' in out, '装完只核对: 通知邮箱报告为要人做(还是模板的内容)', out)
ok(not mutating(fake), '装完只核对: 没有一条改动的命令', '\n'.join(mutating(fake)))

# ---------- 5. 一开始就退出 ----------
fake, base = world()
code, out = run(fake, base[:6] + ['--run'])                 # 去掉 --wechat-package 和它的值
ok(code == 2 and '没有给 --wechat-package' in out and '什么都没有改动' in out and not mutating(fake), '--run 没给微信的 .deb: 退出码 2, 什么都没改', out)
write(fake.w + '/wechat_fake.deb', 'Package: something-else\nArchitecture: amd64\nVersion: 1\n')
fake.calls.clear()
code, out = run(fake, base + ['--run'])
ok(code == 2 and '不是微信的 .deb 包' in out and 'something-else amd64 1' in out and not mutating(fake), '--run 给的不是微信的 .deb: 退出码 2, 写明读出了什么', out)
fake.uid = 1000
fake.calls.clear()
code, out = run(fake, base + ['--run'])
ok(code == 2 and '要以 root 运行' in out and not fake.calls, '不是 root: 退出码 2, 一条命令都没有执行', out)

# ---------- 6. 中途失败 ----------
fake, base = world()
fake.fail[('apt-get', 'install', '-y', 'xvfb')] = (100, 'E: Unable to fetch some archives\n')
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 2 步(系统包)' in out and 'E: Unable to fetch some archives' in out and all(c.startswith('apt-get') for c in mutating(fake)),
   '装系统包失败: 停在第 2 步, 带着出错的那一行', out)
ok(first(fake, 'useradd') == -1 and '做了 0 处改动' in out, '装系统包失败: 后面的步骤没有做, 说明做了 0 处改动', out)
del fake.fail[('apt-get', 'install', '-y', 'xvfb')]
fake.fail[(fake.R + '/venv/bin/pip', 'install')] = (1, 'ERROR: Could not find a version that satisfies the requirement mitmproxy==10.4.2\n')
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 7 步(虚拟环境)' in out and 'Could not find a version' in out, '装依赖失败: 停在第 7 步', out)
ok(first(fake, 'apt-get', 'install', '-y', fake.w + '/wechat_fake.deb') == -1 and '建了用户 mitm、wxuser' in out and '生成了 secrets.json' in out
   and '装了仓库 server/' in out, '装依赖失败: 微信没有装; 写明之前做了哪些改动', out)
k6 = json.load(open(os.path.join(fake.R, 'secrets.json'), encoding='utf-8'))['token_key']
ok(k6 not in out, '装依赖失败: 停下时的说明里没有访问密钥')
del fake.fail[(fake.R + '/venv/bin/pip', 'install')]
fake.no_ca = True
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 10 步(证书)' in out and '秒内没有生成证书' in out and '假的日志' in out, '代理没有生成证书: 停在第 10 步, 带着代理的日志', out)
ok('第 2 步: 装了系统包' not in out and '第 7 步: 按 requirements.txt' in out and fake.pkgs >= {'wechat'}, '代理没有生成证书: 前面已经就绪的步骤没有重做, 第 7、8 步这次做完了', out)
fake.no_ca = False
fake.no_ping = True
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 12 步(检查)' in out and '令牌服务没有应答 ping' in out and '启动了 evcharge-renew.timer' in out, '令牌服务不应答: 停在第 12 步(前面十一步都做完了)', out)
fake.no_ping = False
code, out = run(fake, base + ['--run'])
ok(code == 0 and '安装完成, 一共做了 0 处改动' in out and out.count('已经就绪') == 12,
   '排除之后重新运行: 十二步都是"已经就绪", 第 12 步这次通过, 做完了; 之前做过的没有重做', out)
ok(json.load(open(os.path.join(fake.R, 'secrets.json'), encoding='utf-8'))['token_key'] == k6, '排除之后重新运行: 访问密钥还是原来那个')

# ---------- 7. 已有的 secrets.json ----------
fake, base = world()
os.makedirs(fake.R)
write(fake.R + '/secrets.json', '{"token_key": "short"}\n', 0o640)
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 6 步(配置)' in out and 'secrets.json 不能用: 里面没有 token_key, 或者它不足 16 位' in out, '已有的 secrets.json 不能用: 停在第 6 步', out)
ok(open(fake.R + '/secrets.json', encoding='utf-8').read() == '{"token_key": "short"}\n' and first(fake, install.PYTHON, '-m', 'venv') == -1,
   '已有的 secrets.json 不能用: 文件没有动, 后面的步骤没有做')
mine = 'my-own-key-0123456789abcdef0123456789'
write(fake.R + '/secrets.json', json.dumps({'token_key': mine}) + '\n', 0o644)
code, out = run(fake, base + ['--run'])
ok(code == 0 and '安装完成' in out and mine not in out and '生成了 secrets.json' not in out, '已有的 secrets.json 能用: 不重新生成, 不显示', out)
ok(open(fake.R + '/secrets.json', encoding='utf-8').read() == json.dumps({'token_key': mine}) + '\n' and meta(fake.R + '/secrets.json') == '640 0:997',
   '已有的 secrets.json 能用: 内容没有动')
ok('把 secrets.json 改成 root:mitm 640(内容没有动)' in out, '已有的 secrets.json 能用: 属主权限不对, 改成 root:mitm 640', out)

# ---------- 8. 已经部署过的服务器 ----------
fake, base = world()
os.makedirs(fake.R)
write(fake.R + '/token_store.py', '# 别人改过的文件\n')
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 5 步(文件)' in out and 'tools/sync_server.py' in out and '不覆盖已有的文件' in out, '已经部署过: 内容不一样的文件拒绝覆盖, 指向同步工具', out)
ok(open(fake.R + '/token_store.py', encoding='utf-8').read() == '# 别人改过的文件\n' and first(fake, install.PYTHON, '-m', 'venv') == -1
   and not os.path.exists(fake.R + '/secrets.json'), '已经部署过: 文件没有动, 后面的步骤没有做', out)

# ---------- 9. 系统不是 Ubuntu 22.04 ----------
for ver in (('ubuntu', '24.04'), ('debian', '12')):
    fake, base = world()
    fake.os = {'ID': ver[0], 'VERSION_ID': ver[1], 'PRETTY_NAME': '%s %s' % ver}
    code, out = run(fake, base)
    ok(code == 1 and '[停] 系统是 %s %s' % ver in out and '只在 Ubuntu 22.04 上验证过' in out, '系统是 %s %s: 只核对时标"停"' % ver, out)
    code, out = run(fake, base + ['--run'])
    ok(code == 1 and '停在第 1 步(环境)' in out and '不继续' in out and not mutating(fake), '系统是 %s %s: --run 一步都不做' % ver, out)

# ---------- 10. 已经在但不对的, 不去"修" ----------
fake, base = world()
run(fake, base + ['--run'])
fake.calls.clear()
fake.lost = ['libfoo.so.1']
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 8 步(微信)' in out and '找不到这些(退出码 0): libfoo.so.1' in out and '不重装、不升级' in out, '微信缺系统库: 停在第 8 步, 写明缺哪个库', out)
fake.lost = []
pip = fake.R + '/venv/bin/pip'
fake.venv_pkgs.discard('mitmproxy==10.4.2')
code, out = run(fake, base + ['--run'])
ok(code == 0 and first(fake, pip, 'install') > -1 and 'mitmproxy==10.4.2' in fake.venv_pkgs,
   '虚拟环境里少一个包: 按 requirements.txt 再装一遍, 装完了', out)
fake.calls.clear()
fake.venv_pkgs.add('something-extra==1.0')
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 7 步(虚拟环境)' in out and '多出来或者版本不同: something-extra==1.0' in out and first(fake, pip, 'install') > -1,
   '虚拟环境里多出来一个包: 装过之后核对不过, 停在第 7 步并写明多出来的是什么(脚本不卸任何东西)', out)
fake.venv_pkgs.discard('something-extra==1.0')
os.remove(fake.ETC + '/token_store.service')
write(fake.ETC + '/token_store.service', '# 别人放在这里的单元文件\n')
code, out = run(fake, base + ['--run'])
ok(code == 1 and '停在第 9 步(单元)' in out and '不是指向' in out and '不覆盖' in out and open(fake.ETC + '/token_store.service', encoding='utf-8').read() == '# 别人放在这里的单元文件\n',
   '单元目录里有别人的文件: 停在第 9 步, 不覆盖', out)

# ---------- 11. 代理换了证书 ----------
fake, base = world()
run(fake, base + ['--run'])
fake.calls.clear()
fake.make_ca(BODY_B)                                         # 代理重新生成了证书(两张证书的文件都换了)
code, out = run(fake, base + ['--run'])
ok(code == 0 and '安装完成' in out, '代理换了证书: --run 做完', out)
ok(cert(fake, '-D') > -1 and cert(fake, '-D') < cert(fake, '-A') and fake.nss[db_of(fake)][install.CA_NICK] == BODY_B, '代理换了证书: NSS 证书库里先删旧的、再加新的', out)
ok(open(os.path.join(fake.CA, 'evcharge-mitm.crt'), 'rb').read() == open(os.path.join(fake.R, 'conf', install.CA_NAME), 'rb').read()
   and first(fake, 'update-ca-certificates') > -1, '代理换了证书: 系统证书库里的也换成新的, 重新运行了 update-ca-certificates')
ok(first(fake, 'systemctl', 'restart', 'evcharge-wechat.service') > -1 and '删掉了 wxuser 证书库里旧的' in out, '代理换了证书: 微信在运行, 重启了它', out)

shutil.rmtree(WORLD, ignore_errors=True)
print('\n共 %d 项, 没通过 %d 项' % (n, bad))
sys.exit(1 if bad else 0)
