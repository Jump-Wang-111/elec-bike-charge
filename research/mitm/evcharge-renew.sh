#!/bin/bash
# 续期: 令牌寿命 30 分钟(实测)。距上次成功触发换令牌不足 MIN_INTERVAL 则跳过, 否则让小程序重新登录一次。
# 拦截响应、验证可用、推送 token_store 由 evcharge-mitm(capture.py) 完成; 本脚本只负责触发和判定结果。
# 由 evcharge-renew.timer 每 5 分钟触发: 失败后 5 分钟即重试, 成功后 20 分钟内不再触发。
# "renewed_ok" 的条件: 换到了可用的令牌, 并且令牌服务确认收到了它(标准见 push_token.py)。
# 换了令牌但推送没有成功时: capture.py 里的推送线程每 30 秒重试一次; 本脚本每次被叫醒也再推一次, 并如实报告结果。
set -u
MIN_INTERVAL=${EV_MIN_INTERVAL:-$((20 * 60))}   # 下面四个环境变量都仅供测试时使用
STATE=${EV_STATE:-/opt/mitm/data/last_token.json}
POKE=${EV_POKE:-/opt/mitm/poke.sh}
PUSH=${EV_PUSH:-"runuser -u mitm -- /usr/bin/python3 /opt/mitm/push_token.py"}   # 以 mitm 用户的身份推(文件属于 mitm)

T0=$(date +%s)
# 读出三项: 距上次换令牌多少秒; 那个令牌可用吗; 推送成功了吗。文件不存在时三项都是 "-"
read -r AGE USABLE PUSHED <<<"$(python3 - "$STATE" <<'EOF'
import json, os, sys, time
p = sys.argv[1]
if not os.path.exists(p):
    print('- - -')
else:
    d = json.load(open(p))
    print(int(time.time() - d['ts'] / 1000),
          'yes' if d.get('probe_code') == '00' else 'no',
          'yes' if d.get('pushed') is True else 'no')
EOF
)"
if [ "$AGE" != "-" ] && [ "$AGE" -lt "$MIN_INTERVAL" ]; then
  if [ "$USABLE" = "yes" ] && [ "$PUSHED" != "yes" ]; then
    # 令牌还在有效期内, 但没有推送成功: 不用重新换令牌, 推一次
    echo "token exchanged ${AGE}s ago but NOT in token store; pushing"
    OUT=$($PUSH 2>&1); RC=$?
    echo "$OUT" | sed 's/^/  push: /'
    if [ $RC -eq 0 ]; then echo "RESULT=pushed_ok (token exchanged ${AGE}s ago)"; exit 0; fi
    echo "RESULT=push_failed"; exit 1
  fi
  echo "skip: last token exchange ${AGE}s ago (< ${MIN_INTERVAL}s)"
  exit 0
fi

OUT=$(bash "$POKE" 2>&1)
echo "$OUT" | sed 's/^/  poke: /'
POKE_RES=$(echo "$OUT" | sed -n 's/^RESULT=//p' | head -1)   # poke.sh 失败时输出的原因码; 成功时为空

JUDGE=$(python3 - "$T0" "${POKE_RES:-ok}" "$STATE" <<'EOF'
import json, os, sys
t0, poke, p = int(sys.argv[1]), sys.argv[2], sys.argv[3]
if not os.path.exists(p):
    print('no_capture_file poke=%s' % poke); sys.exit()
d = json.load(open(p))
if d['ts'] / 1000 < t0:
    print('exchange_not_triggered poke=%s' % poke); sys.exit()   # 没触发换令牌请求; poke 给出原因
if d.get('probe_code') == '00':
    print('usable openId=%s...' % d['openId'][:8])
else:
    print('captured_not_usable code=%s msg=%s' % (d.get('probe_code'), d.get('probe_msg')))
EOF
)
case "$JUDGE" in
  usable*) ;;
  *) echo "RESULT=$JUDGE"; exit 1;;
esac

# 换到了可用的令牌。确认它已经在令牌服务里: 推送线程通常已经推过, 这里再调一次(已经推送过的立刻返回)
PUSH_OUT=$($PUSH 2>&1); RC=$?
echo "$PUSH_OUT" | sed 's/^/  push: /'
if [ $RC -eq 0 ]; then
  echo "RESULT=renewed_ok ${JUDGE#usable }"
  exit 0
fi
# 退出码是 systemd 判断成败的唯一依据: 0=换到了可用令牌, 并且令牌服务确认收到了
echo "RESULT=push_failed ${JUDGE#usable }"
exit 1
