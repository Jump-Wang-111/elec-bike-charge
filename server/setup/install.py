#!/usr/bin/env python3
"""服务端安装脚本。在一台新的 Ubuntu 22.04 上, 把仓库的 server/ 装成 /opt/evcharge/: 建用户、装系统包和微信、配好 systemd 单元。

在服务器上, 仓库的 server/ 目录里以 root 运行(先把仓库克隆下来, 或者解开源码包):
  sudo python3 setup/install.py --wechat-package <微信的 .deb 文件>            只核对: 逐项报告 就绪 / 没有 / 不对 / 要人做, 不改任何东西
  sudo python3 setup/install.py --wechat-package <微信的 .deb 文件> --run      按顺序补上缺的。每一步做完重新核对, 不通过就停下,
                                                                           写明停在哪一步、停下之前做了哪些改动。修好之后运行同一条命令:
                                                                           已经就绪的步骤不动, 从没做完的那一步继续
微信的 .deb 从微信官网下载 Linux 版(x86_64)。脚本只认包名是 wechat、架构是 amd64 的 .deb。

十二步(每一步先核对, 缺了才做; 步骤之间的依赖就是这个顺序):
  1 环境     Ubuntu 22.04、x86_64、Python 3.10 以上、systemd
  2 系统包   PACKAGES 里列的(apt-get install)
  3 用户     mitm(跑代理, 不能登录)、wxuser(跑微信)
  4 目录     /opt/evcharge 和它下面的数据、证书、安装包、名单、备份目录(属主和权限见 DIRS)
  5 文件     仓库 server/ 下的入库文件 -> /opt/evcharge/(root:root, .sh 755, 其余 644)
  6 配置     secrets.json(不在就生成一个 32 位十六进制的访问密钥; 已有的只核对格式和权限, 不改、不显示)、
             platform.json、notify.json(这两个不在就从同目录的模板复制)
  7 虚拟环境 /opt/evcharge/venv, 按 requirements.txt 装(要能访问 PyPI)。上一次运行装到一半失败之后再运行, 从这一步继续:
             pip 只装、不卸, requirements.txt 之外多出来的包这里去不掉, 做完之后的核对会列出来
  8 微信     --wechat-package 指的官方 .deb
  9 单元     systemd/ 里的 11 个单元链接到 /etc/systemd/system/; 带 [Install] 的 8 个(5 个服务、3 个定时器)设为开机启动
  10 证书    启动一次代理, 生成 mitmproxy 的证书; 装进系统证书库和 wxuser 的 NSS 证书库(微信认的是后者)
  11 启动    5 个服务、3 个定时器
  12 检查    令牌服务能应答 ping、代理只监听 127.0.0.1:8080、重定向规则都在
之后剩下的事要人做, 脚本最后会列出来(做法见 docs/服务端部署.md)。

不改的东西: 服务器上才有的文件的内容(secrets.json、notify.json、platform.json, 数据, 证书, 备份); 已经装着的微信;
已有用户的设置; 虚拟环境里 requirements.txt 之外的包(只装、不卸)。服务器目录里已经有内容不同的入库文件时, 这个脚本拒绝覆盖:
那台服务器已经部署过, 更新文件用 tools/sync_server.py。

--dir、--units-at、--ca-at 三个选项只给演练用(tests/tools/rehearse_install.py): 把安装目录、单元目录、系统证书目录换到临时目录,
再把执行命令的那一层换成假的, 检查脚本的顺序和每一步的核对。单元文件和 shell 脚本里写的仍然是 /opt/evcharge/…,
所以换了目录装出来的东西不能运行。

退出码: 0 全部就绪(或安装完成); 1 有没有就绪的(只核对), 或 --run 中途停下; 2 没法运行(用法不对、不是 root、一开始就缺东西)
"""
import argparse
import hashlib
import json
import os
import grp
import pwd
import re
import secrets
import stat
import subprocess
import sys
import time
import types
from collections import namedtuple

Item = namedtuple('Item', 'tag text')                 # 一项核对结果
READY, MISSING, WRONG, HUMAN, HALT = '就绪', '没有', '不对', '要人做', '停'
# --run 里要动手的只有"没有"和"不对"; "要人做"的只报告; "停"的连 --run 也不继续

REMOTE = '/opt/evcharge'                               # 安装目录: 仓库的 server/ 在服务器上的位置
ETC_SYSTEMD = '/etc/systemd/system'                    # 单元链接所在的目录
CA_DIR = '/usr/local/share/ca-certificates'            # 系统证书目录(update-ca-certificates 读这里)
OS_RELEASE = '/etc/os-release'
PYTHON = '/usr/bin/python3'                            # 单元文件里用的都是这一个
MITM, WXUSER = 'mitm', 'wxuser'
CA_NICK = 'evcharge-mitm'                              # 证书的文件名(<昵称>.crt)和它在 NSS 证书库里的昵称
CA_NAME = 'mitmproxy-ca-cert.pem'                      # 代理生成的证书(公钥部分), 在安装目录的 conf/ 下
CA_KEY = 'mitmproxy-ca.pem'                            # 代理生成的证书和私钥
CA_WAIT_SEC = 60                                      # 代理启动后最多等多少秒让它生成证书
PING_WAIT_SEC = 15                                    # 令牌服务启动后最多等多少秒让它应答 ping
WECHAT_BIN = '/opt/wechat/wechat'                     # 微信的 .deb 装出来的程序和启动它的链接
WECHAT_LINK = '/usr/bin/wechat'
SERVICES = ('evcharge-redirect.service', 'token_store.service', 'evcharge-mitm.service', 'evcharge-xvfb.service', 'evcharge-wechat.service')   # 启动的顺序
TIMERS = ('evcharge-renew.timer', 'evcharge-wechat-keepalive.timer', 'evcharge-devices.timer')

# 服务器上才有的东西: 不入库, 安装脚本也不装(和 tools/sync_server.py 里的两份名单相同; tests/tools/rehearse_install.py 核对)
SERVER_ONLY_FILES = {'secrets.json', 'notify.json', 'platform.json', 'token.json', 'fixes.json', 'fixes.lock'}
SERVER_ONLY_DIRS = {'data', 'app', 'piles', 'conf', 'venv', 'backup', '_sync', '_migrate', '__pycache__'}

# 系统包。第一组(前 10 个): 脚本、单元文件和部署工具要用到的命令所在的包。第二组: 微信客户端用到的图形库和字体 ——
# 线上服务器 2026-11-22 手动装的那些(apt-mark showmanual 核对过, 2026-12-14)。微信的 .deb 自己只声明了一个依赖(fonts-noto-cjk),
# 其余逐个是不是必需没有验证; 装了之后第 8 步用 ldd 核对微信用到的系统库都找得到
PACKAGES = (
    'xvfb', 'xdotool', 'imagemagick', 'dbus', 'python3-venv', 'libnss3-tools', 'ca-certificates', 'openssl', 'iptables', 'curl',
    'dbus-x11', 'python3-pip', 'fonts-noto-cjk', 'libnss3', 'x11-xserver-utils', 'libasound2', 'libatk-bridge2.0-0', 'libatk1.0-0',
    'libcairo2', 'libdrm2', 'libegl1', 'libgbm1', 'libgl1', 'libpango-1.0-0', 'libpangocairo-1.0-0', 'libwayland-client0', 'libxcb1',
    'libx11-xcb1', 'libxcomposite1', 'libxcursor1', 'libxi6', 'libxinerama1', 'libxkbcommon-x11-0', 'libxkbcommon0', 'libxrandr2',
    'libxss1', 'libxtst6',
)
# 目录(安装目录下的相对路径、权限、属主)。和线上服务器上的一样(2026-12-14 清点)
DIRS = (
    ('', 0o755, 'root'), ('data', 0o755, MITM), ('conf', 0o755, MITM), ('app', 0o755, 'root'), ('app/incoming', 0o755, 'root'),
    ('piles', 0o755, 'root'), ('piles/incoming', 0o755, 'root'), ('backup', 0o755, 'root'), ('venv', 0o755, 'root'),
    ('systemd', 0o755, 'root'),
)


class Stop(Exception):
    """做不下去了: 停下, 不再往后做"""


def tail(text, n=12):
    """命令输出的最后几行(每行最多 200 个字符): 失败时给人看的"""
    return '\n'.join('      ' + l.rstrip()[:200] for l in [l for l in text.splitlines() if l.strip()][-n:])


def listing(names, per_line=4):
    """把一串名字排成几行"""
    names = list(names)
    return '\n'.join('      ' + ', '.join(names[i:i + per_line]) for i in range(0, len(names), per_line))


def mode_of(rel):
    return 0o755 if rel.endswith('.sh') else 0o644


def owner_name(st):
    """属主和属组的名字; 没有对应用户名、组名的写编号"""
    try:
        return '%s:%s' % (pwd.getpwuid(st.st_uid).pw_name, grp.getgrgid(st.st_gid).gr_name)
    except KeyError:
        return '%d:%d' % (st.st_uid, st.st_gid)


def pem_body(text):
    """一段文字里 PEM 证书的主体(base64 那一段, 去掉换行); 没有证书时是空串"""
    m = re.search(r'-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----', text, re.S)
    return re.sub(r'\s+', '', m.group(1)) if m else ''


def same_file(a, b):
    """两个普通文件的内容是不是一样"""
    with open(a, 'rb') as fa, open(b, 'rb') as fb:
        return hashlib.sha256(fa.read()).digest() == hashlib.sha256(fb.read()).digest()


def pem_body_of(path):
    """PEM 文件里证书的主体"""
    with open(path, encoding='ascii') as f:
        return pem_body(f.read())


class Shell:
    """对外的动作: 执行命令、查用户和组、读系统版本。只用标准库。演练(tests/tools/rehearse_install.py)把它整个换成假的"""

    def run(self, *cmd, env=None):
        """执行一条命令(不经过 shell), 返回 (退出码, 标准输出和标准错误合在一起的文字)"""
        try:
            r = subprocess.run(cmd, capture_output=True, env=env)
        except FileNotFoundError:
            raise Stop('找不到命令 %s' % cmd[0])
        return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace')

    def user(self, name):
        """用户的信息: (uid, gid, 家目录, 登录 shell); 没有这个用户时 None"""
        rc, out = self.run('getent', 'passwd', name)
        if rc != 0:
            return None
        f = out.strip().split(':')                     # name:x:uid:gid:gecos:home:shell
        return int(f[2]), int(f[3]), f[5], f[6]

    def groups(self, name):
        """用户在哪些组里(第一项是主组); 没有这个用户时空列表"""
        rc, out = self.run('id', '-nG', name)
        return out.split() if rc == 0 else []

    def os_release(self):
        """/etc/os-release 里的各项"""
        d = {}
        with open(OS_RELEASE, encoding='utf-8') as f:
            for line in f:
                k, _, v = line.strip().partition('=')
                if v:
                    d[k] = v.strip('"')
        return d

    def euid(self):
        return os.geteuid()

    def machine(self):
        return os.uname().machine


def source_files(src):
    """仓库的 server/ 下要安装的文件: [安装目录下的相对路径]。服务器上才有的东西、备份、字节码缓存不装
    (在已经部署过的机器上的克隆里运行时, 这些文件可能就在本地的 server/ 下)"""
    out = []
    for dp, dns, fns in os.walk(src):
        dns[:] = sorted(d for d in dns if d not in SERVER_ONLY_DIRS and d != '__pycache__')
        for n in sorted(fns):
            rel = os.path.relpath(os.path.join(dp, n), src).replace(os.sep, '/')
            if not server_only(rel):
                out.append(rel)
    return sorted(out)


def server_only(rel):
    """安装目录下这个相对路径是不是服务器上才有的东西(名单里的文件; data/、app/ 这些目录下的; 旧备份; 锁文件; 字节码缓存)"""
    return (rel in SERVER_ONLY_FILES or rel.split('/')[0] in SERVER_ONLY_DIRS or '.bak-' in rel
            or rel.endswith(('.lock', '.tmp', '.pyc')) or '__pycache__' in rel.split('/'))


class Installer:
    def __init__(self, sh, remote, etc, ca_dir, wechat_package):
        self.sh = sh
        self.src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # 仓库的 server/(这个脚本在它的 setup/ 下)
        self.R, self.etc, self.ca_dir = remote, etc, ca_dir
        self.wechat_package = wechat_package
        self.done = []                               # --run 里做过的改动, 一项一句话
        self._platform_addr = None                   # 服务器上那份 platform_addr.py(核对 platform.json 时用)
        self.steps = [Step1(self), Step2(self), Step3(self), Step4(self), Step5(self), Step6(self), Step7(self), Step8(self),
                      Step9(self), Step10(self), Step11(self), Step12(self)]

    def path(self, rel=''):
        return os.path.join(self.R, rel) if rel else self.R

    def record(self, step, text):
        self.done.append('第 %d 步: %s' % (step, text))

    def must(self, *cmd, what, env=None):
        """执行一条必须成功的命令。失败时抛 Stop, 带上执行的命令和输出的最后几行"""
        rc, out = self.sh.run(*cmd, env=env)
        if rc != 0:
            raise Stop('%s失败(退出码 %d)\n   执行的命令: %s\n%s' % (what, rc, ' '.join(cmd), tail(out)))

    def write(self, path, data, mode, uid=0, gid=0):
        """新写一个文件。临时文件一开始就只有 root 能读, 写完、定好属主和权限之后, 再一步换过去
        (别的程序不会读到写了一半的文件, 也读不到权限还没收紧的那一瞬间)"""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.install-new'                  # 上一次运行中途被杀掉时会留下它: 只可能来自这个脚本, 先清掉
        if os.path.lexists(tmp):
            os.remove(tmp)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            os.chown(tmp, uid, gid)
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except BaseException:
            if os.path.lexists(tmp):
                os.remove(tmp)
            raise

    def meta_text(self, path, mode, uid, gid, want_name):
        """(属主和权限对不对, 描述现状的文字)。调用方先确认文件在"""
        st = os.lstat(path)
        ok = (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid) == (mode, uid, gid)
        if ok:
            return True, '%s %o' % (want_name, mode)
        return False, '属主和权限是 %s %o, 应当是 %s %o' % (owner_name(st), stat.S_IMODE(st.st_mode), want_name, mode)

    def fix_meta(self, path, mode, uid, gid):
        """已有文件的属主或权限不对时改过来(内容不动)"""
        st = os.lstat(path)
        if (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid) != (mode, uid, gid):
            os.chown(path, uid, gid)
            os.chmod(path, mode)
            return True
        return False

    def mitm_ids(self):
        """mitm 用户的 (uid, gid); 这个用户还没有时 (-1, -1)"""
        u = self.sh.user(MITM)
        return (u[0], u[1]) if u else (-1, -1)

    def active(self, unit):
        rc, out = self.sh.run('systemctl', 'is-active', unit)
        return rc == 0 and out.strip() == 'active'

    def platform_addr(self):
        """仓库的 server/ 里那份 platform_addr.py(读接口地址、核对格式的规则只有它一份; 第 5 步做完后安装目录里那份和它相同)。
        直接读源码执行, 不经 import 系统: 不写字节码缓存(只核对时不在任何地方留下东西), 也不执行安装目录里的代码。文件不在时 None"""
        p = os.path.join(self.src, 'platform_addr.py')
        if self._platform_addr is None and os.path.isfile(p):
            ns = {'__name__': 'evcharge_platform_addr', '__file__': p}
            with open(p, encoding='utf-8') as f:
                exec(compile(f.read(), p, 'exec'), ns)     # 它的顶层只有 import、函数和一个常量; 命令行入口在 __name__ 判断之后
            self._platform_addr = types.SimpleNamespace(api_base=ns['api_base'])
        return self._platform_addr

    # ---------- 只核对 ----------
    def check_only(self):
        print('== 只核对(没有改动任何东西): 安装目录 %s, 单元目录 %s' % (self.R, self.etc))
        print('   仓库的 server/: %s' % self.src)
        pending, human, halt = 0, 0, 0
        for s in self.steps:
            try:
                items = s.check()
            except Stop as e:                       # 核对本身就问不出结果: 当成"停"报告出来, 后面的步骤照常核对
                items = [Item(HALT, str(e))]
            pending += sum(x.tag in (MISSING, WRONG) for x in items)
            halt += sum(x.tag == HALT for x in items)
            human += sum(x.tag == HUMAN for x in items)
            self.show(s, items)
        return self.conclusion(pending, human, halt)

    def show(self, s, items):
        print('第 %d 步 %s' % (s.n, s.title))
        for x in items:
            print('   [%s] %s' % (x.tag, x.text))

    def conclusion(self, pending, human, halt):
        if halt:
            print('结论: 有 %d 项标着"停"(见上), 这个安装脚本不在这种环境里继续。只核对了, 没有改动' % halt)
            return 1
        if pending:
            print('结论: 有 %d 项没有就绪(见上)。只核对了, 没有改动; 加 --run 才安装' % pending)
            return 1
        if human:
            print('结论: 机器上的事都就绪了; 要人做的还有 %d 件' % human)
            self.human_steps()
        else:
            print('结论: 全部就绪')
        return 0

    def human_steps(self):
        print('要人做的(做法见 docs/服务端部署.md 的"要人做的事"):')
        for t in ('微信小号扫码登录, 登录后在微信里打开一次"车充安"小程序',
                  '填通知邮箱: 编辑 /opt/evcharge/notify.json, 然后 python3 /opt/evcharge/notify.py test 发一封测试邮件',
                  '让 8734 端口能从 App 所在的网络访问到(防火墙、安全组; 传输不加密)',
                  '在 App 里填服务器地址: http://<地址>:<端口>/?key=<访问密钥>。访问密钥在 /opt/evcharge/secrets.json 的 token_key'):
            print('   - ' + t)

    # ---------- --run ----------
    def run(self):
        print('== 安装(--run): 安装目录 %s, 单元目录 %s' % (self.R, self.etc))
        print('   从仓库的 server/ 装: %s' % self.src)
        if os.path.realpath(self.src) == os.path.realpath(self.R):
            print('STOP: 这个脚本就在安装目录里(%s), 没有可以装的源。请从仓库的克隆里运行。什么都没有改动' % self.R)
            return 2
        code = self.preflight()
        if code is not None:
            return code
        try:
            for s in self.steps:
                bad = [x for x in s.check() if x.tag != READY and x.tag != HUMAN]
                if not bad:
                    print('第 %d 步 %s: 已经就绪' % (s.n, s.title))
                    continue
                print('第 %d 步 %s: 要做' % (s.n, s.title))
                for x in bad:
                    print('   [%s] %s' % (x.tag, x.text))
                if any(x.tag == HALT for x in bad):
                    raise Stop('上面标着"停"的这一项不通过, 不继续')
                n0 = len(self.done)
                s.act()
                bad = [x for x in s.check(wait=True) if x.tag != READY and x.tag != HUMAN]
                if bad:
                    raise Stop('做完之后重新核对, 仍然没有就绪:\n%s' % '\n'.join('   [%s] %s' % (x.tag, x.text) for x in bad))
                print('   做完, 核对通过%s' % ('; 改了 %d 处' % (len(self.done) - n0) if len(self.done) > n0 else ''))
        except Stop as e:
            print('!! 停在第 %d 步(%s): %s' % (s.n, s.title, e))
            print('停下之前一共做了 %d 处改动:' % len(self.done))
            for d in self.done:
                print('   - ' + d)
            print('排查之后重新运行同一条命令: 已经就绪的步骤不动, 从没做完的这一步继续')
            return 1
        print('== 安装完成, 一共做了 %d 处改动' % len(self.done))
        for d in self.done:
            print('   - ' + d)
        print('机器上的事都做完了。剩下的事要人做:')
        self.human_steps()
        return 0

    def preflight(self):
        """--run 一开始就核对第 8 步要用的安装包: 缺了就什么都还没有改的时候退出。返回退出码; 可以继续时 None"""
        if all(x.tag in (READY, HUMAN) for x in self.steps[7].check()):
            return None
        if not self.wechat_package:
            print('STOP: 第 8 步要装微信客户端, 但没有给 --wechat-package <微信的 .deb 文件>。什么都没有改动')
            return 2
        if not os.path.isfile(self.wechat_package):
            print('STOP: --wechat-package 指的文件不存在: %s。什么都没有改动' % self.wechat_package)
            return 2
        rc, out = self.sh.run('dpkg-deb', '-f', self.wechat_package, 'Package', 'Architecture', 'Version')
        f = out.split()
        if rc != 0 or len(f) != 3 or f[0] != 'wechat' or f[1] != 'amd64':
            print('STOP: --wechat-package 指的不是微信的 .deb 包(包名、架构、版本应当读出 wechat amd64 <版本>, 实际读出: %s)。'
                  '什么都没有改动' % (out.strip().replace('\n', ' ') or '读不出'))
            return 2
        return None


class Step:
    n, title = 0, ''

    def __init__(self, i):
        self.i = i

    @property
    def R(self):
        return self.i.R

    @property
    def sh(self):
        return self.i.sh

    def check(self, wait=False):
        """wait: --run 里做完之后的那次核对可以等一等(服务刚启动时要几秒钟才应答)"""
        raise NotImplementedError

    def act(self):
        pass


class Step1(Step):
    n, title = 1, '环境'

    def check(self, wait=False):
        it = []
        o = self.sh.os_release()
        ok = o.get('ID') == 'ubuntu' and o.get('VERSION_ID') == '22.04'
        it.append(Item(READY if ok else HALT, '系统是 %s%s' % (o.get('PRETTY_NAME', o.get('ID', '读不到 /etc/os-release')),
                                                             '' if ok else ': 这个安装脚本只在 Ubuntu 22.04 上验证过, 不继续')))
        it.append(Item(READY if self.sh.machine() == 'x86_64' else HALT,
                       'CPU 架构是 %s(微信的 .deb 是 amd64 的)' % self.sh.machine()))
        it.append(Item(READY if sys.version_info >= (3, 10) else HALT, 'Python 是 %d.%d.%d' % sys.version_info[:3]))
        rc, out = self.sh.run('systemctl', '--version')
        m = re.search(r'systemd (\d+)', out)
        it.append(Item(READY if rc == 0 and m else HALT, 'systemd %s' % (m.group(1) if m else '问不到(systemctl --version 的退出码 %d)' % rc)))
        if all(x.tag == READY for x in it):
            return [Item(READY, '%s, %s, Python %s, systemd %s' % (it[0].text[len('系统是 '):], self.sh.machine(),
                                                                   '%d.%d.%d' % sys.version_info[:3], m.group(1)))]
        return it


class Step2(Step):
    n, title = 2, '系统包'

    def installed(self):
        """PACKAGES 里已经装好的"""
        rc, out = self.sh.run('dpkg-query', '-W', '-f=${Package} ${Status}\n', *PACKAGES)
        if rc != 0 and not out.strip():
            raise Stop('问 dpkg 哪些包装了的时候出错(退出码 %d):\n%s' % (rc, tail(out)))
        have = {f[0] for f in (l.split() for l in out.splitlines()) if len(f) == 4 and f[1:] == ['install', 'ok', 'installed']}
        return have

    def check(self, wait=False):
        miss = [p for p in PACKAGES if p not in self.installed()]
        if miss:
            return [Item(MISSING, '还没有装的系统包 %d 个(一共 %d 个):\n%s' % (len(miss), len(PACKAGES), listing(miss)))]
        return [Item(READY, '%d 个系统包都已安装' % len(PACKAGES))]

    def act(self):
        env = dict(os.environ, DEBIAN_FRONTEND='noninteractive')
        miss = [p for p in PACKAGES if p not in self.installed()]
        self.i.must('apt-get', 'update', what='apt-get update', env=env)
        self.i.must('apt-get', 'install', '-y', *miss, what='安装系统包', env=env)
        self.i.record(2, '装了系统包 %s' % ' '.join(miss))


class Step3(Step):
    n, title = 3, '用户'

    def check(self, wait=False):
        it = []
        m, w = self.sh.user(MITM), self.sh.user(WXUSER)
        if m is None:
            it.append(Item(MISSING, '用户 %s 还没有(跑代理的用户, 不能登录)' % MITM))
        else:
            it.append(Item(READY if m[3] == '/usr/sbin/nologin' else WRONG,
                           '用户 %s 的登录 shell 是 %s%s' % (MITM, m[3], '' if m[3] == '/usr/sbin/nologin' else ', 应当是 /usr/sbin/nologin')))
            g = self.sh.groups(MITM)
            it.append(Item(READY if g == [MITM] else WRONG, '用户 %s 在这些组里: %s%s' % (
                MITM, ' '.join(g) or '查不到', '' if g == [MITM] else '(应当只有 %s)' % MITM)))
        if w is None:
            it.append(Item(MISSING, '用户 %s 还没有(跑微信的用户)' % WXUSER))
        else:
            ok = os.path.isdir(w[2]) and os.lstat(w[2]).st_uid == w[0]
            it.append(Item(READY if ok else WRONG, '用户 %s 的家目录是 %s%s' % (WXUSER, w[2], '' if ok else ', 它不存在或者不属于这个用户')))
            g = self.sh.groups(WXUSER)
            it.append(Item(READY if g == [WXUSER] else WRONG, '用户 %s 在这些组里: %s%s' % (
                WXUSER, ' '.join(g) or '查不到', '' if g == [WXUSER] else '(应当只有 %s)' % WXUSER)))
        return [Item(READY, '用户 %s 和 %s 都在, 设置和预期的一样' % (MITM, WXUSER))] if all(x.tag == READY for x in it) else it

    def act(self):
        made = []
        if self.sh.user(MITM) is None:
            self.i.must('useradd', '-r', '-M', '-s', '/usr/sbin/nologin', MITM, what='建用户 %s' % MITM)
            made.append(MITM)
        if self.sh.user(WXUSER) is None:
            self.i.must('useradd', '-m', '-s', '/bin/sh', WXUSER, what='建用户 %s' % WXUSER)
            made.append(WXUSER)
        if not made:
            raise Stop('用户已经在, 但有的地方和预期不一样(见上)。安装脚本不改已有的用户')
        self.i.record(3, '建了用户 %s' % '、'.join(made))


class Step4(Step):
    n, title = 4, '目录'

    def check(self, wait=False):
        it = []
        gone = []
        uid, gid = self.i.mitm_ids()
        for rel, mode, owner in DIRS:
            p = self.i.path(rel)
            if not os.path.lexists(p):
                gone.append(p)
                continue
            if not os.path.isdir(p) or os.path.islink(p):
                it.append(Item(WRONG, '%s 不是目录(或者是链接)' % p))
            elif owner != 'root' and uid < 0:
                it.append(Item(WRONG, '%s 的属主应当是 %s, 但这个用户还没有' % (p, owner)))
            else:
                want = (0, 0, 'root:root') if owner == 'root' else (uid, gid, MITM + ':' + MITM)
                ok, how = self.i.meta_text(p, mode, want[0], want[1], want[2])
                it.append(Item(READY if ok else WRONG, '%s: %s' % (p, how)))
        if gone:
            it.insert(0, Item(MISSING, '还没有的目录 %d 个:\n%s' % (len(gone), listing(gone, 3))))
        if len(it) == len(DIRS):
            return [Item(READY, '安装目录和它下面的 %d 个目录都在, 属主和权限都对' % (len(DIRS) - 1))]
        return it

    def act(self):
        made, fixed = [], []
        uid, gid = self.i.mitm_ids()
        for rel, mode, owner in DIRS:
            p = self.i.path(rel)
            if not os.path.lexists(p):
                os.makedirs(p)                        # 中间的目录(安装目录本身)一并建出来, 下面统一定属主和权限
                made.append(p)
            want = (0, 0) if owner == 'root' else (uid, gid)
            if self.i.fix_meta(p, mode, want[0], want[1]):
                fixed.append(p)
        if made:
            self.i.record(4, '建了目录 %s' % '、'.join(made))
        if fixed:
            self.i.record(4, '改了这些目录的属主或权限: %s' % '、'.join(fixed))
        if not made and not fixed:
            raise Stop('目录都在, 但有不是目录的(见上)。安装脚本不删、不挪已有的东西')


class Step5(Step):
    n, title = 5, '文件'

    def report(self):
        """(一致的, 内容不同的, 没有的, 内容一致但属主或权限不对的, 服务器上多出来的文件)"""
        same, diff, miss, meta, extra = 0, [], [], [], []
        srcs = source_files(self.i.src)
        for rel in srcs:
            p = self.i.path(rel)
            if not os.path.lexists(p):
                miss.append(rel)
            elif not os.path.isfile(p) or os.path.islink(p):
                meta.append('%s 不是普通文件(或者是链接)' % rel)
            elif not same_file(os.path.join(self.i.src, rel), p):
                diff.append(rel)
            else:
                same += 1
                st = os.lstat(p)
                if (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid) != (mode_of(rel), 0, 0):
                    meta.append('%s 的属主或权限是 %s %o, 应当是 root:root %o' % (rel, owner_name(st), stat.S_IMODE(st.st_mode), mode_of(rel)))
        known = set(srcs)
        for dp, dns, fns in os.walk(self.R):
            dns[:] = [d for d in dns if os.path.relpath(os.path.join(dp, d), self.R).replace(os.sep, '/') not in SERVER_ONLY_DIRS]
            for n in fns:
                rel = os.path.relpath(os.path.join(dp, n), self.R).replace(os.sep, '/')
                if rel not in known and not server_only(rel):
                    extra.append(rel)
        return same, diff, miss, meta, extra

    def check(self, wait=False):
        same, diff, miss, meta, extra = self.report()
        it = []
        if not (diff or miss or meta):
            it.append(Item(READY, '仓库 server/ 下的 %d 个文件都在, 内容、属主和权限都对' % same))
        else:
            if miss:
                it.append(Item(MISSING, '还没有的文件 %d 个(一共 %d 个):\n%s' % (len(miss), same + len(diff) + len(miss), listing(miss))))
            if diff:
                it.append(Item(WRONG, '内容和仓库里不一样的文件:\n%s' % listing(diff)))
            for text in meta:
                it.append(Item(WRONG, text))
        if extra:
            it.append(Item(READY, '服务器上多出来的文件(不是这个脚本管的, 只列出来):\n%s' % listing(sorted(extra))))
        return it

    def act(self):
        # 先看一遍有没有内容不一样的: 有就什么都还没有装的时候停下
        for rel in source_files(self.i.src):
            src, p = os.path.join(self.i.src, rel), self.i.path(rel)
            if os.path.isfile(p) and not os.path.islink(p) and not same_file(src, p):
                raise Stop('服务器目录里已经有内容不一样的 %s。这台服务器已经部署过: 更新文件用本机的 tools/sync_server.py'
                          '(只部署提交过的文件, 先备份, 在安全窗口里换入, 重启并检查, 不通过就回滚)。这个脚本不覆盖已有的文件' % rel)
        made, fixed = [], []
        for rel in source_files(self.i.src):
            src, p = os.path.join(self.i.src, rel), self.i.path(rel)
            if not os.path.lexists(p):
                with open(src, 'rb') as f:
                    self.i.write(p, f.read(), mode_of(rel))
                made.append(rel)
            elif self.i.fix_meta(p, mode_of(rel), 0, 0):
                fixed.append(rel)
        if made:
            self.i.record(5, '装了仓库 server/ 下的 %d 个文件' % len(made))
        if fixed:
            self.i.record(5, '改了 %d 个文件的属主或权限(内容没有动)' % len(fixed))


class Step6(Step):
    n, title = 6, '配置'

    @staticmethod
    def key_length(path):
        """secrets.json 里访问密钥的长度。文件不能用时抛 ValueError(原因里不带文件的内容)"""
        try:
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
        except ValueError as e:
            raise ValueError('它不是合法的 JSON(%s)' % e)
        k = d.get('token_key') if isinstance(d, dict) else None
        if not isinstance(k, str) or len(k) < 16:
            raise ValueError('里面没有 token_key, 或者它不足 16 位')
        return len(k)

    @staticmethod
    def notify_lacking(path):
        """notify.json 里还没有填的项; 文件读不出格式时抛 ValueError"""
        try:
            with open(path, encoding='utf-8') as f:
                o = json.load(f)
        except ValueError as e:
            raise ValueError('它不是合法的 JSON(%s)' % e)
        if not isinstance(o, dict):
            raise ValueError('它的内容不是一个对象')
        return [k for k in ('smtp_host', 'smtp_port', 'user', 'password', 'to') if not o.get(k)]

    @staticmethod
    def is_template(path, template):
        """notify.json 的内容和模板 notify.example.json 是不是一样(模板里每一项都是占位的文字, 只查"非空"查不出来)"""
        try:
            with open(path, encoding='utf-8') as f, open(template, encoding='utf-8') as g:
                return json.load(f) == json.load(g)
        except (OSError, ValueError):
            return False

    def check(self, wait=False):
        it = []
        gid = self.i.mitm_ids()[1]
        s, p, n = self.i.path('secrets.json'), self.i.path('platform.json'), self.i.path('notify.json')
        # secrets.json: 只核对格式和权限, 不显示内容
        if not os.path.lexists(s):
            it.append(Item(MISSING, 'secrets.json 还没有(访问密钥; --run 时生成一个)'))
        elif not os.path.isfile(s) or os.path.islink(s):
            it.append(Item(WRONG, 'secrets.json 不是普通文件'))
        else:
            try:
                n_key = self.key_length(s)
            except ValueError as e:
                it.append(Item(WRONG, 'secrets.json 不能用: %s。安装脚本不改已有的 secrets.json' % e))
            else:
                ok, how = self.i.meta_text(s, 0o640, 0, gid, 'root:' + MITM)
                it.append(Item(READY if ok else WRONG, 'secrets.json: 访问密钥 %d 位(没有显示), %s' % (n_key, how)))
        # platform.json: 用仓库里那份 platform_addr.py 核对
        if not os.path.lexists(p):
            it.append(Item(MISSING, 'platform.json 还没有(平台的接口地址; --run 时从模板复制)'))
        elif not os.path.isfile(p) or os.path.islink(p):
            it.append(Item(WRONG, 'platform.json 不是普通文件'))
        elif self.i.platform_addr() is None:
            it.append(Item(WRONG, '仓库的 server/ 里没有 platform_addr.py, 没法核对 platform.json'))
        else:
            try:
                base = self.i.platform_addr().api_base(p)
            except RuntimeError as e:
                it.append(Item(WRONG, 'platform.json 不能用: %s。它是服务器上的状态文件, 安装脚本不改已有的' % e))
            else:
                ok, how = self.i.meta_text(p, 0o644, 0, 0, 'root:root')
                it.append(Item(READY if ok else WRONG, 'platform.json: 接口地址 %s, %s' % (base, how)))
        # notify.json: 能用来发信才算就绪; 还是模板的内容时要人填(不挡安装: 续期没有邮箱照常运行, 只是发不出通知)
        if not os.path.lexists(n):
            it.append(Item(MISSING, 'notify.json 还没有(通知邮箱; --run 时从模板复制)'))
        elif not os.path.isfile(n) or os.path.islink(n):
            it.append(Item(WRONG, 'notify.json 不是普通文件'))
        else:
            try:
                lack = self.notify_lacking(n)
            except ValueError as e:
                it.append(Item(WRONG, 'notify.json 不能用: %s' % e))
            else:
                if lack:
                    it.append(Item(HUMAN, 'notify.json 还没有填这些项: %s。不填的话续期照常运行, 只是发不出通知邮件' % ', '.join(lack)))
                elif self.is_template(n, self.i.path('notify.example.json')):
                    it.append(Item(HUMAN, 'notify.json 还是模板的内容(smtp_host、user、password、to 要换成自己的)。'
                                         '不填的话续期照常运行, 只是发不出通知邮件'))
                else:
                    it.append(Item(READY, 'notify.json: 发信邮箱配好了'))
                ok, how = self.i.meta_text(n, 0o600, 0, 0, 'root:root')
                it.append(Item(READY if ok else WRONG, 'notify.json: %s' % how))
        return it

    def act(self):
        s = self.i.path('secrets.json')
        if not os.path.lexists(s):
            data = (json.dumps({'token_key': secrets.token_hex(16)}, indent=2) + '\n').encode()     # 32 位十六进制
            self.i.write(s, data, 0o640, 0, self.i.mitm_ids()[1])
            self.i.record(6, '生成了 secrets.json: 访问密钥是 32 位十六进制的随机串, 没有显示')
        for rel, mode in (('platform.json', 0o644), ('notify.json', 0o600)):
            p = self.i.path(rel)
            if not os.path.lexists(p):
                with open(os.path.join(self.i.src, rel[:-5] + '.example.json'), 'rb') as f:
                    self.i.write(p, f.read(), mode)
                self.i.record(6, '从模板复制了 %s' % rel)
        uid, gid = self.i.mitm_ids()
        for rel, mode, ids in (('secrets.json', 0o640, (0, gid)), ('platform.json', 0o644, (0, 0)), ('notify.json', 0o600, (0, 0))):
            p = self.i.path(rel)
            if os.path.isfile(p) and not os.path.islink(p) and self.i.fix_meta(p, mode, ids[0], ids[1]):
                self.i.record(6, '把 %s 改成 root:%s %o(内容没有动)' % (rel, MITM if rel == 'secrets.json' else 'root', mode))


class Step7(Step):
    n, title = 7, '虚拟环境'

    def requirements(self):
        with open(self.i.path('requirements.txt'), encoding='utf-8') as f:
            return {re.sub(r'[-_]+', '-', l.split('==')[0].lower()) + '==' + l.split('==')[1] for l in
                    (x.strip() for x in f) if l and '==' in l and not l.startswith('#')}

    def check(self, wait=False):
        py, pip = self.i.path('venv/bin/python'), self.i.path('venv/bin/pip')
        if not (os.path.isfile(py) and os.path.isfile(pip)):
            return [Item(MISSING, '虚拟环境还没有建(%s/venv)' % self.R)]
        rc, out = self.sh.run(pip, 'check')
        if rc != 0:
            return [Item(WRONG, '虚拟环境里 pip check 没有通过:\n%s' % tail(out))]
        rc, out = self.sh.run(pip, 'freeze')
        have = {re.sub(r'[-_]+', '-', l.split('==')[0].lower()) + '==' + l.split('==')[1] for l in out.split() if '==' in l}
        want = self.requirements()
        if have != want:
            less, more = sorted(want - have), sorted(have - want)
            return [Item(WRONG, '虚拟环境里的包和 requirements.txt 不一致。缺: %s; 多出来或者版本不同: %s'
                         % (', '.join(less) or '无', ', '.join(more) or '无'))]
        return [Item(READY, '虚拟环境里的 %d 个包和 requirements.txt 一致, pip check 通过' % len(want))]

    def act(self):
        """虚拟环境不在就建; 然后按 requirements.txt 装一遍(pip 只装、不卸: 上一次运行装到一半失败之后再运行, 从这里继续;
        requirements.txt 之外多出来的包这里去不掉, 做完之后的核对会列出来)"""
        py, pip = self.i.path('venv/bin/python'), self.i.path('venv/bin/pip')
        if not (os.path.isfile(py) and os.path.isfile(pip)):
            self.i.must(PYTHON, '-m', 'venv', self.i.path('venv'), what='建虚拟环境(python3 -m venv)')
            self.i.record(7, '建了虚拟环境 %s/venv' % self.R)
        rc, out = self.sh.run(pip, 'install', '-r', self.i.path('requirements.txt'))
        if rc != 0:
            raise Stop('往虚拟环境里装 requirements.txt 失败(退出码 %d; 这一步要能访问 PyPI)\n%s' % (rc, tail(out)))
        self.i.record(7, '按 requirements.txt 装了 mitmproxy 和它依赖的包')


class Step8(Step):
    n, title = 8, '微信'

    def version(self):
        """装着的微信的版本; 没有装时 None"""
        rc, out = self.sh.run('dpkg-query', '-W', '-f=${Package} ${Status} ${Version}\n', 'wechat')
        f = out.split()
        return f[4] if rc == 0 and f[1:4] == ['install', 'ok', 'installed'] else None

    def check(self, wait=False):
        v = self.version()
        if v is None:
            return [Item(MISSING, '微信客户端还没有安装(官方的 .deb, 包名 wechat; 安装时用 --wechat-package 指给脚本)')]
        it = []
        ok = os.path.islink(WECHAT_LINK) and os.path.realpath(WECHAT_LINK) == WECHAT_BIN and os.path.isfile(WECHAT_BIN)
        it.append(Item(READY if ok else WRONG, '微信 %s 已安装, %s%s' % (
            v, WECHAT_LINK, ' 指向 %s' % WECHAT_BIN if ok else ' 不是指向 %s 的链接(实际是 %s)' % (WECHAT_BIN, os.path.realpath(WECHAT_LINK)))))
        rc, out = self.sh.run('ldd', WECHAT_BIN)
        lost = sorted({l.split()[0] for l in out.splitlines() if 'not found' in l})
        it.append(Item(READY if rc == 0 and not lost else WRONG, '微信用到的系统库%s' % (
            '都找得到' if rc == 0 and not lost else '找不到这些(退出码 %d): %s' % (rc, ' '.join(lost) or tail(out, 3).strip()))))
        return [Item(READY, '微信 %s 已安装, %s 指向 %s, 它用到的系统库都找得到' % (v, WECHAT_LINK, WECHAT_BIN))] \
            if all(x.tag == READY for x in it) else it

    def act(self):
        if self.version() is not None:
            raise Stop('微信已经装着, 但有不对的地方(见上)。安装脚本不重装、不升级已装的微信')
        env = dict(os.environ, DEBIAN_FRONTEND='noninteractive')
        self.i.must('apt-get', 'update', what='apt-get update', env=env)
        self.i.must('apt-get', 'install', '-y', os.path.abspath(self.i.wechat_package), what='安装微信(.deb)', env=env)
        self.i.record(8, '用 %s 装了微信' % self.i.wechat_package)


class Step9(Step):
    n, title = 9, '单元'

    def units(self):
        """systemd/ 下的单元: [(单元名, 要不要设为开机启动)]。[Install] 段里有 WantedBy= 的要"""
        out = []
        d = self.i.path('systemd')
        for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            want, section = False, ''
            with open(os.path.join(d, n), encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line.startswith('['):
                        section = line
                    elif section == '[Install]' and line.startswith('WantedBy='):
                        want = True
            out.append((n, want))
        return out

    def linked(self, name):
        p = os.path.join(self.i.etc, name)
        return os.path.islink(p) and os.path.realpath(p) == os.path.realpath(self.i.path('systemd/' + name))

    def state(self, name):
        rc, out = self.sh.run('systemctl', 'is-enabled', name)
        return out.strip()

    def check(self, wait=False):
        it = []
        units = self.units()
        if not units:                                # 空的机器上 systemd/ 还没有装进来: 没有东西可核对, 不能当成"没问题"
            return [Item(MISSING, '安装目录的 systemd/ 下还没有单元文件(第 5 步装进来的)')]
        gone = [n for n, _ in units if not os.path.lexists(os.path.join(self.i.etc, n))]
        for name, _ in units:
            if name not in gone and not self.linked(name):
                it.append(Item(WRONG, '%s 在, 但不是指向 %s/systemd/ 里同名文件的链接(是 %s)' % (
                    os.path.join(self.i.etc, name), self.R, os.path.realpath(os.path.join(self.i.etc, name)))))
        if gone:
            it.insert(0, Item(MISSING, '还没有链接的单元 %d 个:\n%s' % (len(gone), listing(gone, 3))))
        enable = [n for n, w in units if w]
        off = [n for n in enable if self.state(n) != 'enabled']
        if off:
            it.append(Item(MISSING, '还没有设为开机启动的单元: %s' % '、'.join(off)))
        if not it:
            return [Item(READY, '%d 个单元文件都从 %s 链接到 %s/systemd/, 其中 %d 个设为了开机启动' % (len(units), self.i.etc, self.R, len(enable)))]
        return it

    def act(self):
        units = self.units()
        for name, _ in units:
            p = os.path.join(self.i.etc, name)
            if os.path.lexists(p) and not self.linked(name):
                raise Stop('%s 在, 但不是指向 %s/systemd/%s 的链接。有人在这个目录里放了自己的单元文件? 安装脚本不覆盖' % (p, self.R, name))
        todo = [name for name, _ in units if not self.linked(name)]
        if todo:
            self.i.must('systemctl', 'link', *[self.i.path('systemd/' + n) for n in todo], what='链接单元文件')
            self.i.record(9, '把 %d 个单元文件链接到了 %s' % (len(todo), self.i.etc))
            self.i.must('systemctl', 'daemon-reload', what='systemctl daemon-reload')
        enable = [n for n, w in units if w and self.state(n) != 'enabled']
        if enable:
            self.i.must('systemctl', 'enable', *enable, what='把单元设为开机启动')
            self.i.record(9, '把 %d 个单元设为了开机启动' % len(enable))


class Step10(Step):
    n, title = 10, '证书'

    def nss_db(self):
        """wxuser 的 NSS 证书库(sql: 开头的路径); 用户还没有时 None"""
        w = self.sh.user(WXUSER)
        return 'sql:' + os.path.join(w[2], '.pki', 'nssdb') if w else None

    def certutil(self, *args):
        """以 wxuser 的身份运行 certutil, 返回 (退出码, 输出)"""
        return self.sh.run('runuser', '-u', WXUSER, '--', 'certutil', *args)

    def check(self, wait=False):
        it = []
        ca = self.i.path('conf/' + CA_NAME)
        have_ca = os.path.isfile(ca)
        it.append(Item(READY if have_ca else MISSING, '代理的证书%s' % ('已经生成(conf/%s)' % CA_NAME if have_ca else '还没有生成(conf/%s); --run 时启动一次代理来生成' % CA_NAME)))
        sysfile = os.path.join(self.i.ca_dir, CA_NICK + '.crt')
        if not os.path.lexists(sysfile):
            it.append(Item(MISSING, '系统证书库里还没有 %s' % sysfile))
        elif not have_ca or not same_file(sysfile, ca):
            it.append(Item(WRONG, '系统证书库里的 %s 和代理现在的证书不是同一张(代理重新生成过证书?)' % sysfile))
        else:
            it.append(Item(READY, '代理的证书已经装进系统证书库(%s)' % sysfile))
        db = self.nss_db()
        if db is None:
            it.append(Item(WRONG, '用户 %s 还没有, 没法看它的证书库' % WXUSER))
        else:
            # -a 不能少: 这个版本的 certutil 不带 -a 时只打印文字说明, 不输出 PEM(2026-12-14 在线上核对时发现)
            rc, out = self.certutil('-L', '-a', '-d', db, '-n', CA_NICK)
            if rc != 0:
                it.append(Item(MISSING, '%s 的证书库(%s)里还没有"%s"这张证书' % (WXUSER, db[4:], CA_NICK)))
            elif not have_ca or pem_body(out) != pem_body_of(ca):
                it.append(Item(WRONG, '%s 的证书库里"%s"这张证书和代理现在的不是同一张' % (WXUSER, CA_NICK)))
            else:
                it.append(Item(READY, '代理的证书已经在 %s 的证书库里(微信认的是这个库)' % WXUSER))
        return [Item(READY, '代理的证书已经装进系统证书库和 %s 的证书库' % WXUSER)] if all(x.tag == READY for x in it) else it

    def act(self):
        ca = self.i.path('conf/' + CA_NAME)
        if not (os.path.isfile(ca) and os.path.isfile(self.i.path('conf/' + CA_KEY))):
            self.i.must('systemctl', 'start', 'evcharge-mitm.service', what='启动代理服务(让它生成证书)')
            end = time.time() + CA_WAIT_SEC
            while time.time() < end and not (os.path.isfile(ca) and os.path.isfile(self.i.path('conf/' + CA_KEY))):
                time.sleep(1)
            if not (os.path.isfile(ca) and os.path.isfile(self.i.path('conf/' + CA_KEY))):
                rc, out = self.sh.run('journalctl', '-u', 'evcharge-mitm', '-n', '20', '--no-pager', '-o', 'cat')
                raise Stop('代理服务启动后 %d 秒内没有生成证书(%s/conf/)。代理的日志:\n%s' % (CA_WAIT_SEC, self.R, tail(out)))
            self.i.record(10, '启动了一次代理服务, 生成了 mitmproxy 的证书(conf/)')
        sysfile = os.path.join(self.i.ca_dir, CA_NICK + '.crt')
        if not os.path.isfile(sysfile) or not same_file(sysfile, ca):
            with open(ca, 'rb') as f:
                self.i.write(sysfile, f.read(), 0o644)
            self.i.must('update-ca-certificates', what='update-ca-certificates')
            self.i.record(10, '把代理的证书装进了系统证书库(%s)' % sysfile)
        db = self.nss_db()
        if db is None:
            raise Stop('用户 %s 还没有, 没法往它的证书库里装证书' % WXUSER)
        dbdir = db[4:]
        if not os.path.isfile(os.path.join(dbdir, 'cert9.db')):
            rc, out = self.certutil('-N', '-d', db, '--empty-password')
            if rc != 0:
                raise Stop('建 %s 的证书库失败(退出码 %d)\n%s' % (WXUSER, rc, tail(out)))
            os.chmod(os.path.dirname(dbdir), 0o700)
            os.chmod(dbdir, 0o700)
            self.i.record(10, '建了 %s 的 NSS 证书库(%s)' % (WXUSER, dbdir))
        rc, out = self.certutil('-L', '-a', '-d', db, '-n', CA_NICK)
        if rc == 0 and pem_body(out) != pem_body_of(ca):     # 库里有同名的一张, 但不是代理现在这张: 先删掉
            rc, out = self.certutil('-D', '-d', db, '-n', CA_NICK)
            if rc != 0:
                raise Stop('删掉 %s 证书库里旧的"%s"失败(退出码 %d)\n%s' % (WXUSER, CA_NICK, rc, tail(out)))
            self.i.record(10, '删掉了 %s 证书库里旧的"%s"证书(和代理现在的不是同一张)' % (WXUSER, CA_NICK))
            rc = 1
        if rc != 0:
            rc, out = self.certutil('-A', '-d', db, '-n', CA_NICK, '-t', 'C,,', '-i', sysfile)
            if rc != 0:
                raise Stop('把证书加进 %s 的证书库失败(退出码 %d)\n%s' % (WXUSER, rc, tail(out)))
            self.i.record(10, '把代理的证书加进了 %s 的证书库(昵称 %s)' % (WXUSER, CA_NICK))
        if self.i.active('evcharge-wechat.service'):
            self.i.must('systemctl', 'restart', 'evcharge-wechat.service', what='重启微信服务(让它重新读证书库)')
            self.i.record(10, '重启了微信服务(让它重新读证书库)')


class Step11(Step):
    n, title = 11, '启动'

    def check(self, wait=False):
        off = [u for u in SERVICES + TIMERS if not self.i.active(u)]
        if off:
            return [Item(MISSING, '还没有运行: %s' % '、'.join(off))]
        return [Item(READY, '5 个服务和 3 个定时器都在运行')]

    def act(self):
        for u in SERVICES + TIMERS:
            if not self.i.active(u):
                self.i.must('systemctl', 'start', u, what='启动 %s' % u)
                self.i.record(11, '启动了 %s' % u)
        time.sleep(1)


class Step12(Step):
    n, title = 12, '检查'

    def check(self, wait=False):
        it = []
        end = time.time() + (PING_WAIT_SEC if wait else 0)
        while True:
            rc, out = self.sh.run('curl', '-sf', '--max-time', '3', 'http://127.0.0.1:8734/ping')
            if rc == 0:
                it.append(Item(READY, '令牌服务能应答 ping'))
                break
            if time.time() >= end:
                it.append(Item(WRONG, '令牌服务没有应答 ping(curl 的退出码 %d; 看 journalctl -u token_store -n 30)' % rc))
                break
            time.sleep(0.5)
        if self.i.active('evcharge-mitm.service'):
            rc, out = self.sh.run('ss', '-ltn')
            lines = [l.split()[3] for l in out.splitlines() if ':8080' in l]
            if lines == ['127.0.0.1:8080']:
                it.append(Item(READY, '代理服务在运行, 8080 只监听在 127.0.0.1'))
            else:
                it.append(Item(WRONG, '8080 的监听不对(应当只有 127.0.0.1:8080): %s' % (' '.join(lines) or '没有在监听')))
        else:
            it.append(Item(WRONG, '代理服务没有在运行(看 journalctl -u evcharge-mitm -n 30)'))
        if self.i.active('evcharge-redirect.service'):
            rules = []
            for args in (('-S', 'OUTPUT'), ('-t', 'nat', '-S', 'OUTPUT')):
                rc, out = self.sh.run('iptables', *args)
                rules += [l for l in out.splitlines() if l.startswith('-A OUTPUT') and '--comment evcharge-mitm' in l]
            reject = any('--dport 8080' in l and '-j REJECT' in l for l in rules)
            redirect = any('-j REDIRECT' in l for l in rules)
            it.append(Item(READY if reject and redirect else WRONG, '重定向服务在运行, %s' % (
                '禁止 mitm 用户连 8080 的规则和重定向规则都在' if reject and redirect
                else '规则不全(禁止 8080 的: %s; 重定向: %s)。看 iptables -S OUTPUT、iptables -t nat -S OUTPUT' % (reject, redirect))))
        else:
            it.append(Item(WRONG, '重定向服务没有在运行(看 journalctl -u evcharge-redirect -n 30)'))
        return [Item(READY, '%s; %s; %s' % (it[0].text, it[1].text, it[2].text))] if len(it) == 3 and all(x.tag == READY for x in it) else it


def main(argv=None, shell=None):
    """安装脚本的入口。返回退出码。shell: 执行命令的那一层(演练时换成假的)"""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, 'reconfigure'):                 # 经 SSH 运行、没有字符集设置时, 默认的输出编码不是 UTF-8
            s.reconfigure(encoding='utf-8', line_buffering=True)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--run', action='store_true', help='补上缺的(不带这个参数只核对)')
    ap.add_argument('--wechat-package', metavar='文件', help='微信的 .deb 文件(第 8 步用)')
    ap.add_argument('--dir', default=REMOTE, help='只给演练用: 换一个安装目录(默认 %s)' % REMOTE)
    ap.add_argument('--units-at', default=ETC_SYSTEMD, help='只给演练用: 换一个单元目录(默认 %s)' % ETC_SYSTEMD)
    ap.add_argument('--ca-at', default=CA_DIR, help='只给演练用: 换一个系统证书目录(默认 %s)' % CA_DIR)
    a = ap.parse_args(argv)
    sh = shell or Shell()
    if sh.euid() != 0:
        print('要以 root 运行(sudo python3 setup/install.py …): 要建用户、装系统包、改系统目录。什么都没有改动')
        return 2
    inst = Installer(sh, a.dir, a.units_at, a.ca_at, a.wechat_package)
    return inst.run() if a.run else inst.check_only()


if __name__ == '__main__':
    sys.exit(main())
