"""演练用的假命令: systemctl、curl、ss、journalctl、iptables。rehearse_sync.py 把它们放在 PATH 的最前面,
它们只打印脚本想看到的回答, 并把被调用的命令记进 calls.log。行为由工作目录里的几个空文件控制(都没有时: 一切正常、健康):
  healthy        有它: 假的令牌服务健康(curl 的 ping、token 都成功); 没有它: 令牌服务不健康
  bad_listen     有它: 假的 ss 报 8080 监听在 0.0.0.0
  traceback      有它: 假的 journalctl 输出一行 Traceback
  renew_running  有它: systemctl is-active evcharge-renew 报 active
  renew_fail     有它: systemctl start evcharge-renew 失败, 续期的日志里是 RESULT=failed
  last_trigger   内容是续期定时器"上一次触发"的时间(Unix 秒); 没有这个文件就是还没有触发过
  fake_r         内容是"服务器目录"的路径(systemctl show -p ExecStart 的回答里要用)
  fake_etc       内容是单元文件目录的路径: 有它时 systemctl show -p ExecStart 照单元文件里那一行回答
"""
import os
import subprocess

STUBS = {
    'systemctl': r'''W=__W__
echo "systemctl $*" >> "$W/calls.log"
case "$1" in
  is-active)
    case "$2" in
      evcharge-renew) [ -f "$W/renew_running" ] && echo active || echo inactive ;;
      evcharge-devices) echo inactive ;;
      *) echo active ;;
    esac ;;
  is-enabled) shift; for u in "$@"; do echo enabled; done ;;
  show)
    if [ "$4" = LastTriggerUSec ]; then
      [ -f "$W/last_trigger" ] && date -u -d "@$(cat "$W/last_trigger")" || echo "[not set]"
    elif [ -f "$W/fake_etc" ]; then
      # 单元文件在的时候照单元文件里 ExecStart= 那一行回答(名字可以不带 .service/.timer 后缀; 是链接就跟着读过去); 不在就给一个带服务器目录的
      d="$(cat "$W/fake_etc")"; f=""
      for cand in "$2" "$2.service" "$2.timer"; do [ -e "$d/$cand" ] && { f="$d/$cand"; break; }; done
      if [ -n "$f" ]; then grep '^ExecStart=' "$f"; else echo "ExecStart={ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 $(cat "$W/fake_r")/$2 }"; fi
    else
      echo "ExecStart={ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 $(cat "$W/fake_r")/$2 ; ignore_errors=no }"
    fi ;;
  start)
    case "$2" in evcharge-renew*) [ -f "$W/renew_fail" ] && exit 1 ;; esac
    exit 0 ;;
  *) exit 0 ;;
esac''',
    'curl': r'''W=__W__
echo "curl $*" >> "$W/calls.log"
[ -f "$W/healthy" ] || exit 22
case "$*" in *"/token"*) echo '{"ok": true}' ;; *"/piles"*) echo '{"ok": true, "count": 56, "piles": []}' ;; esac''',
    'ss': r'''W=__W__
[ -f "$W/bad_listen" ] && echo "LISTEN 0 2048 0.0.0.0:8080 0.0.0.0:*" || echo "LISTEN 0 2048 127.0.0.1:8080 0.0.0.0:*"''',
    'journalctl': r'''W=__W__
[ -f "$W/traceback" ] && echo Traceback
case "$*" in
  *evcharge-renew*) [ -f "$W/renew_fail" ] && echo "RESULT=failed poke_no_window -- 演练" || echo "RESULT=renewed_ok" ;;
  *evcharge-wechat-keepalive*) echo "RESULT=main_window_present (1280x800)" ;;
  *evcharge-devices*) echo "wrote data/devices.json: 100 台有坐标 (接口共返回 100 条), 384742 bytes" ;;
esac
exit 0''',
    # iptables 的两条回答是线上 iptables -S OUTPUT 的原文(2026-12-14 核对过): xtables-nft-multi 1.8.7 把匹配模块的写法重排
    # (--dport 前面带 -m tcp、用户写成编号), 拒绝的规则结尾是 --reject-with …, 不是 REJECT。之前这里是照着脚本里的检查编的
    'iptables': r'''case "$*" in
  "-S OUTPUT") echo "-A OUTPUT -p tcp -m tcp --dport 8080 -m owner --uid-owner 997 -m comment --comment evcharge-mitm -j REJECT --reject-with icmp-port-unreachable" ;;
  "-t nat -S OUTPUT") echo "-A OUTPUT -d 203.0.113.7/32 -p tcp -m tcp --dport 443 -m owner ! --uid-owner 997 -m comment --comment evcharge-mitm -j REDIRECT --to-ports 8080" ;;
esac''',
}


def install(stub_dir, workdir, server_dir, etc_dir=None):
    """把假命令写进 stub_dir(要自己在 PATH 里放到最前面: 见 env())。server_dir 是假的服务器目录, 写进 fake_r;
    etc_dir 是假的单元文件目录, 写进 fake_etc(给了它, systemctl show 才照单元文件回答)"""
    os.makedirs(stub_dir, exist_ok=True)
    for name, body in STUBS.items():
        p = os.path.join(stub_dir, name)
        with open(p, 'w', encoding='utf-8', newline='\n') as f:
            f.write('#!/bin/bash\n' + body.replace('__W__', workdir) + '\n')
        os.chmod(p, 0o755)
    with open(os.path.join(workdir, 'fake_r'), 'w', encoding='utf-8') as f:
        f.write(server_dir)
    if os.path.exists(os.path.join(workdir, 'fake_etc')):
        os.remove(os.path.join(workdir, 'fake_etc'))
    if etc_dir:
        with open(os.path.join(workdir, 'fake_etc'), 'w', encoding='utf-8') as f:
            f.write(etc_dir)
    return env(stub_dir)


def env(stub_dir):
    return dict(os.environ, PATH=stub_dir + ':' + os.environ['PATH'])


def run(script, e, path, timeout=120):
    """把 script 写进 path, 用 bash 运行。返回 (退出码, 输出); 到了 timeout 还没结束时退出码是 124"""
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(script)
    os.chmod(path, 0o644)
    try:
        r = subprocess.run(['bash', path], env=e, capture_output=True, text=True, encoding='utf-8', timeout=timeout)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as ex:
        # 到时间还没结束(演练"一直在等"的情境用): 把到这时为止的输出交回去(超时的异常里带的可能是字节)
        parts = [x if isinstance(x, str) else (x or b'').decode('utf-8', 'replace') for x in (ex.stdout, ex.stderr)]
        return 124, ''.join(parts)
