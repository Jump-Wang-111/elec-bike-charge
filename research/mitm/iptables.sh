#!/bin/bash
# 把本机发往充电平台 443 的连接重定向到 mitmproxy(8080), 并禁止 mitm 用户的程序去连 8080 端口。
# 只匹配平台域名的 IP; 排除 mitm 用户自己的出站, 否则 mitmproxy 的上游连接会被重定向回自己形成回环。
PORT=8080
# 清掉本脚本上次添加的规则(平台IP可能变化), 再按当前解析结果添加
iptables -t nat -S OUTPUT | grep -- '--comment evcharge-mitm' | sed 's/^-A /-t nat -D /' \
  | while read -r rule; do iptables $rule; done
iptables -S OUTPUT | grep -- '--comment evcharge-mitm' | sed 's/^-A /-D /' \
  | while read -r rule; do iptables $rule; done
for IP in $(getent ahosts mini.99cda.com | awk '{print $1}' | sort -u); do
    iptables -t nat -I OUTPUT 1 -d "$IP" -p tcp --dport 443 -m owner ! --uid-owner mitm \
        -m comment --comment evcharge-mitm -j REDIRECT --to-ports $PORT
done
# 禁止 mitm 用户的程序(也就是 mitmproxy)去连任何地址的 8080 端口。
# 透明代理模式下, 只要有连接直接连到代理自己的 8080(没有经过重定向), 代理就把"原本的目的地"当成要连的服务器,
# 结果连回自己; 新的连接又被当成新来的客户端, 再连回自己, 不断循环。2026-11-25 实测: 每秒一百多个连接,
# 打开的文件数到上限(1024)。有了这条规则, 第一次"连回自己"就被拒绝, 循环走不起来。
# mitmproxy 自己的正常出站只有平台的 443 和令牌服务的 8734, 不受这条规则影响。
iptables -I OUTPUT 1 -p tcp --dport $PORT -m owner --uid-owner mitm \
    -m comment --comment evcharge-mitm -j REJECT
echo "evcharge-mitm rules: nat $(iptables -t nat -S OUTPUT | grep -c evcharge-mitm), filter $(iptables -S OUTPUT | grep -c evcharge-mitm)"
