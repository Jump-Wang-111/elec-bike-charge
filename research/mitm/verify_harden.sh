#!/bin/bash
# 加固之后的补充验证(只读 + 几个不发送数据的连接尝试)
set -u
echo "== 时间 $(date -u +%T) UTC"
echo "== 1. 防火墙规则对 mitm 用户是否生效(以 mitm 用户的身份试连, 不发送任何数据)"
runuser -u mitm -- /usr/bin/python3 - <<'PY'
import socket
def try_connect(host, port, note):
    s = socket.socket()
    s.settimeout(4)
    try:
        s.connect((host, port))
        r = '连上了'
    except OSError as e:
        r = '没有连上: %s' % e
    finally:
        s.close()
    print('   mitm 用户 -> %s:%s (%s): %s' % (host, port, note, r))
try_connect('127.0.0.1', 8080, '代理自己的端口, 应当被防火墙规则拒绝')
try_connect('10.x.x.x', 8080, '服务器地址上的 8080, 那里已经没有监听, 应当连不上')
try_connect('127.0.0.1', 8734, '令牌服务, 应当连得上')
try_connect('47.97.33.144', 443, '平台, 应当连得上')
PY
echo "== 2. 各个代理进程的起止时间(确认实验引出的连接是旧进程的, 新进程没有继续)"
journalctl -u evcharge-mitm --since '2026-11-25 06:58:40' --no-pager -o short-iso | grep -o 'mitmdump\[[0-9]*\]' | sort | uniq -c | sed 's/^/   行数 /'
for p in $(journalctl -u evcharge-mitm --since '2026-11-25 06:58:40' --no-pager | grep -o 'mitmdump\[[0-9]*\]' | sort -u); do
  first=$(journalctl -u evcharge-mitm --since '2026-11-25 06:58:40' --no-pager -o short-iso | grep -F "$p" | head -n 1 | cut -c12-23)
  last=$(journalctl -u evcharge-mitm --since '2026-11-25 06:58:40' --no-pager -o short-iso | grep -F "$p" | tail -n 1 | cut -c12-23)
  selfn=$(journalctl -u evcharge-mitm --since '2026-11-25 06:58:40' --no-pager | grep -F "$p" | grep -c 'server connect 10.x.x.x:8080')
  echo "   $p: $first ~ $last, 连向自己 $selfn 次"
done
echo "== 3. 现在的代理进程"
PID=$(systemctl show evcharge-mitm -p MainPID --value)
echo "   pid $PID, 启动于 $(ps -o lstart= -p "$PID"), 打开的文件数 $(ls /proc/$PID/fd | wc -l)"
echo "   启动以来连向自己 8080 的次数: $(journalctl -u evcharge-mitm _PID=$PID --no-pager | grep -cE 'server connect (127\.0\.0\.1|172\.16\.0\.53):8080')"
echo "   启动以来的日志行数: $(journalctl -u evcharge-mitm _PID=$PID --no-pager | wc -l)"
echo "== 4. 监听与规则"
ss -ltn | grep ':8080' | sed 's/^/   /'
iptables -S OUTPUT | sed 's/^/   /'
iptables -t nat -S OUTPUT | grep evcharge-mitm | sed 's/^/   /'
echo "   开机自动装规则的服务: $(systemctl is-enabled evcharge-redirect) / $(systemctl is-active evcharge-redirect)"
systemctl show evcharge-mitm -p ExecStart --no-pager | grep -o 'argv\[\]=[^;]*' | sed 's/^/   /'
echo "== 5. 文件"
sha256sum /usr/local/sbin/evcharge-iptables.sh /etc/systemd/system/evcharge-mitm.service /opt/mitm/evcharge-mitm.service
ls -la --time-style=long-iso /usr/local/sbin/evcharge-iptables.sh /etc/systemd/system/evcharge-mitm.service
echo "== 6. 最近的续期结果"
journalctl -u evcharge-renew --no-pager -o short-iso | grep 'RESULT=' | tail -n 3 | sed -E 's/ (evcharge-renew\.sh|python3)\[[0-9]*\]:/ :/'
for u in evcharge-mitm evcharge-redirect token_store evcharge-wechat evcharge-renew.timer evcharge-devices.timer; do printf '   %s=%s' "$u" "$(systemctl is-active "$u")"; done; echo
