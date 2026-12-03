#!/bin/bash
# 等下一次由定时器触发的换令牌结束, 然后打印它的结果。用法: bash watch_next.sh <HH:MM:SS>(UTC, 只看这个时刻之后的记录)
set -u
SINCE=${1:?需要给出一个 UTC 时刻}
echo "$(date -u +%T) 等待 $SINCE 之后的第一条续期结果"
for i in $(seq 1 240); do      # 最多等 20 分钟
  L=$(journalctl -u evcharge-renew --no-pager -o short-iso | grep 'RESULT=' | tail -1)
  T=$(echo "$L" | cut -c12-19)
  if [ -n "$T" ] && [ "$T" \> "$SINCE" ]; then break; fi
  sleep 5
done
sleep 3
echo "== 续期记录"
journalctl -u evcharge-renew --since "-25 min" --no-pager -o short-iso | grep -E 'RESULT=' | sed -E 's/ (evcharge-renew\.sh|python3)\[[0-9]*\]:/ :/' | tail -n 8
echo "== 代理程序的推送日志"
journalctl -u evcharge-mitm --since "-25 min" --no-pager -o short-iso | grep -E '\[capture |token captured' | sed 's/ mitmdump\[[0-9]*\]:/ :/' | tail -n 8
echo "== last_token.json(令牌打码)"
python3 - <<'PY'
import json, time
d = json.load(open('/opt/evcharge/data/last_token.json'))
print('   ', {k: (v[:4] + '…' if isinstance(v, str) and k in ('openId', 'authorization') else v) for k, v in d.items()})
print('    距换令牌 %d 秒' % (time.time() - d['ts'] / 1000))
PY
echo "== 令牌服务里存的是不是文件里的这个令牌"
KEY=$(python3 -c 'import json; print(json.load(open("/opt/evcharge/secrets.json"))["token_key"])' 2>/dev/null)     # 运行时从服务器上的 secrets.json 读, 不写死
[ -n "$KEY" ] || { echo "读不到令牌服务的密钥(/opt/evcharge/secrets.json 里没有 token_key)"; exit 1; }
python3 - "$KEY" <<'PY'
import json, sys, urllib.request
o = json.load(urllib.request.urlopen('http://127.0.0.1:8734/token?key=' + sys.argv[1], timeout=5))
d = json.load(open('/opt/evcharge/data/last_token.json'))
print('   相同' if o.get('authorization') == d['authorization'] and o.get('openId') == d['openId'] else '   不同!')
PY
for u in evcharge-mitm token_store evcharge-wechat; do printf '   %-18s %s\n' "$u" "$(systemctl is-active $u)"; done
