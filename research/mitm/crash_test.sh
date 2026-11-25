#!/bin/bash
# 自愈实测: 让微信主进程自行退出(不经 systemctl stop), 观察 systemd 是否自动重启、登录恢复是否发起请求。
set -u
export DISPLAY=:99
PID=$(systemctl show -p MainPID --value evcharge-wechat)
echo "before: MainPID=$PID procs=$(pgrep -fc '/opt/wechat') active=$(systemctl is-active evcharge-wechat)"
T0=$(date '+%Y-%m-%d %H:%M:%S')
kill -TERM "$PID"
for i in $(seq 1 40); do
  N=$(systemctl show -p MainPID --value evcharge-wechat)
  if [ "$N" != "$PID" ] && [ "$N" != "0" ] && [ "$(systemctl is-active evcharge-wechat)" = "active" ]; then break; fi
  sleep 1
done
echo "after ${i}s: MainPID=$(systemctl show -p MainPID --value evcharge-wechat) procs=$(pgrep -fc '/opt/wechat') NRestarts=$(systemctl show -p NRestarts --value evcharge-wechat)"
echo "--- systemd 对微信服务的记录 ---"
journalctl -u evcharge-wechat --since "$T0" --no-pager -o short-iso | grep -E 'Main process exited|Scheduled restart|Started|Stopped|Deactivated' | cut -c12-19,60-170
sleep 16
W=$(xdotool search --onlyvisible --name '^Weixin$' | head -1)
if [ -n "$W" ]; then eval "$(xdotool getwindowgeometry --shell "$W")"; echo "weixin window: ${WIDTH}x${HEIGHT}@${X},${Y}"; else echo "weixin window: none"; fi
echo "--- 此时的续期脚本(预期: 报未登录, 不操作界面) ---"
bash /opt/mitm/poke.sh 2>&1 | tail -n 1; echo "poke exit=${PIPESTATUS[0]}"
echo "--- 登录恢复: 手动触发一次(定时器本身每10分钟一次) ---"
systemctl start evcharge-wechat-keepalive.service
journalctl -u evcharge-wechat-keepalive --since "$T0" --no-pager -o short-iso | grep RESULT | cut -c12-19,60-200
echo DONE
