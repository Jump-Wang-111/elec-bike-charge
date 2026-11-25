#!/bin/bash
# 只读检查(连接风暴的来源): 8080 端口现在监听在哪些地址上、合法的连接是怎么进来的、外部能不能连到它
set -u
strip() { sed -E 's/^.*mitmdump\[[0-9]*\]: //'; }
echo "== mitm 用户的 uid(重定向规则里排除的是 997)"; id mitm
echo "== 监听 8080 和 8734 的地址"
ss -ltnp | grep -E ':8080|:8734' | sed -E 's/users:\(\("([^"]+)",pid=([0-9]+).*/\1 pid=\2/'
echo "== 重启之后(没有风暴时)代理程序收到的连接: 客户端地址、连去哪里"
journalctl -u evcharge-mitm --since '2026-11-25 04:43:19' --no-pager | strip | grep -E 'client connect|server connect' | cut -c1-90
echo "== filter 表的 INPUT 链(前 15 行)"; iptables -S INPUT | head -15
echo "== DOCKER 链里和 8080 有关的规则"; iptables -t nat -S DOCKER | grep -E '8080' || echo "(没有)"
echo "== docker 发布的端口"; docker ps --format '{{.Names}}: {{.Ports}}' 2>/dev/null | cut -c1-160 | head -12
echo "== journald 的上限设置"; grep -vE '^#|^$' /etc/systemd/journald.conf 2>/dev/null; echo "(上面没有输出就是全用默认值)"
echo "== 整个 journal 最早的一条记录"; journalctl --no-pager -o short-iso 2>/dev/null | head -n 1 | cut -c1-60
echo "== 重启前的进程在风暴里占用的资源(从 journal 里找)"; systemctl show evcharge-mitm -p MemoryCurrent -p TasksCurrent --no-pager
echo "== 服务器上其它会连 8080 的东西: 当前到 8080 的连接"; ss -tn | grep -E ':8080' | head -5 || true
