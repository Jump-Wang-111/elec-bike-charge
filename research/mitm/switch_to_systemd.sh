#!/bin/bash
# 【历史记录, 不能再运行】这个脚本在 2026-11-23 执行过一次, 留作当时的操作记录。它依赖的 evcharge-renew.sh 已在 2026-11-30 被 renew.py 取代(见 deploy_renew_controller.sh), 现在运行会在核对阶段失败。
# 把 Xvfb 和微信从手动启动切换为 systemd 托管, 启用登录恢复定时器, 然后发起一次快捷登录。
# 会重启微信一次: 微信停在登录界面, 需要在手机上确认登录(由 evcharge-wechat-keepalive 发起请求)。
set -u
for f in evcharge-xvfb.service evcharge-wechat.service evcharge-wechat-keepalive.service evcharge-wechat-keepalive.timer; do
  sed -i 's/\r$//' "/opt/mitm/$f"
  install -m 644 "/opt/mitm/$f" "/etc/systemd/system/$f"
done
sed -i 's/\r$//' /opt/mitm/wechat_keepalive.sh /opt/mitm/poke.sh /opt/mitm/evcharge-renew.sh
bash -n /opt/mitm/wechat_keepalive.sh && bash -n /opt/mitm/poke.sh && bash -n /opt/mitm/evcharge-renew.sh \
  || { echo SYNTAX_ERROR; exit 1; }
install -m 755 /opt/mitm/wechat_keepalive.sh /usr/local/sbin/evcharge-wechat-keepalive.sh
install -m 755 /opt/mitm/evcharge-renew.sh /usr/local/sbin/evcharge-renew.sh
systemctl daemon-reload

echo "=== 1. 停止手动启动的微信和 Xvfb (SIGTERM) ==="
pkill -TERM -f '/opt/wechat/wechat'
for i in $(seq 1 25); do pgrep -f '/opt/wechat' >/dev/null || break; sleep 1; done
echo "wechat procs left: $(pgrep -fc '/opt/wechat')"
pkill -x Xvfb; sleep 2
echo "xvfb procs left: $(pgrep -cx Xvfb)"

echo "=== 2. 由 systemd 启动 ==="
systemctl enable --now evcharge-xvfb.service 2>&1 | tail -1; sleep 2
systemctl enable --now evcharge-wechat.service 2>&1 | tail -1; sleep 16
echo "xvfb=$(systemctl is-active evcharge-xvfb) wechat=$(systemctl is-active evcharge-wechat) procs=$(pgrep -fc '/opt/wechat')"

echo "=== 3. 登录恢复定时器 + 发起一次快捷登录 ==="
systemctl enable --now evcharge-wechat-keepalive.timer 2>&1 | tail -1
echo "keepalive timer: $(systemctl is-active evcharge-wechat-keepalive.timer)"
/usr/local/sbin/evcharge-wechat-keepalive.sh
export DISPLAY=:99
echo "windows: $(for w in $(xdotool search --onlyvisible --name '.'); do echo "$(xdotool getwindowname $w)|$(xdotool getwindowgeometry $w | tr '\n' ' ')"; done | grep -v '^|' | sort | tr '\n' ' ')"
echo DONE
