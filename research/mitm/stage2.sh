#!/bin/bash
# 第二阶段: 安装服务 + CA + 重定向规则, 然后戳一次小程序验证捕获。幂等。
set -u
[ -f /opt/mitm/INSTALL_DONE ] || { echo "INSTALL_NOT_DONE"; tail -5 /opt/mitm/install.log; exit 1; }
tail -3 /opt/mitm/install.log
mkdir -p /opt/mitm/conf /opt/mitm/data
chown mitm:mitm /opt/mitm/conf /opt/mitm/data
chmod 644 /opt/mitm/capture.py
cp /opt/mitm/evcharge-mitm.service /opt/mitm/evcharge-redirect.service /etc/systemd/system/
cp /opt/mitm/iptables.sh /usr/local/sbin/evcharge-iptables.sh && chmod 755 /usr/local/sbin/evcharge-iptables.sh
systemctl daemon-reload
systemctl enable --now evcharge-mitm
sleep 5

echo "=== CA ==="
if [ -f /opt/mitm/conf/mitmproxy-ca-cert.pem ]; then
  cp /opt/mitm/conf/mitmproxy-ca-cert.pem /usr/local/share/ca-certificates/evcharge-mitm.crt
  update-ca-certificates 2>&1 | tail -2
else
  echo "CA_NOT_GENERATED"; journalctl -u evcharge-mitm -n 10 --no-pager; exit 1
fi

echo "=== 重定向规则 ==="
systemctl enable --now evcharge-redirect

echo "=== 戳小程序 ==="
LOG=$(find /home/wxuser/.xwechat -path '*wx4585*/miniprogramLog/log1' | head -1)
before=$(wc -l < "$LOG")
DISPLAY=:99 xdotool mousemove 360 424 click 1
sleep 8
echo "--- 小程序日志(新增) ---"
tail -n +$((before+1)) "$LOG" | grep -aE 'wx.login|request' | tail -5
echo "--- mitmproxy 日志 ---"
journalctl -u evcharge-mitm -n 20 --no-pager | cut -c1-200
echo "--- 捕获文件 ---"
ls -la /opt/mitm/data/
echo DONE
