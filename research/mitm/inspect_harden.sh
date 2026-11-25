#!/bin/bash
# 只读检查(加固之前): 重定向规则脚本、代理程序的启动配置、监听情况
set -u
echo "== 时间 $(date -u +%T) UTC"
echo "== 重定向规则脚本(线上)"; sha256sum /usr/local/sbin/evcharge-iptables.sh /opt/mitm/evcharge-iptables.sh 2>&1; ls -la --time-style=long-iso /usr/local/sbin/evcharge-iptables.sh /opt/mitm/evcharge-iptables.sh 2>&1
echo "-- 内容"; cat /usr/local/sbin/evcharge-iptables.sh
echo "== 代理程序的单元文件(线上生效的那份)"
sha256sum /etc/systemd/system/evcharge-mitm.service /opt/mitm/evcharge-mitm.service /etc/systemd/system/evcharge-redirect.service /opt/mitm/evcharge-redirect.service
systemctl cat evcharge-mitm.service | grep -v '^#'
echo "== 生效的 ExecStart"; systemctl show evcharge-mitm -p ExecStart --no-pager | grep -o 'argv\[\]=[^;]*'
echo "== mitmdump 的 --listen-host 选项说明"
/opt/mitm/venv/bin/mitmdump --help 2>&1 | grep -A3 -- '--listen-host'
echo "== 现在的 nat 表(IPv4) OUTPUT 链"; iptables -t nat -S OUTPUT
echo "== ip6tables nat 表有没有规则"; ip6tables -t nat -S 2>&1 | grep -v '^-P' | head -5; echo "(上面没有输出就是只有默认策略)"
echo "== filter 表 OUTPUT 链"; iptables -S OUTPUT
echo "== 8080 的监听"; ss -ltn | grep ':8080'
echo "== 代理进程现在的文件数"; ls /proc/$(systemctl show evcharge-mitm -p MainPID --value)/fd | wc -l
echo "== 上次换令牌距今(秒)"; python3 -c "import json,time; print(int(time.time()-json.load(open('/opt/mitm/data/last_token.json'))['ts']/1000))"
echo "== journal 占用"; journalctl --disk-usage
echo "== 有没有别的单元引用 evcharge-iptables"; grep -rl 'evcharge-iptables' /etc/systemd/system/ 2>/dev/null
