#!/usr/bin/env python3
"""自检: tools/vps.py 的输出约定, 和调用它的三个工具怎么读它的输出(2026-12-05)。不连服务器、不联网。

约定: vps.py 的标准输出里只有远程命令(脚本)的标准输出; 它自己的提示(第几次没连上、已上传、已下载)、它自己的出错信息、
远程命令的标准错误, 都在标准错误里。把输出当成数据的程序(发布名单的工具)只读标准输出。
起因: 2026-12-05 发布名单, 第一次连接正好超时, "第 1 次没有连上"的提示当时打在标准输出里、排在数据的最前面,
发布名单的工具把标准输出和标准错误合在一起当成 JSON 解析, 报了一个并不存在的"名单不合格"
(经过见 docs/事故经过摘录.md 里"发布名单的工具把连接重试的提示当成了名单内容"那部分)。

做法: 把 paramiko、本机配置(local_config)、time.sleep 换成假的, 直接运行 vps.py 里的 main();
三个工具都用一个假的 vps.py(子进程, 不连服务器): 它按被要求执行的内容给出那一步的输出, 提示可以写在标准错误里(现在的做法),
也可以写在标准输出里、排在数据的最前面(改之前的做法)。部署工具的 git 状态(现在的提交、文件清单)也换成固定的。
情境:
  vps.py
    1 第一次连接超时、第二次连上: 标准输出和远程的标准输出逐字相同; 重试的提示、远程的标准错误都在标准错误里
    2 密码被拒: 退出码 2, 标准输出是空的, 只连了一次, 没有等
    3 一直连不上: 退出码 3, 标准输出是空的, 一共试了 CONNECT_TRIES 次
    4 sh: 脚本上传到 /tmp/evcharge_<脚本名>, 参数原样传给它; 等待时输出的点写到远程的标准错误; 脚本的标准输出原样回到本地标准输出
  publish_piles.py(把输出当成数据, 只读标准输出)
    5 假的 vps.py 在标准错误里写提示、在标准输出里给服务器上的旧名单: 只核对时列出新增的那一台, 不报不合格
    6 同上, 加上 --run: 读名单、建目录、上传、服务器上核对、替换, 顺序对, 打印了回滚命令, 退出码 0
    7 服务器上核对不通过(STOP): 没有发布, 上传的文件被删掉(最后一步是 rm), 退出码 1
    8 假的 vps.py 把提示写进了标准输出(改之前的做法): 如实报"名单不合格"——调用的一方只能靠标准输出干净,
      所以情境 1 必须成立
  sync_server.py(两个流合在一起读, 只认两种固定样子的行: 制表符分成三段的报告行、RESULT=…)
    9  只核对: 内容不同 1 个、属主不对 1 个、各个服务的状态, 都照着报告读出来
    10 同上, 提示排在数据的最前面(改之前的做法): 读出来的结果相同
    11 --run: 核对、建目录、上传、换入四步都走到, 以 RESULT=OK 判定完成, 打印了回滚命令, 退出码 0
    12 --run, 换入没有成(RESULT=FAILED, 退出码 1): 如实报"同步没有完成", 打印了回滚命令, 退出码 1
  publish_apk.py(两个流合在一起读, 只认"当前: …(版本号 N)"和"   签名证书 …"两行)
    13 问服务器上现在的发布, 提示在标准错误里: 读出版本号和签名证书的指纹
    14 同上, 提示排在数据的最前面(改之前的做法): 读出的和第 13 项相同(没有当成"还没有发布过")
    15 服务器上还没有发布过: (0, '')
    16 问的时候出错(退出码不是 0): 报"问不到服务器上现在的发布"
用法(在项目根目录, Windows 和 Linux 都能跑): python -I tests/tools/selftest_vps_streams.py
退出码: 0 全部通过; 1 有没通过的
"""
import atexit
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types

sys.stdout.reconfigure(encoding='utf-8')
sys.dont_write_bytecode = True               # 不在仓库里留下 __pycache__
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'tools')
sys.path.insert(0, TOOLS)
sys.path.insert(0, os.path.join(ROOT, 'server'))
import piles_rules  # noqa: E402
import publish_apk as pa  # noqa: E402    (有 main 保护: 只定义函数)
import publish_piles as pp  # noqa: E402   (同上)
import sync_server as ss  # noqa: E402    (同上)

n = bad = 0


def ok(cond, name, detail=''):
    global n, bad
    n += 1
    bad += not cond
    print(('ok %d %s' if cond else 'FAIL %d %s') % (n, name))
    if not cond and detail:
        print(detail.rstrip()[-1500:])
    return bool(cond)


# ---------------------------------------------------------------- 假的连接
class FakeSftp:
    def put(self, a, b):
        FakeSSHClient.puts.append((a, b))

    def get(self, a, b):
        pass

    def mkdir(self, a):
        pass

    def close(self):
        pass


class FakeSSHClient:
    plan = []            # 每次 connect 的结果: 'ok', 或者一个要抛出的异常
    connects = 0
    commands = []        # exec_command 收到的命令
    puts = []            # sftp.put 收到的 (本地文件, 远程路径)
    remote_stdout = b''  # 远程命令的标准输出、标准错误、退出码
    remote_stderr = b''
    remote_code = 0

    def set_missing_host_key_policy(self, p):
        pass

    def connect(self, *a, **k):
        FakeSSHClient.connects += 1
        r = FakeSSHClient.plan.pop(0) if FakeSSHClient.plan else 'ok'
        if isinstance(r, BaseException):
            raise r

    def exec_command(self, command, timeout=None):
        FakeSSHClient.commands.append(command)
        code = FakeSSHClient.remote_code
        out = types.SimpleNamespace(read=lambda: FakeSSHClient.remote_stdout,
                                    channel=types.SimpleNamespace(recv_exit_status=lambda: code))
        err = types.SimpleNamespace(read=lambda: FakeSSHClient.remote_stderr)
        return None, out, err

    def open_sftp(self):
        return FakeSftp()

    def close(self):
        pass


class SSHException(Exception):
    pass


class AuthenticationException(SSHException):
    pass


class MissingHostKeyPolicy:
    def missing_host_key(self, *a):
        raise SSHException('不认识的主机密钥')


class ConfigError(Exception):
    pass


def fake_module(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


PARAMIKO = fake_module('paramiko', SSHException=SSHException, AuthenticationException=AuthenticationException,
                       MissingHostKeyPolicy=MissingHostKeyPolicy, SSHClient=FakeSSHClient, Transport=None)
LOCAL_CONFIG = fake_module('local_config', ConfigError=ConfigError, load=lambda path=None: {
    'ssh': {'host': 'fake', 'port': 22, 'user': 'u', 'password': 'p', 'host_key': 'k'}})
VPS_SRC = open(os.path.join(TOOLS, 'vps.py'), encoding='utf-8').read()
SLEEPS = []            # time.sleep 被调用时的参数
NS = {}                # vps.py 被加载后的名字空间


def capture(fn, argv):
    """运行 fn(), 把它写到标准输出、标准错误的内容收下来。返回 (退出码, 标准输出, 标准错误)"""
    ob, eb = io.BytesIO(), io.BytesIO()
    so, se = (io.TextIOWrapper(b, encoding='utf-8', newline='') for b in (ob, eb))     # newline='': 不把换行换成 Windows 的写法
    old = sys.stdout, sys.stderr, sys.argv
    sys.stdout, sys.stderr, sys.argv = so, se, list(argv)
    rc = 0
    try:
        res = fn()
        if isinstance(res, int):              # 用 return 返回退出码的函数(比如 publish_piles.main)
            rc = res
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 1
    finally:
        sys.stdout, sys.stderr, sys.argv = old
        so.flush()
        se.flush()
    return rc, ob.getvalue().decode('utf-8'), eb.getvalue().decode('utf-8')


def show(r):
    return '退出码=%r\n标准输出=%r\n标准错误=%r' % r


def load_vps(plan, out=b'', err=b'', code=0):
    """把 paramiko、local_config 换成假的, 把 vps.py 当模块加载(只定义函数、读假的配置)。返回调用前 sys.modules 里原来的模块"""
    saved = {k: sys.modules.get(k) for k in ('paramiko', 'local_config')}
    sys.modules['paramiko'], sys.modules['local_config'] = PARAMIKO, LOCAL_CONFIG
    FakeSSHClient.plan, FakeSSHClient.connects, FakeSSHClient.commands, FakeSSHClient.puts = list(plan), 0, [], []
    FakeSSHClient.remote_stdout, FakeSSHClient.remote_stderr, FakeSSHClient.remote_code = out, err, code
    NS.clear()
    NS.update({'__name__': 'vps_under_test', '__file__': os.path.join(TOOLS, 'vps.py')})
    exec(compile(VPS_SRC, NS['__file__'], 'exec'), NS)      # vps.py 有 main 保护: 这里不运行 main
    return saved


def unload_vps(saved):
    for k, v in saved.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v


def run_vps(argv, plan, out=b'', err=b'', code=0):
    """在假的连接上运行 vps.py 的 main()。返回 (退出码, 标准输出, 标准错误)"""
    saved = load_vps(plan, out, err, code)
    real_sleep, SLEEPS[:] = time.sleep, []
    time.sleep = lambda s: SLEEPS.append(s)
    try:
        return capture(NS['main'], argv)
    finally:
        time.sleep = real_sleep
        unload_vps(saved)


REMOTE_OUT, REMOTE_ERR = b'{"a": 1}\n[2, 3]\n', b'SomethingIsWrong: from the remote command\n'
NOTICE = '[第 1 次没有连上(还没有发出密码), 4 秒后再试]'

# 1 第一次连接超时、第二次连上
r = run_vps(['vps.py', 'run', 'cat x'], [OSError('timed out'), 'ok'], REMOTE_OUT, REMOTE_ERR)
ok(callable(NS.get('main')), 'vps.py 能当模块加载(有 main 保护), main 要自己调用')
ok(r[0] == 0 and r[1].encode('utf-8') == REMOTE_OUT, '1 标准输出和远程命令的标准输出逐字相同(第一次连接超时)', show(r))
ok(NOTICE in r[2] and REMOTE_ERR.decode().strip() in r[2], '1 重试的提示和远程命令的标准错误都在标准错误里', show(r))
ok(FakeSSHClient.connects == 2 and SLEEPS == [4], '1 一共连了 2 次, 等了一次', 'connects=%d sleeps=%r' % (FakeSSHClient.connects, SLEEPS))
tries = NS.get('CONNECT_TRIES')
ok(tries == 5, '1 CONNECT_TRIES 是 5(第 3 项按它数次数)', repr(tries))

# 2 密码被拒
r = run_vps(['vps.py', 'run', 'cat x'], [AuthenticationException('bad password')])
ok(r[0] == 2 and r[1] == '' and '密码被拒绝' in r[2], '2 密码被拒: 退出码 2, 标准输出是空的, 提示在标准错误里', show(r))
ok(FakeSSHClient.connects == 1 and SLEEPS == [], '2 只连了一次, 没有重试', 'connects=%d sleeps=%r' % (FakeSSHClient.connects, SLEEPS))

# 3 一直连不上
r = run_vps(['vps.py', 'run', 'cat x'], [OSError('timed out')] * tries)
ok(r[0] == 3 and r[1] == '' and '连接失败' in r[2], '3 一直连不上: 退出码 3, 标准输出是空的', show(r))
ok(FakeSSHClient.connects == tries and len(SLEEPS) == tries - 1, '3 一共试了 %d 次' % tries, 'connects=%d sleeps=%r' % (FakeSSHClient.connects, SLEEPS))

# 4 sh
tmp = tempfile.mkdtemp(prefix='evcharge_selftest_vps_')
atexit.register(shutil.rmtree, tmp, True)      # 中途抛异常而退出时也删掉临时目录(做法同契约文档第九章"CI"里的演练脚本)
script = os.path.join(tmp, 'some_script.sh')
open(script, 'w', encoding='utf-8', newline='\n').write('echo hi\n')
r = run_vps(['vps.py', 'sh', script, 'ARG 1'], ['ok'], REMOTE_OUT, REMOTE_ERR)
cmd = ' '.join(FakeSSHClient.commands)
ok(FakeSSHClient.puts == [(script, '/tmp/evcharge_some_script.sh')], '4 脚本上传到 /tmp/evcharge_<脚本名>', repr(FakeSSHClient.puts))
ok("bash /tmp/evcharge_some_script.sh 'ARG 1' >" in cmd, '4 参数原样传给远程脚本', cmd)
ok('echo -n . >&2' in cmd and 'echo -n .; done' not in cmd, '4 等待时输出的点写到远程的标准错误', cmd)
ok(r[0] == 0 and r[1].encode('utf-8') == REMOTE_OUT and r[2].encode('utf-8') == REMOTE_ERR, '4 远程脚本的标准输出、标准错误各回到本地的标准输出、标准错误', show(r))

# ---------------------------------------------------------------- 假的 vps.py(子进程), 给发布名单的工具用
FAKE_VPS = r'''# -*- coding: utf-8 -*-
# 假的 vps.py: 不连服务器。按被要求执行的脚本内容判断是哪一步, 给出那一步的输出; 每一步的名字记进 EV_FAKE_VPS_LOG
import os, sys
cmd, log = sys.argv[1], os.environ['EV_FAKE_VPS_LOG']
mode = os.environ.get('EV_FAKE_VPS_MODE', 'stderr')          # stderr: 提示写到标准错误; stdout: 写到标准输出(改之前的做法)
NOTICE = '[第 1 次没有连上(还没有发出密码), 4 秒后再试]\n'
if cmd == 'sh':
    body = open(sys.argv[2], encoding='utf-8').read()
    base = os.path.basename(sys.argv[2])      # 部署工具上传的脚本叫 sync_report_<随机>.sh、sync_run_<随机>.sh
    step = ('sync_report' if base.startswith('sync_report_') else 'sync_run' if base.startswith('sync_run_') else
            'show' if 'cat "$1"' in body else 'check' if 'sha256sum' in body else 'publish' if 'mv -f' in body else 'unknown')
elif cmd == 'run':
    step = 'run ' + ' '.join(sys.argv[2:]).split()[0]
else:
    step = cmd
open(log, 'a', encoding='utf-8').write(step + '\n')
out, err, code = b'', b'', 0
if step == 'show':
    out = open(os.environ['EV_FAKE_VPS_LIVE'], 'rb').read()
elif step == 'check':
    if os.environ.get('EV_FAKE_VPS_FAIL_CHECK'):
        sys.stdout.buffer.write(b'STOP: server-side check failed\n')
        sys.exit(1)
    out = '名单接口在(GET /piles 回 200)\n服务器上核对通过: 2 台, 版本 0123456789abcdef\n'.encode('utf-8')
elif step == 'publish':
    out = ('GET /piles: 2 台, 版本 0123456789abcdef, 和新名单一致\n旧的名单备份在 /opt/evcharge/school_piles.json.bak-X\n'
           '回滚: cp -p /opt/evcharge/school_piles.json.bak-X /opt/evcharge/school_piles.json\n').encode('utf-8')
elif step == 'sync_report':
    # 样子和 report_script 打印的相同: 状态<TAB>相对路径<TAB>说明, 最后是各个服务的状态。远程命令在标准错误里说了一句话
    out = ('SAME\ttoken_store.py\t\nDIFF\tREADME.md\t\nSAME\tpush_token.py\t属主 mitm:mitm, 应当 root:root\n'
           'UNITLINK\tsystemd/token_store.service\t已链接\nUNITLINK\tsystemd/evcharge-renew.timer\t已链接\n'
           '-- 服务(上次换令牌 383 秒前):\n   token_store                   active\n   evcharge-renew.timer          active\n').encode('utf-8')
    err = b'SomethingIsWrong: from the remote command\n'
elif step == 'sync_run':
    if os.environ.get('EV_FAKE_VPS_FAIL_RUN'):
        out, code = 'RESULT=FAILED 校验值不对\n'.encode('utf-8'), 1
    else:
        out = ('换入 1 个, 只改属主或权限 1 个\n这一次换入的文件不涉及正在运行的服务, 不用重启\nRESULT=OK\n').encode('utf-8')
elif step == 'run python3':      # 发布 App 的工具问服务器上现在的发布, 样子和 app_release.py 的 show 相同
    if os.environ.get('EV_FAKE_VPS_FAIL_SHOW'):
        err, code = b'Traceback (most recent call last): app_release.py crashed\n', 1
    elif os.environ.get('EV_FAKE_VPS_NO_RELEASE'):
        out = '当前发布: 还没有发布过\n目录里的安装包: 无\n'.encode('utf-8')
    else:
        out = ('当前: 1.3.4 (版本号 10), 18234567 字节, 发布于 2026-12-04T20:00:00+08:00\n   文件 evcharge-10.apk\n   SHA-256 %s\n'
               '   签名证书 %s\n   更新内容: 测试用的假发布\n目录里的安装包: evcharge-10.apk\n' % ('c' * 64, 'd' * 64)).encode('utf-8')
if mode == 'stdout':
    sys.stdout.buffer.write(NOTICE.encode('utf-8'))     # 改之前: 连接重试的提示排在数据的最前面
if cmd == 'sh':
    sys.stdout.buffer.write(b'\n')            # 真的 vps.py 在脚本输出之前先换一行
sys.stdout.buffer.write(out)
sys.stderr.buffer.write((NOTICE.encode('utf-8') if mode == 'stderr' else b'') + err)
sys.stdout.buffer.flush()
sys.stderr.buffer.flush()
sys.exit(code)
'''
fake_vps = os.path.join(tmp, 'fake_vps.py')
open(fake_vps, 'w', encoding='utf-8', newline='\n').write(FAKE_VPS)
OLD = [{'gid': 'FFFF000102000001', 'name': '理工大学A', 'lat': 39.96, 'lng': 116.316, 'address': ''}]
NEW = OLD + [{'gid': 'FFFF000102000002', 'name': '理工大学B', 'lat': 39.96, 'lng': 116.316, 'address': ''}]
piles_rules.check(json.dumps(NEW, ensure_ascii=False).encode('utf-8'))      # 测试用的名单本身是合格的
live, new = os.path.join(tmp, 'live.json'), os.path.join(tmp, 'new.json')
log = os.path.join(tmp, 'calls.log')
for path, data in ((live, OLD), (new, NEW)):
    open(path, 'w', encoding='utf-8').write(json.dumps(data, ensure_ascii=False))
saved_vps = pp.VPS
FAKE_ENV_KEYS = ('EV_FAKE_VPS_LOG', 'EV_FAKE_VPS_LIVE', 'EV_FAKE_VPS_MODE', 'EV_FAKE_VPS_FAIL_CHECK', 'EV_FAKE_VPS_FAIL_RUN',
                 'EV_FAKE_VPS_FAIL_SHOW', 'EV_FAKE_VPS_NO_RELEASE')


def set_env(**env):
    """给假的 vps.py 的设置: 每次先清掉上一次留下的, 调用记录也从头记"""
    for k in FAKE_ENV_KEYS:
        os.environ.pop(k, None)
    os.environ.update(env)
    open(log, 'w').close()


def fake_calls():
    return [l for l in open(log, encoding='utf-8').read().split('\n') if l]


def run_publish(argv, **env):
    """用假的 vps.py 运行发布名单的工具。返回 ((退出码, 标准输出, 标准错误), 假的 vps.py 被调用的各步)"""
    pp.VPS = fake_vps
    set_env(EV_FAKE_VPS_LOG=log, EV_FAKE_VPS_LIVE=live, **env)
    try:
        return capture(pp.main, argv), fake_calls()
    finally:
        pp.VPS = saved_vps


# 5 只核对, 提示在标准错误里
r, calls = run_publish(['publish_piles.py', new])
ok(r[0] == 0 and '新增  FFFF000102000002  理工大学B' in r[1] and '只做了核对, 没有发布' in r[1] and '不合格' not in r[1],
   '5 提示在标准错误里: 只核对时列出新增的那一台, 不报不合格', show(r))
ok(calls == ['show'], '5 只核对时只读了服务器上的名单', repr(calls))

# 6 --run
r, calls = run_publish(['publish_piles.py', new, '--run'])
ok(r[0] == 0 and '已发布: 2 台' in r[1] and '回滚: cp -p' in r[1] and '不合格' not in r[1], '6 发布的每一步都走完, 打印了回滚命令', show(r))
ok(calls == ['show', 'run mkdir', 'put', 'check', 'publish'], '6 顺序: 读名单、建目录、上传、服务器上核对、替换', repr(calls))

# 7 服务器上核对不通过
r, calls = run_publish(['publish_piles.py', new, '--run'], EV_FAKE_VPS_FAIL_CHECK='1')
ok(r[0] == 1 and '服务器上的核对没有通过' in r[1] and 'STOP: server-side check failed' in r[1], '7 核对不通过: 没有发布, 原因打印了出来', show(r))
ok(calls == ['show', 'run mkdir', 'put', 'check', 'run rm'], '7 上传的文件被删掉(最后一步是 rm), 没有"替换"这一步', repr(calls))

# 8 提示写进了标准输出(改之前的做法)
r, calls = run_publish(['publish_piles.py', new], EV_FAKE_VPS_MODE='stdout')
ok(r[0] == 1 and '服务器上现在的名单读不出来或不合格' in r[1], '8 提示混进标准输出时如实报不合格(所以情境 1 必须成立)', show(r))

# ---------------------------------------------------------------- 另外两个调用 vps.py 的工具(两个流合在一起读)
# sync_server.py 和 publish_apk.py 没有改: 它们把两个流合在一起, 但不把整段文字当成数据, 只找固定样子的行。
# 下面核对: 提示、远程命令的标准错误混在里面时(排在数据的前面或后面), 它们读出来的结果不变。
sync_tools = os.path.join(tmp, 'sync_tools')         # 里面只有一份假的 vps.py: 部署工具到自己所在的目录里找它
os.mkdir(sync_tools)
open(os.path.join(sync_tools, 'vps.py'), 'w', encoding='utf-8', newline='\n').write(FAKE_VPS)
SS_REAL = ss.HERE, ss.git_state, ss.manifest
ENTRIES = [('README.md', 'a' * 64, 0o644), ('push_token.py', 'b' * 64, 0o644)]      # 假的文件清单(不读真的 git)


def run_sync(argv, **env):
    """用假的 vps.py、假的 git 状态运行部署工具的 main()。返回 ((退出码, 标准输出, 标准错误), 假的 vps.py 被调用的各步)"""
    ss.HERE, ss.git_state, ss.manifest = sync_tools, (lambda: ('abc1234', False, '')), (lambda: list(ENTRIES))
    set_env(EV_FAKE_VPS_LOG=log, **env)
    try:
        return capture(ss.main, argv), fake_calls()
    finally:
        ss.HERE, ss.git_state, ss.manifest = SS_REAL


def report_read_right(out):
    """部署工具的输出里, 假的报告的各项是不是都读对了"""
    return all(s in out for s in (
        '一致 1 个; 内容不同 1 个', '内容不同: README.md', '属主或权限不对: push_token.py(属主 mitm:mitm, 应当 root:root)',
        '单元文件: 共 2 个, 从 /etc/systemd/system 链接到 /opt/evcharge/systemd/ 的 2 个',
        '-- 服务(上次换令牌 383 秒前):', 'evcharge-renew.timer          active'))


# 9 部署工具只核对
r, c = run_sync(['sync_server.py'])
ok(r[0] == 1 and report_read_right(r[1]) and NOTICE in r[1] and 'SomethingIsWrong' in r[1]
   and '结论: 不一致。只核对了, 没有改动' in r[1], '9 部署工具只核对(提示和远程的标准错误排在数据后面): 报告的各项都读对了', show(r))
ok(c == ['sync_report'], '9 只核对时只在服务器上运行了核对脚本', repr(c))

# 10 同上, 提示排在数据的最前面
r, c = run_sync(['sync_server.py'], EV_FAKE_VPS_MODE='stdout')
ok(r[0] == 1 and report_read_right(r[1]) and '结论: 不一致。只核对了, 没有改动' in r[1],
   '10 同上, 提示排在数据的最前面(改之前的做法): 读出来的结果相同', show(r))

# 11 --run
r, c = run_sync(['sync_server.py', '--run'], EV_FAKE_VPS_MODE='stdout')
ok(r[0] == 0 and 'RESULT=OK' in r[1] and '同步完成: 备份在 /opt/evcharge/backup/sync-' in r[1]
   and 'python -I tools/vps.py run "bash /opt/evcharge/backup/sync-' in r[1] and '/rollback.sh"' in r[1],
   '11 部署工具 --run: 以 RESULT=OK 判定完成, 打印了回滚命令', show(r))
ok(c == ['sync_report', 'run mkdir', 'mput', 'sync_run'], '11 顺序: 核对、建目录、上传、换入', repr(c))

# 12 换入没有成
r, c = run_sync(['sync_server.py', '--run'], EV_FAKE_VPS_MODE='stdout', EV_FAKE_VPS_FAIL_RUN='1')
ok(r[0] == 1 and 'RESULT=FAILED' in r[1] and '同步没有完成(退出码 1)' in r[1] and '同步完成' not in r[1]
   and '/rollback.sh"' in r[1], '12 换入没有成(RESULT=FAILED): 如实报"同步没有完成", 打印了回滚命令', show(r))

# 13 - 16 发布 App 的工具问服务器上现在的发布
saved_pa_vps = pa.VPS
SIGNER = 'd' * 64


def current_release(**env):
    """用假的 vps.py 运行 publish_apk.py 的 current_release()。
    返回 (它的结果; 它报错时是那个 PublishError, 假的 vps.py 被调用的各步)"""
    pa.VPS = fake_vps
    set_env(EV_FAKE_VPS_LOG=log, **env)
    try:
        res = pa.current_release()
    except pa.PublishError as e:
        res = e
    finally:
        pa.VPS = saved_pa_vps
    return res, fake_calls()


r, c = current_release()
ok(r == (10, SIGNER), '13 提示和远程的标准错误排在数据后面: 读出版本号 10 和签名证书的指纹', repr(r))
r, c = current_release(EV_FAKE_VPS_MODE='stdout')
ok(r == (10, SIGNER) and c == ['run python3'], '14 提示排在数据的最前面(改之前的做法): 读出的相同, 没有当成"还没有发布过"', repr((r, c)))
r, c = current_release(EV_FAKE_VPS_NO_RELEASE='1')
ok(r == (0, ''), "15 服务器上还没有发布过: (0, '')", repr((r, c)))
r, c = current_release(EV_FAKE_VPS_FAIL_SHOW='1')
ok(isinstance(r, pa.PublishError) and '问不到服务器上现在的发布(vps.py 退出码 1)' in str(r),
   '16 问的时候出错(退出码不是 0): 报"问不到服务器上现在的发布"', repr((r, c)))

print('自检: %d 项, 没通过 %d 项' % (n, bad))
sys.exit(1 if bad else 0)
