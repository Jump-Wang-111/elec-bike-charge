#!/bin/bash
# 只读检查: 代理程序部署前那些 Traceback 是什么、从什么时候开始的; 重启之后还有没有
set -u
strip() { sed -E 's/^.*mitmdump\[[0-9]*\]: //'; }
echo "== 部署前最后 10 分钟(04:33~04:43)异常行的类型(去掉 Traceback 头和调用栈)"
journalctl -u evcharge-mitm --since '2026-11-25 04:33:00' --until '2026-11-25 04:43:10' --no-pager | strip \
  | grep -vE '^(Traceback \(most|  |$)' | sed -E 's/\[[0-9:.]+\]//; s/[0-9]+/N/g' | cut -c1-150 | sort | uniq -c | sort -rn | head -8
echo "== 每 10 分钟的 Traceback 行数(部署之前)"
for h in 01 02 03 04; do for m in 00 10 20 30 40 50; do
  n=$(journalctl -u evcharge-mitm --since "2026-11-25 $h:$m:00" --until "2026-11-25 $h:$m:59 +10min" --no-pager 2>/dev/null | grep -c '^.*Traceback')
  printf '%s:%s=%s  ' "$h" "$m" "$n"; done; echo; done
echo "== 重启(04:43:19)之后"
journalctl -u evcharge-mitm --since '2026-11-25 04:43:19' --no-pager | grep -c 'Traceback'
echo "== 重启之后日志里一共有多少行, 按类型"
journalctl -u evcharge-mitm --since '2026-11-25 04:43:19' --no-pager | strip | sed -E 's/^\[[0-9:.]+\]//; s/[0-9]+/N/g' | cut -c1-70 | sort | uniq -c | sort -rn | head -8
echo "== 代理程序是什么时候启动的(上一次重启)"
systemctl show evcharge-mitm -p ActiveEnterTimestamp -p NRestarts --no-pager
