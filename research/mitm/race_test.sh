#!/bin/bash
# 受控复现(验证拉取脚本的修复, 2026-11-24): 位置表拉取进行到一半时, 强制让小程序换一次令牌
# (旧令牌随即被平台作废), 拉取应当仍然完成并写出完整的表。
# 修复之前(2026-11-23 16:05 UTC 的真实故障): 换令牌完成后紧接着发出的那一页带着旧令牌, 返回 code=02, 整次失败。
# 代价: 触发一次额外的换令牌(与定时器每 20 分钟做的是同一件事), 向平台发 4-5 次分页请求, 约 1.5 分钟。
# 用法: research/mitm/vps.py sh research/mitm/race_test.sh           只判断当前是否在安全时间窗口内, 不执行任何操作
#       research/mitm/vps.py sh research/mitm/race_test.sh --run    执行
set -u
[ -f /opt/mitm/renew.py ] || { echo "找不到 /opt/mitm/renew.py"; exit 1; }

last_start() {   # 续期服务上一次被触发是多久之前(秒)
  local t
  t=$(journalctl -u evcharge-renew.service --since "-20min" --no-pager -o short-unix 2>/dev/null \
      | grep -F "Starting evcharge token renewal" | tail -1 | cut -d' ' -f1 | cut -d. -f1)
  [ -n "$t" ] && echo $(( $(date +%s) - t ))
}
# 续期定时器每 20 分钟触发一次。上一次触发之后 40~170 秒处是安全窗口: 上一次运行肯定已经结束(一次运行约 30 秒),
# 离下一次触发还有 17 分钟以上, 足够完成一次强制换令牌, 不会撞上定时器触发的界面操作
in_window() { [ "$1" -ge 40 ] && [ "$1" -le 170 ]; }
for i in $(seq 1 42); do      # 最多等 21 分钟(跨过一次定时触发)
  A=$(last_start)
  [ -n "$A" ] || { echo "读不到续期服务的触发记录, 放弃"; exit 1; }
  in_window "$A" && break
  if [ "$A" -lt 40 ]; then W=$((41 - A)); else W=30; fi
  echo "距上次触发 ${A}s, 不在安全窗口(40~170s)内, 等 ${W}s"
  sleep "$W"
done
A=$(last_start)
in_window "$A" || { echo "没能等到安全窗口(距上次触发 ${A}s), 放弃"; exit 1; }
echo "距续期定时器上次触发 ${A}s, 在安全窗口(40~170s)内"
# 不带 --run 一律只判断不执行: 参数没传到时也绝不会误触发
[ "${1:-}" = "--run" ] || { echo "(未带 --run: 只判断, 不执行。收到的参数: ${*:-无})"; exit 0; }

T0=$(date -u '+%Y-%m-%d %H:%M:%S')
echo "开始: $T0 UTC。之前的表取于 $(python3 -c "import json,time; print(time.strftime('%H:%M:%S', time.gmtime(json.load(open('/opt/mitm/data/devices.json'))['fetchedAt']/1000)))")"
systemctl start --no-block evcharge-devices.service
echo "已启动拉取。12 秒后强制换令牌"
sleep 12
T1=$(date -u '+%Y-%m-%d %H:%M:%S')
systemctl start --no-block evcharge-renew.service        # 续期控制器每一次运行都换令牌; 输出在 journal 里
for i in $(seq 1 90); do
  sleep 2
  st=$(systemctl is-active evcharge-devices.service)
  [ "$st" != activating ] && [ "$st" != active ] && break
done
for i in $(seq 1 90); do
  st=$(systemctl is-active evcharge-renew.service)
  [ "$st" != activating ] && [ "$st" != active ] && break
  sleep 2
done
echo "拉取结束, 服务状态: $(systemctl is-active evcharge-devices.service); 强制换令牌的服务状态: $(systemctl is-active evcharge-renew.service)"
echo "--- 拉取日志"
journalctl -u evcharge-devices --since "$T0" --no-pager -o short-iso | grep -v "systemd\[1\]" | cut -c12-230
echo "--- 强制换令牌的结果"
journalctl -u evcharge-renew --since "$T1" --no-pager -o cat | grep -E '^  结果:|^RESULT='
echo "--- 令牌服务是否收到推送"
journalctl -u token_store --since "$T0" --no-pager -o short-iso | grep "update" | tail -3 | cut -c12-120
echo "--- 之后的表"
python3 -c "import json,time; d=json.load(open('/opt/mitm/data/devices.json')); print(d['count'], '台, 取于', time.strftime('%H:%M:%S', time.gmtime(d['fetchedAt']/1000)), 'UTC')"
