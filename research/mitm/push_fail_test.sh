#!/bin/bash
# 受控复现"推送失败之后自动重试"。在真实环境里做, 会真的换一次令牌。
#
# 做法: 加一条临时的 iptables 规则, 让 mitm 用户(代理程序、以及以 mitm 身份运行的推送)连不上本机的令牌服务。
#       App 取令牌走的是另一条路(公网 → 网关 → 令牌服务), 不受这条规则影响。
#       然后手动触发一次换令牌, 观察: 推送失败 → 每 30 秒重试 → 去掉规则后下一次重试成功。
# 影响时长: 从换令牌那一刻起, 到推送成功为止(大约 1 分半), 令牌服务里是已经作废的旧令牌。
#          这段时间里 App 刷新会提示"令牌已过期", 推送成功后恢复。
# 用法: bash push_fail_test.sh --check    只判断现在能不能做, 不执行
#       bash push_fail_test.sh --run      执行。HOLD=秒数 指定推送失败之后让它继续失败多久(默认 35 秒)
set -u
STATE=/opt/mitm/data/last_token.json
RULE="-d 127.0.0.1 -p tcp --dport 8734 -m owner --uid-owner mitm -j REJECT"
HOLD=${HOLD:-35}
KEY=$(sed -n 's/^KEY = "\(.*\)".*/\1/p' /opt/mitm/push_token.py)

age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$STATE'))['ts']/1000))"; }
pushed() { python3 -c "import json; print(json.load(open('$STATE')).get('pushed'))"; }
show() {
  python3 - <<'PY'
import json
d = json.load(open('/opt/mitm/data/last_token.json'))
print('   ', {k: (v[:4] + '…' if isinstance(v, str) and k in ('openId', 'authorization') else v) for k, v in d.items()})
PY
}
logs() { journalctl -u evcharge-mitm --since "@$T0" --no-pager | grep -E '\[capture |token captured' | sed 's/^.*mitmdump\[[0-9]*\]: //'; }
# 安全窗口: 续期服务没在运行, 上一次换令牌在 60~900 秒之前(测试要 2 分钟左右, 期间定时器不应该自己触发换令牌)
in_window() { [ "$(systemctl is-active evcharge-renew)" != "active" ] && [ "$(age)" -ge 60 ] && [ "$(age)" -le 900 ]; }

if [ "${1:-}" != "--run" ]; then
  if in_window && ! iptables -C OUTPUT $RULE 2>/dev/null; then echo "条件满足, 现在可以执行 (--run)"; exit 0; fi
  echo "条件不满足(续期服务在运行、上次换令牌不到 60 秒或超过 900 秒、或者临时规则已经存在), 现在不能执行"; exit 1
fi
in_window || { echo "现在不在安全窗口里, 不执行"; exit 1; }
if iptables -C OUTPUT $RULE 2>/dev/null; then echo "临时规则已经存在, 不执行"; exit 1; fi

iptables -I OUTPUT 1 $RULE || { echo "加规则失败"; exit 1; }
trap 'iptables -D OUTPUT $RULE 2>/dev/null; echo "$(date -u +%T) 已删除临时规则"' EXIT
T0=$(date +%s)
echo "$(date -u +%T) 已加临时规则: mitm 用户到 127.0.0.1:8734 的连接被拒绝"
curl -s -o /dev/null -w "   以 root 身份请求令牌服务的 /ping: HTTP %{http_code}(不受影响)\n" http://127.0.0.1:8734/ping

echo "== 1. 手动触发一次换令牌(EV_MIN_INTERVAL=0)"
EV_MIN_INTERVAL=0 /usr/local/sbin/evcharge-renew.sh; RC=$?
echo "   续期脚本退出码 $RC (期望 1, push_failed)"
echo "== 2. 换令牌之后的记录(期望 pushed 是 False, 原因是连不上令牌服务)"; show
echo "== 3. 代理程序的日志"; logs

echo "== 4. 让推送继续失败 $HOLD 秒, 看它是不是每 30 秒重试一次"
sleep $HOLD
logs
show

echo "== 5. 去掉临时规则"
iptables -D OUTPUT $RULE; T2=$(date +%s)
trap - EXIT
for i in $(seq 1 60); do [ "$(pushed)" = "True" ] && break; sleep 1; done
echo "$(date -u +%T) pushed = $(pushed) (去掉规则后 $(( $(date +%s) - T2 )) 秒)"
show
logs

echo "== 6. 令牌服务里存的是不是文件里的新令牌"
python3 - "$KEY" <<'PY'
import json, sys, urllib.request
o = json.load(urllib.request.urlopen('http://127.0.0.1:8734/token?key=' + sys.argv[1], timeout=5))
d = json.load(open('/opt/mitm/data/last_token.json'))
print('   相同' if o.get('authorization') == d['authorization'] and o.get('openId') == d['openId'] else '   不同!')
PY
echo "== 7. 续期脚本现在的判断(期望 skip, 退出码 0)"
/usr/local/sbin/evcharge-renew.sh; echo "   退出码 $?"
echo "== 8. 临时规则还在不在(期望 0 行)"; iptables -S OUTPUT | grep -c 8734
echo "受控复现结束 $(date -u +%T)"
