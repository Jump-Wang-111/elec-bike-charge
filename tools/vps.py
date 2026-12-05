#!/usr/bin/env python3
"""连接服务器执行操作。凭据从 config/secrets.json 读(不入库; 字段说明见 config/secrets.example.json), 这里不保存。

用法(在项目根目录执行; 带远程路径参数时前面要加 MSYS_NO_PATHCONV=1, 见 main 里的说明):
  python -I tools/vps.py hostkey                        只做 SSH 握手、不登录, 打印服务器的主机密钥指纹
  MSYS_NO_PATHCONV=1 python -I tools/vps.py mput /opt/evcharge/_staging server/a.py server/b.py
  python -I tools/vps.py run "<命令>"           执行一条命令
  python -I tools/vps.py sh  <本地脚本> [参数...]    上传到 /tmp 后用 bash 执行(自动去掉 Windows 换行符); 参数原样传给脚本
  python -I tools/vps.py put <本地文件> <服务器路径>
  python -I tools/vps.py mput <服务器目录> <本地文件>...     一次上传多个文件到同一目录
  python -I tools/vps.py get <服务器路径> <本地文件>

主机密钥: 每次连接都和配置里 ssh.host_key 记的指纹核对, 不一致就在发送密码之前断开。
配置里还没有指纹时: 先用 hostkey 取到指纹, 通过别的途径核对无误, 再填进 config/secrets.json。这里不自动记下第一次看到的指纹。
密码错误时直接退出, 不重试; 主机密钥与记录不一致也在发送密码之前断开。
还没有连上就超时(网络层的问题, 密码没有发出去, 服务器上不会有认证失败的记录)时最多再试几次, 最多共 CONNECT_TRIES 次;
一旦连上并开始登录, 任何失败都不重试 —— 服务器上有 fail2ban, 连续认证失败会被封禁。
(2026-11-25 实测: 这条线路到服务器的 SSH 端口大约每 6 次连接有 1 次超时, 其余的 0.1 秒内就连上)

退出码: 0 成功; 1 远程命令失败; 2 密码被拒; 3 连不上, 或者读不到配置; 4 主机密钥与记录不一致

输出的约定(2026-12-05 起): 标准输出里只有远程命令(脚本)的标准输出; 这个工具自己的提示(第几次没连上、已上传、已下载)、
它自己的出错信息、远程命令的标准错误, 都写到标准错误。所以调用它的程序可以放心把标准输出当成数据来解析
(tools/publish_piles.py 读服务器上的名单文件就是这样做的)。在这之前, "第 N 次没有连上"的提示打在标准输出里:
第一次连接正好超时的时候, 它排在数据的最前面, 发布名单的工具把整段当成 JSON 解析, 报了一个并不存在的"名单不合格"。
自检: tests/tools/selftest_vps_streams.py。
"""
import base64
import hashlib
import os
import re
import shlex
import sys
import time
import paramiko

CONNECT_TRIES = 5          # 连不上时最多共试几次(只对"还没有发出密码"的失败)
CONNECT_WAIT_SEC = 4

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                     # -I 模式下脚本所在的目录不在 sys.path 里, 导入同目录的模块要自己加
sys.stdout.reconfigure(encoding='utf-8')      # 输出里有中文, 统一按 UTF-8 输出
sys.stderr.reconfigure(encoding='utf-8')
import local_config                          # noqa: E402


def note(*parts):
    """这个工具自己的提示和出错信息: 一律写到标准错误。标准输出只放远程命令的标准输出"""
    print(*parts, file=sys.stderr, flush=True)


try:
    _SSH = local_config.load()['ssh']
except local_config.ConfigError as e:
    note('读不到连接信息:', e)
    sys.exit(3)
HOST, PORT, USER, PWD = _SSH['host'], int(_SSH['port']), _SSH['user'], _SSH['password']
PIN = _SSH['host_key'].strip()               # 记下的主机密钥指纹


def fingerprint(key):
    return key.get_name() + ' ' + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')


class Pinned(paramiko.MissingHostKeyPolicy):
    """只接受配置里记下的主机密钥"""

    def missing_host_key(self, client, hostname, key):
        fp = fingerprint(key)
        if PIN != fp:
            raise paramiko.SSHException('主机密钥与记录的不一致: ' + fp)
        client.get_host_keys().add(hostname, key.get_name(), key)


def print_hostkey():
    """只做 SSH 握手(不发送密码, 不登录), 打印服务器的主机密钥指纹"""
    t = paramiko.Transport((HOST, PORT))
    try:
        t.start_client(timeout=25)
        print(fingerprint(t.get_remote_server_key()))
    finally:
        t.close()


def main():
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == 'hostkey':
        print_hostkey()
        return
    # Git Bash 会把以 / 开头的参数改写成 Windows 路径(如 /opt/x -> C:/Program Files/Git/opt/x)。
    # 远程路径被改写后会在服务器上写到错误的位置, 所以这里直接拒绝, 并提示关闭路径改写
    remote_args = {'put': a[1:2], 'get': a[:1], 'mput': a[:1]}.get(cmd, [])
    if any(re.match(r'^[A-Za-z]:', p) for p in remote_args):
        note('远程路径被 Git Bash 改写成了 Windows 路径:', remote_args,
             '\n请在命令前面加 MSYS_NO_PATHCONV=1 再执行。')
        sys.exit(1)
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(Pinned())
    for attempt in range(1, CONNECT_TRIES + 1):
        last = attempt == CONNECT_TRIES
        try:
            c.connect(HOST, PORT, USER, PWD, timeout=25, banner_timeout=30, auth_timeout=30,
                      allow_agent=False, look_for_keys=False)
            break
        except paramiko.AuthenticationException:
            # 已经连上、密码被拒: 服务器上记下了一次认证失败。不再重试
            note('密码被拒绝。不再重试。')
            sys.exit(2)
        except paramiko.SSHException as e:
            if '主机密钥' in str(e):
                note(e)
                sys.exit(4)
            if last:
                note('连接失败:', e)
                sys.exit(3)
        except OSError as e:
            if last:
                note('连接失败:', e)
                sys.exit(3)
        note(f'[第 {attempt} 次没有连上(还没有发出密码), {CONNECT_WAIT_SEC} 秒后再试]')
        time.sleep(CONNECT_WAIT_SEC)
    try:
        if cmd == 'put':
            sftp = c.open_sftp()
            sftp.put(a[0], a[1])
            sftp.close()
            note('已上传', a[0], '->', a[1])
        elif cmd == 'mput':
            sftp = c.open_sftp()
            try:
                sftp.mkdir(a[0])                 # 目录不存在就建; 已存在时报错可忽略
            except OSError:
                pass
            for f in a[1:]:
                remote = a[0].rstrip('/') + '/' + os.path.basename(f)
                sftp.put(f, remote)
                note('已上传', f, '->', remote)
            sftp.close()
        elif cmd == 'get':
            sftp = c.open_sftp()
            sftp.get(a[0], a[1])
            sftp.close()
            note('已下载', a[0], '->', a[1], os.path.getsize(a[1]), '字节')
        elif cmd == 'run':
            code = exec_cmd(c, a[0])
            sys.exit(code)
        elif cmd == 'sh':
            # 脱离本连接运行(setsid): 连接中断也不会让脚本停在半路。输出写进日志, 退出码写进 .rc;
            # 连接还在时就等它结束并把日志读回来; 中断了可以重连后查看 /tmp/evcharge_<名字>.log 和 .rc
            remote = '/tmp/evcharge_' + os.path.basename(a[0])
            log, rc_file = remote + '.log', remote + '.rc'
            args = ' '.join(shlex.quote(x) for x in a[1:])      # 脚本名后面的参数原样传给远程脚本
            sftp = c.open_sftp()
            sftp.put(a[0], remote)
            sftp.close()
            code = exec_cmd(c, (
                "sed -i 's/\\r$//' {r} && rm -f {log} {rc} && "
                "(setsid bash -c 'bash {r} {args} > {log} 2>&1; echo $? > {rc}' < /dev/null &) && "
                # 等待期间每 20 秒输出一个点(写到标准错误, 不混进脚本的标准输出): 远程脚本的输出都写进日志,
                # 连接上长时间没有数据会被断开
                "n=0; while [ ! -f {rc} ]; do sleep 1; n=$((n+1)); [ $((n % 20)) -eq 0 ] && echo -n . >&2; done; "
                "echo; cat {log}; c=$(cat {rc}); "
                "rm -f {r} {log} {rc}; exit $c").format(r=remote, log=log, rc=rc_file, args=args))
            sys.exit(code)
        else:
            note(__doc__)
            sys.exit(1)
    finally:
        c.close()


def exec_cmd(c, command):
    _, out, err = c.exec_command(command, timeout=600)      # 远程命令连续 10 分钟没有输出才断开
    o = out.read().decode('utf-8', 'replace')
    e = err.read().decode('utf-8', 'replace')
    code = out.channel.recv_exit_status()
    sys.stdout.write(o)                # 远程命令的标准输出 -> 本地的标准输出(数据)
    sys.stderr.write(e)                # 远程命令的标准错误 -> 本地的标准错误
    sys.stderr.flush()
    return code


if __name__ == '__main__':
    main()
