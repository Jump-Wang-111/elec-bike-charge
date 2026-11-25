#!/bin/bash
# 部署"推送令牌并确认"(capture.py、push_token.py、evcharge-renew.sh)。
# 顺序: 核对暂存文件 -> 再跑一次本地回归 -> 等安全窗口 -> 备份 -> 换入 -> 重启代理程序 -> 健康检查。
# 换入之后任何一步失败都回滚到部署之前的状态。令牌服务(token_store)不重启、不改动。
set -u
STG=/opt/mitm/_staging
CAP=/opt/mitm/capture.py
PUSH=/opt/mitm/push_token.py
REN=/usr/local/sbin/evcharge-renew.sh
REN2=/opt/mitm/evcharge-renew.sh
STATE=/opt/mitm/data/last_token.json
KEY=$(sed -n 's/^KEY = "\(.*\)".*/\1/p' "$STG/push_token.py")

echo "== 1. 核对暂存文件的散列"
sha256sum "$STG/push_token.py" "$STG/capture.py" "$STG/evcharge-renew.sh"
bash -n "$STG/evcharge-renew.sh" || { echo "部署停止: 暂存的 evcharge-renew.sh 语法不对"; exit 1; }
[ -n "$KEY" ] || { echo "部署停止: 读不到 push_token.py 里的 KEY"; exit 1; }

echo "== 2. 本地回归(模拟的令牌服务, 不碰线上的文件)"
OUT=$(python3 "$STG/selftest_push.py" "$STG" 2>&1); RC=$?
echo "$OUT" | tail -n 2
if [ $RC -ne 0 ]; then echo "部署停止: 本地回归没有通过"; echo "$OUT" | tail -n 12; exit 1; fi

age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$STATE'))['ts']/1000))"; }
echo "== 3. 等安全窗口: 续期服务、位置表拉取都没在运行, 上一次换令牌在 60~780 秒之前"
in_window() {
  [ "$(systemctl is-active evcharge-renew)" != "active" ] && [ "$(systemctl is-active evcharge-devices)" != "active" ] \
    && [ "$(age)" -ge 60 ] && [ "$(age)" -le 780 ]
}
for i in $(seq 1 60); do
  if in_window; then break; fi
  echo "  $(date -u +%T) 上次换令牌 $(age) 秒前, renew=$(systemctl is-active evcharge-renew) devices=$(systemctl is-active evcharge-devices); 等 15 秒"
  sleep 15
done
in_window || { echo "部署停止: 15 分钟内没有等到安全窗口, 线上的文件没有动"; exit 1; }
echo "  $(date -u +%T) 进入安全窗口, 上次换令牌 $(age) 秒前"

echo "== 4. 备份"
STAMP=$(date +%Y%m%d-%H%M%S)
BCAP=$CAP.bak-$STAMP; BREN=$REN.bak-$STAMP; BREN2=$REN2.bak-$STAMP
cp -p "$CAP" "$BCAP" && cp -p "$REN" "$BREN" && cp -p "$REN2" "$BREN2" || { echo "部署停止: 备份失败"; exit 1; }
echo "  $BCAP"; echo "  $BREN"; echo "  $BREN2"

RESTORED=0
rollback() {
  echo "!! 回滚到部署之前的状态"
  cp -p "$BCAP" "$CAP"; cp -p "$BREN" "$REN"; cp -p "$BREN2" "$REN2"
  rm -f "$PUSH"
  systemctl restart evcharge-mitm; sleep 3
  RESTORED=1
  echo "   已恢复旧的 capture.py 和 evcharge-renew.sh, 代理程序: $(systemctl is-active evcharge-mitm)"
}
die() { echo "部署失败: $*"; rollback; exit 1; }

echo "== 5. 换入"
in_window || die "换入之前安全窗口已经过了"
install -o root -g root -m 644 "$STG/push_token.py" "$PUSH" || die "安装 push_token.py 失败"
# 以 mitm 用户的身份推一次: 现在的记录是旧格式(没有 pushed 字段), 会把当前令牌重推一遍(同一个令牌重推没有副作用)
OUT=$(runuser -u mitm -- /usr/bin/python3 "$PUSH" 2>&1); RC=$?
echo "  push_token.py: $OUT (退出码 $RC)"
[ $RC -eq 0 ] || die "push_token.py 以 mitm 用户的身份运行失败"
install -o root -g root -m 755 "$STG/evcharge-renew.sh" "$REN" || die "安装 evcharge-renew.sh 失败"
install -o root -g root -m 644 "$STG/evcharge-renew.sh" "$REN2" || die "安装 evcharge-renew.sh 的副本失败"
bash -n "$REN" || die "换入后的 evcharge-renew.sh 语法不对"
install -o root -g root -m 644 "$STG/capture.py" "$CAP" || die "安装 capture.py 失败"

echo "== 6. 重启代理程序(新的 capture.py 要重启才生效)"
systemctl restart evcharge-mitm || die "重启 evcharge-mitm 失败"
# 新的 capture.py 一启动就会让推送线程检查一次; 看到它输出"已经推送过"或"推送成功"才算起来了
for i in $(seq 1 20); do
  if journalctl -u evcharge-mitm --since '-25 sec' --no-pager | grep -qE '\[capture [0-9:]+\] (已经推送过|推送成功)'; then break; fi
  sleep 1
done
[ "$(systemctl is-active evcharge-mitm)" = "active" ] || die "evcharge-mitm 没有处在运行状态"
journalctl -u evcharge-mitm --since '-30 sec' --no-pager | grep -E '\[capture ' | tail -3 | sed 's/^.*mitmdump\[[0-9]*\]: //'
journalctl -u evcharge-mitm --since '-30 sec' --no-pager | grep -qE '\[capture [0-9:]+\] (已经推送过|推送成功)' || die "代理程序启动后没有看到推送线程的输出"

echo "== 7. 验证"
sha256sum "$PUSH" "$CAP" "$REN"
echo "-- 各个服务"; for u in evcharge-mitm token_store evcharge-wechat evcharge-renew.timer; do printf '   %-22s %s\n' "$u" "$(systemctl is-active $u)"; done
echo "-- last_token.json(令牌打码)"
python3 - <<'PY'
import json, time
d = json.load(open('/opt/mitm/data/last_token.json'))
print('  ', {k: (v[:4] + '…' if isinstance(v, str) and k in ('openId', 'authorization') else v) for k, v in d.items()})
PY
echo "-- 令牌服务里存的是不是文件里的这个令牌"
python3 - "$KEY" <<'PY'
import json, sys, urllib.request
key = sys.argv[1]
o = json.load(urllib.request.urlopen('http://127.0.0.1:8734/token?key=' + key, timeout=5))
d = json.load(open('/opt/mitm/data/last_token.json'))
print('   相同' if o.get('authorization') == d['authorization'] and o.get('openId') == d['openId'] else '   不同!')
PY
echo "-- 手动跑一次续期脚本(现在应当是 skip)"
/usr/local/sbin/evcharge-renew.sh; echo "   退出码 $?"
echo "-- 文件的所有者"; stat -c '   %U:%G %a %n' /opt/mitm/data/last_token.json /opt/mitm/data/last_token.lock "$PUSH" "$CAP" "$REN"
echo "== 部署完成 $(date -u +%T)"
echo "回滚命令: cp -p $BCAP $CAP && cp -p $BREN $REN && cp -p $BREN2 $REN2 && rm -f $PUSH && systemctl restart evcharge-mitm"
