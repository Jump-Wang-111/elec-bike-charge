#!/bin/bash
# 部署修复后的续期脚本, 验证退出码, 启用定时器(与 PC 推送器并行运行)。幂等。
set -u
sed -i 's/\r$//' /opt/mitm/evcharge-renew.sh
bash -n /opt/mitm/evcharge-renew.sh || { echo RENEW_SYNTAX_ERROR; exit 1; }
install -m 755 /opt/mitm/evcharge-renew.sh /usr/local/sbin/evcharge-renew.sh

echo "=== 1. 两次完整续期(间隔设为0), 预期 renewed_ok 且退出码 0 ==="
for n in 1 2; do
  EV_MIN_INTERVAL=0 /usr/local/sbin/evcharge-renew.sh > /tmp/renew_test.log 2>&1; echo "run $n exit=$?"
  grep -E 'icon locate:|windows|wx.login success|captured and' /tmp/renew_test.log | sed 's/^  poke: //' | cut -c1-170
  grep -E '^RESULT' /tmp/renew_test.log
  sleep 3
done

echo "=== 2. 经 systemd 运行(刚续过, 预期 skip 且退出码 0) ==="
systemctl start evcharge-renew.service; echo "systemctl start exit=$?"
systemctl show evcharge-renew.service -p Result -p ExecMainStatus | tr '\n' ' '; echo
journalctl -u evcharge-renew -n 2 --no-pager | cut -c60-200

echo "=== 3. 启用定时器 ==="
systemctl enable --now evcharge-renew.timer 2>&1 | tail -1
echo "enabled=$(systemctl is-enabled evcharge-renew.timer) active=$(systemctl is-active evcharge-renew.timer)"
systemctl list-timers evcharge-renew.timer --no-pager | sed -n 2p | cut -c1-120

echo "=== 4. 捕获文件与 token_store ==="
python3 /opt/mitm/verify_capture.py
echo DONE
