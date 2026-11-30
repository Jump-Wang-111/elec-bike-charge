#!/bin/bash
# 部署"平台的接口地址写在一处"(2026-11-30, 契约文档第二十二节):
#   /opt/evcharge/platform.json            配置: 平台的接口地址
#   /opt/mitm/platform_addr.py             读它(所有访问平台的地方都用)
#   /usr/local/sbin/evcharge-iptables.sh   装规则时从配置读主机名, 只装这一个主机名的地址
# 装完规则后手动续期一次: 令牌应当重新截到(平台 2026-11-28 换了域名, 旧规则拦的是旧地址)。
# 新文件先上传到 /opt/mitm/_staging: platform.json  platform_addr.py  iptables.sh
#   不带参数: 只核对(暂存文件、语法、新规则会拦哪个地址、现在的规则), 不改动任何东西
#   --run:   等正在运行的这一次续期结束 -> 备份 -> 装文件 -> 运行规则脚本 -> 核对规则 -> 手动续期一次 -> 核对令牌可用
# 退出码: 0 成功(或只核对); 1 没做成
set -u
STG=/opt/mitm/_staging
CONF=/opt/evcharge/platform.json
ADDR=/opt/mitm/platform_addr.py
IPT=/usr/local/sbin/evcharge-iptables.sh
stop() { echo "STOP: $1"; exit 1; }

echo "=== 0. 部署前"
for f in platform.json platform_addr.py iptables.sh; do
    [ -f "$STG/$f" ] || stop "暂存目录里没有 $f"
    grep -q $'\r' "$STG/$f" && stop "$f 里有 Windows 换行符"
done
python3 -m py_compile "$STG/platform_addr.py" || stop "platform_addr.py 语法检查失败"
rm -rf "$STG/__pycache__"
bash -n "$STG/iptables.sh" || stop "iptables.sh 语法检查失败"
HOST=$(EV_PLATFORM_CONF="$STG/platform.json" python3 "$STG/platform_addr.py" host) || stop "$HOST"
IPS=$(getent ahosts "$HOST" | awk '{print $1}' | sort -u)
[ -n "$IPS" ] || stop "解析不出 $HOST"
echo "配置里的平台: $HOST -> $(echo $IPS | tr '\n' ' ')"
echo "现在的规则:"
iptables -t nat -S OUTPUT | grep -- '--comment evcharge-mitm' | sed 's/^/   /'
iptables -S OUTPUT | grep -- '--comment evcharge-mitm' | sed 's/^/   /'
echo "令牌服务里的令牌已经存了: $(curl -s -m 5 http://127.0.0.1:8734/ping | sed -E 's/.*"tokenAge": ([0-9]+).*/\1/') 秒"
echo "服务器上有没有这两个文件: $([ -f "$CONF" ] && echo "有 $CONF" || echo "没有 $CONF"); $([ -f "$ADDR" ] && echo "有 $ADDR" || echo "没有 $ADDR")"
[ "${1:-}" = "--run" ] || { echo "只核对了条件, 没有做修改。加 --run 执行"; exit 0; }

echo "=== 1. 等正在运行的这一次续期结束"
for i in $(seq 1 90); do [ "$(systemctl is-active evcharge-renew.service)" != active ] && break; sleep 1; done
[ "$(systemctl is-active evcharge-renew.service)" != active ] || stop "续期服务一直在运行, 没有换。服务器未改动"

echo "=== 2. 备份、装文件"
STAMP=$(date +%Y%m%d-%H%M%S)
cp -p "$IPT" "$IPT.bak-$STAMP" || stop "备份 $IPT 失败。服务器未改动"
cp -p /opt/mitm/iptables.sh "/opt/mitm/iptables.sh.bak-$STAMP" 2>/dev/null
for f in "$CONF" "$ADDR"; do [ -f "$f" ] && cp -p "$f" "$f.bak-$STAMP"; done
install -o root -g root -m 644 "$STG/platform.json" "$CONF" || stop "装 $CONF 失败。规则脚本还是旧的"
install -o root -g root -m 644 "$STG/platform_addr.py" "$ADDR" || stop "装 $ADDR 失败。规则脚本还是旧的"
install -o root -g root -m 755 "$STG/iptables.sh" "$IPT" || stop "装 $IPT 失败(备份在 $IPT.bak-$STAMP)"
install -o root -g root -m 644 "$STG/iptables.sh" /opt/mitm/iptables.sh || stop "装 /opt/mitm/iptables.sh 失败"

echo "=== 3. 运行规则脚本"
OUT=$("$IPT" 2>&1); RC=$?
echo "$OUT" | sed 's/^/   /'
NAT=$(iptables -t nat -S OUTPUT | grep -- '--comment evcharge-mitm')
FLT=$(iptables -S OUTPUT | grep -- '--comment evcharge-mitm')
echo "nat 规则: $NAT"
echo "filter 规则: $FLT"
OK=yes
[ "$RC" = 0 ] || OK=no
[ "$(echo "$NAT" | grep -c .)" = "$(echo "$IPS" | grep -c .)" ] || OK=no
for IP in $IPS; do echo "$NAT" | grep -q -- "-d $IP/32 " || OK=no; done
echo "$FLT" | grep -q -- '--dport 8080.*REJECT' || OK=no
[ "$(systemctl is-active evcharge-mitm)" = active ] || OK=no
if [ "$OK" != yes ]; then
    cp -p "$IPT.bak-$STAMP" "$IPT"; cp -p "/opt/mitm/iptables.sh.bak-$STAMP" /opt/mitm/iptables.sh
    rm -f "$CONF" "$ADDR"
    "$IPT"
    stop "规则没有装成预期的样子, 已恢复旧的规则脚本并重装了旧规则。请看上面的输出"
fi

echo "=== 4. 手动续期一次"
systemctl start evcharge-renew.service; RC=$?
journalctl -u evcharge-renew -n 16 --no-pager -o short-iso | sed -E 's/^[^ ]+ [^ ]+ [^ ]+ [^ ]+: //' | sed 's/^/   /'
echo "续期脚本退出码: $RC (0 = 换到了可用的令牌, 并且令牌服务确认收到了)"
echo "=== 5. 核对"
echo "代理日志末尾:"
journalctl -u evcharge-mitm -n 8 --no-pager -o short-iso | sed -E 's/^[^ ]+ [^ ]+ [^ ]+ [^ ]+: //' | sed 's/^/   /'
echo "用令牌服务里的令牌查一次充电桩(输出已打码):"
python3 /opt/mitm/verify_capture.py 2>&1 | sed 's/^/   /'
echo "令牌服务: $(curl -s -m 5 http://127.0.0.1:8734/ping)"
echo "回滚命令: cp -p $IPT.bak-$STAMP $IPT && cp -p /opt/mitm/iptables.sh.bak-$STAMP /opt/mitm/iptables.sh && rm -f $CONF $ADDR && $IPT"
[ "$RC" = 0 ] || stop "规则装好了, 但这次续期没有成功(规则保持为新装的: 旧规则拦不到现在的小程序)。请看上面的输出"
rm -rf "$STG"
echo DONE
