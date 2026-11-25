#!/bin/bash
# 只读检查: 重启之前代理程序的"连接风暴 + Too many open files"是什么时候开始的、谁在连、连去哪里
set -u
PID=$(systemctl show evcharge-mitm -p MainPID --value)
echo "== 现在的代理进程 $PID"
grep 'open files' /proc/$PID/limits
echo "   已打开的文件数: $(ls /proc/$PID/fd | wc -l)"
echo "== journal 占用与保留的最早时间"
journalctl --disk-usage
journalctl -u evcharge-mitm --no-pager -o short-iso | head -n 1 | cut -c1-40
echo "== 日志里最早的一条 Too many open files"
journalctl -u evcharge-mitm --no-pager -o short-iso | grep -m1 'Too many open files' | cut -c1-80
echo "== 每小时的行数(代理程序的日志)"
journalctl -u evcharge-mitm --no-pager -o short-iso | cut -c1-13 | uniq -c | tail -n -60 | head -n 60
echo "== 重启前最后 1 分钟里: 客户端是谁(源地址), 连去哪里(目的地址)"
journalctl -u evcharge-mitm --since '2026-11-25 04:42:00' --until '2026-11-25 04:43:10' --no-pager \
  | sed -E 's/^.*mitmdproxy\[[0-9]*\]: //; s/^.*mitmdump\[[0-9]*\]: //' > /tmp/mitm_last_min.txt
grep -c 'client connect' /tmp/mitm_last_min.txt
grep 'client connect' /tmp/mitm_last_min.txt | sed -E 's/^\[[0-9:.]+\] client connect //; s/:[0-9]+$//' | sort | uniq -c | sort -rn | head -5
grep 'server connect' /tmp/mitm_last_min.txt | sed -E 's/^\[[0-9:.]+\] server connect //' | sed -E 's/^([0-9.]+):[0-9]+$/\1/' | sort | uniq -c | sort -rn | head -5
echo "== 一段原文(连续 24 行)"
sed -n '2000,2023p' /tmp/mitm_last_min.txt | cut -c1-120
echo "== 这 1 分钟里有没有换令牌的请求"
grep -c 'userAuthorization' /tmp/mitm_last_min.txt
rm -f /tmp/mitm_last_min.txt
echo "== 小程序日志最后 15 行里带 fail/err 的"
LOG=$(find /home/wxuser/.xwechat -path '*wx4585*/miniprogramLog/log1' 2>/dev/null | head -1)
[ -n "$LOG" ] && tail -n 400 "$LOG" | grep -aiE 'fail|error|timeout' | tail -n 8 | cut -c1-200
echo "== 透明代理的重定向规则"
iptables -t nat -S PREROUTING | head -5; iptables -t nat -S OUTPUT | head -5
