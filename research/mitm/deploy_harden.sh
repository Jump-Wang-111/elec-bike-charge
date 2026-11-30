#!/bin/bash
# 【历史记录, 不能再运行】这个脚本在 2026-11-25 执行过一次, 留作当时的操作记录。它依赖的 evcharge-renew.sh 已在 2026-11-30 被 renew.py 取代(见 deploy_renew_controller.sh), 现在运行会在核对阶段失败。
# 部署代理程序的加固: 只监听本机回环地址(127.0.0.1) + 禁止 mitm 用户的程序连 8080 端口。
# 顺序: 核对暂存文件 -> 等安全窗口 -> 【修改之前】受控实验(重现连接风暴) -> 备份 -> 换入 -> 重启
#       -> 【修改之后】同样的实验 -> 验证正常的截获路径(手动触发一次换令牌)。
# 修改之前的实验没有重现风暴时, 不做任何修改, 直接结束(退出码 2)。换入之后任何一步失败都回滚。
# 受控实验的做法: 从服务器上直接连代理的 8080 端口。修改之前这会引出风暴(只让它持续几秒), 实验之后立刻重启代理程序把它停掉。
# 用法: bash deploy_harden.sh --check    只判断条件, 不执行
#       bash deploy_harden.sh --run      执行
# 事先要把 iptables.sh、evcharge-mitm.service、SHA256SUMS.harden(这两个文件的 sha256sum -c 格式清单)放进 /opt/mitm/_staging
set -u
STG=/opt/mitm/_staging
UNIT=/etc/systemd/system/evcharge-mitm.service
UNIT2=/opt/mitm/evcharge-mitm.service
IPT=/usr/local/sbin/evcharge-iptables.sh
STATE=/opt/mitm/data/last_token.json
SELF_IP=$(hostname -I | awk '{print $1}')

age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$STATE'))['ts']/1000))"; }
# 安全窗口: 续期服务、位置表拉取都没在运行, 上一次换令牌在 60~600 秒之前(实验加重启用不了 2 分钟, 期间定时器不应该触发换令牌)
in_window() {
  [ "$(systemctl is-active evcharge-renew)" != "active" ] && [ "$(systemctl is-active evcharge-devices)" != "active" ] \
    && [ "$(age)" -ge 60 ] && [ "$(age)" -le 600 ]
}
pid() { systemctl show evcharge-mitm -p MainPID --value; }
fds() { ls /proc/"$(pid)"/fd | wc -l; }
since_lines() { journalctl -u evcharge-mitm --since "@$1" --no-pager | sed -E 's/^.*mitmdump\[[0-9]*\]: //'; }
self_connects() { since_lines "$1" | grep -cE "server connect (127\.0\.0\.1|$SELF_IP):8080"; }

# 直接连 host 的 8080 端口。mode=bare 连上就关; mode=get 连上之后发一个最简单的 HTTP 请求
seed() {
  python3 - "$1" "$2" <<'PY'
import socket, sys, time
host, mode = sys.argv[1], sys.argv[2]
t0 = time.time()
try:
    s = socket.create_connection((host, 8080), timeout=3)
except OSError as e:
    print('   直接连 %s:8080 (%s): 没连上: %s' % (host, mode, e))
    sys.exit(0)
if mode == 'get':
    s.sendall(('GET / HTTP/1.1\r\nHost: %s\r\n\r\n' % host).encode())
time.sleep(0.3)
s.close()
print('   直接连 %s:8080 (%s): 连上了, %.2f 秒后关闭' % (host, mode, time.time() - t0))
PY
}
observe() {      # $1 起始时刻  $2 观察几秒。返回 0 表示出现了风暴
  sleep "$2"
  echo "   接下来 ${2} 秒: 代理程序连向自己 8080 的次数 $(self_connects "$1"), 日志一共 $(since_lines "$1" | wc -l) 行, 现在打开的文件数 $(fds)"
  [ "$(self_connects "$1")" -gt 50 ]
}
RESTART_AT=0
restart_proxy() {
  systemctl restart evcharge-mitm
  RESTART_AT=$(date +%s)
  for i in $(seq 1 20); do
    journalctl -u evcharge-mitm --since '-20 sec' --no-pager | grep -qE '\[capture [0-9:]+\] (已经推送过|推送成功)' && break
    sleep 1
  done
  sleep 1
  echo "   $(date -u +%T) 代理程序已重启: $(systemctl is-active evcharge-mitm), 打开的文件数 $(fds)"
}
rm_filter_rules() {
  iptables -S OUTPUT | grep -- '--comment evcharge-mitm' | sed 's/^-A /-D /' | while read -r rule; do iptables $rule; done
}

# 实验期间脚本如果中途结束(连接断开等), 重启代理程序, 不让实验引出的连接留在那里
STORM_POSSIBLE=0
on_exit() {
  if [ "$STORM_POSSIBLE" = 1 ]; then echo "!! 脚本中途结束, 重启代理程序"; restart_proxy; fi
}
trap on_exit EXIT

echo "== 1. 核对暂存文件 $(date -u +%T)"
(cd "$STG" && sha256sum -c SHA256SUMS.harden) || { echo "部署停止: 暂存文件的散列不对, 线上的文件没有动"; exit 1; }
bash -n "$STG/iptables.sh" || { echo "部署停止: iptables.sh 语法不对"; exit 1; }
grep -q -- '--listen-host 127.0.0.1' "$STG/evcharge-mitm.service" || { echo "部署停止: 单元文件里没有 --listen-host"; exit 1; }
echo "   服务器自己的地址: $SELF_IP; 现在打开的文件数 $(fds)"

if [ "${1:-}" != "--run" ]; then
  if in_window; then echo "条件满足(在安全窗口里), 现在可以执行 --run"; else echo "现在不在安全窗口里(上次换令牌 $(age) 秒前)"; fi
  exit 0
fi

echo "== 2. 等安全窗口"
for i in $(seq 1 60); do
  if in_window; then break; fi
  echo "  $(date -u +%T) 上次换令牌 $(age) 秒前, renew=$(systemctl is-active evcharge-renew) devices=$(systemctl is-active evcharge-devices); 等 15 秒"
  sleep 15
done
in_window || { echo "部署停止: 15 分钟内没有等到安全窗口, 线上的文件没有动"; exit 1; }
echo "   $(date -u +%T) 进入安全窗口, 上次换令牌 $(age) 秒前"

echo "== 3.【修改之前】受控实验: 直接连 $SELF_IP:8080"
STORM_POSSIBLE=1
TRIGGER=""
T=$(date +%s); seed "$SELF_IP" bare
if observe "$T" 3; then TRIGGER=bare; else
  echo "   没有出现风暴。换成直接连上来并发一个 HTTP 请求"
  T=$(date +%s); seed "$SELF_IP" get
  if observe "$T" 3; then TRIGGER=get; fi
fi
echo "-- 重启代理程序, 停掉实验引出的连接"
restart_proxy
sleep 2
echo "   重启之后: 连向自己 $(self_connects "$RESTART_AT") 次, 打开的文件数 $(fds)"
STORM_POSSIBLE=0
if [ -z "$TRIGGER" ]; then echo "两种直接的连接都没有重现风暴, 推断没有得到证实。不做任何修改, 到此结束"; exit 2; fi
echo "重现了。触发方式: $TRIGGER"

echo "== 4. 备份"
STAMP=$(date +%Y%m%d-%H%M%S)
BUNIT=$UNIT.bak-$STAMP; BUNIT2=$UNIT2.bak-$STAMP; BIPT=$IPT.bak-$STAMP
cp -p "$UNIT" "$BUNIT" && cp -p "$UNIT2" "$BUNIT2" && cp -p "$IPT" "$BIPT" || { echo "部署停止: 备份失败"; exit 1; }
echo "   $BUNIT"; echo "   $BUNIT2"; echo "   $BIPT"
LEGIT_FAILED=0
rollback() {
  echo "!! 回滚到部署之前的状态"
  cp -p "$BUNIT" "$UNIT"; cp -p "$BUNIT2" "$UNIT2"; cp -p "$BIPT" "$IPT"
  rm_filter_rules; bash "$IPT"
  systemctl daemon-reload; systemctl restart evcharge-mitm; sleep 4
  echo "   已恢复旧的启动配置和防火墙脚本。代理程序: $(systemctl is-active evcharge-mitm); 8080 监听在: $(ss -ltn | grep ':8080' | awk '{print $4}' | tr '\n' ' ')"
  if [ "$LEGIT_FAILED" = 1 ]; then
    echo "   重新触发一次换令牌, 确认已经恢复:"
    EV_MIN_INTERVAL=0 /usr/local/sbin/evcharge-renew.sh 2>&1 | grep -E 'RESULT=' | sed 's/^/   /'
  fi
}
die() { echo "部署失败: $*"; rollback; exit 1; }

echo "== 5. 换入 $(date -u +%T)"
in_window || die "换入之前安全窗口已经过了"
install -o root -g root -m 755 "$STG/iptables.sh" "$IPT" || die "安装 iptables.sh 失败"
install -o root -g root -m 644 "$STG/evcharge-mitm.service" "$UNIT" || die "安装单元文件失败"
install -o root -g root -m 644 "$STG/evcharge-mitm.service" "$UNIT2" || die "安装单元文件的副本失败"
echo "-- 装防火墙规则(跑两遍, 第二遍之后规则数量应当不变)"
bash "$IPT"; bash "$IPT"
iptables -S OUTPUT | grep evcharge-mitm | sed 's/^/   filter: /'
iptables -t nat -S OUTPUT | grep evcharge-mitm | sed 's/^/   nat:    /'
[ "$(iptables -S OUTPUT | grep -c evcharge-mitm)" = 1 ] && [ "$(iptables -t nat -S OUTPUT | grep -c evcharge-mitm)" = 1 ] || die "防火墙规则数量不对"
systemctl daemon-reload || die "daemon-reload 失败"
systemctl show evcharge-mitm -p ExecStart --no-pager | grep -q -- '--listen-host 127.0.0.1' || die "systemd 读到的启动配置里没有 --listen-host"
echo "-- 用新的启动配置重启代理程序"
restart_proxy
[ "$(systemctl is-active evcharge-mitm)" = "active" ] || die "代理程序没有处在运行状态"
ss -ltn | grep ':8080' | sed 's/^/   /'
[ "$(ss -ltn | grep -c ':8080')" = 1 ] && ss -ltn | grep ':8080' | grep -q '127\.0\.0\.1:8080' || die "监听地址不对(应当只有 127.0.0.1:8080)"

echo "== 6.【修改之后】同样的实验"
STORM_POSSIBLE=1
T=$(date +%s); seed "$SELF_IP" bare; seed "$SELF_IP" get
observe "$T" 3 && die "修改之后, 直接连 $SELF_IP:8080 仍然引出了风暴"
T=$(date +%s); seed 127.0.0.1 bare
observe "$T" 3 && die "修改之后, 直接连 127.0.0.1:8080 仍然引出了风暴"
T=$(date +%s); seed 127.0.0.1 get
observe "$T" 3 && die "修改之后, 直接连 127.0.0.1:8080 并发一个请求, 仍然引出了风暴"
STORM_POSSIBLE=0
echo "-- 代理程序对最后这个连接的记录"
since_lines "$T" | tail -n 8 | sed 's/^/   /'

echo "== 7. 验证正常的截获路径: 手动触发一次换令牌"
LEGIT_FAILED=1
EV_MIN_INTERVAL=0 /usr/local/sbin/evcharge-renew.sh > /tmp/harden_renew.out 2>&1; RC=$?
grep -E 'RESULT=|push:' /tmp/harden_renew.out | sed 's/^/   /'; rm -f /tmp/harden_renew.out
[ $RC -eq 0 ] || die "换令牌没有成功(退出码 $RC)"
LEGIT_FAILED=0
since_lines "$T" | grep -E 'client connect|server connect|token captured|\[capture ' | tail -n 6 | sed 's/^/   /'

echo "== 8. 最终状态 $(date -u +%T)"
for u in evcharge-mitm evcharge-redirect token_store evcharge-wechat evcharge-renew.timer; do
  printf '   %-22s %s\n' "$u" "$(systemctl is-active "$u")"
done
echo "   代理程序打开的文件数: $(fds)"
echo "回滚(挑两次换令牌之间做):"
echo "  cp -p $BUNIT $UNIT && cp -p $BUNIT2 $UNIT2 && cp -p $BIPT $IPT"
echo "  iptables -S OUTPUT | grep -- '--comment evcharge-mitm' | sed 's/^-A /-D /' | while read -r r; do iptables \$r; done"
echo "  bash $IPT && systemctl daemon-reload && systemctl restart evcharge-mitm"
