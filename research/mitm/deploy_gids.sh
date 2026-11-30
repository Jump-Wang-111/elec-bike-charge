#!/bin/bash
# 部署"按设备编号取坐标": 给令牌服务的 GET /devices 增加 gids 过滤; 同时更新位置表拉取脚本(每页请求前重读令牌)。
# 新文件先上传到 /opt/mitm/_staging。顺序:
#   服务器上跑两个自检 -> 在线上文件的副本上打补丁并跑自检 -> 把暂存文件换进 /opt/mitm
#   -> 正式文件打补丁 -> 重启令牌服务并检查, 不正常就自动回滚 -> 验证接口
# 任何一步失败都停在原地, 线上文件不受影响。幂等: 重复执行时补丁脚本报 already patched。
set -u
K=$(sed -n 's/^ACCESS_KEY = "\([0-9a-f]*\)".*/\1/p' /opt/evcharge/token_store.py)   # 运行时读, 不写死
[ -n "$K" ] || { echo "读不到令牌服务的密钥(/opt/evcharge/token_store.py 里没有 ACCESS_KEY)"; exit 1; }
S=/opt/mitm/_staging
FILES="fetch_devices.py patch_token_store.py patch_token_store_gids.py selftest_token_store.py selftest_fetch_devices.py"

healthy() {   # 令牌服务能用 = 能应答 ping, 且令牌接口返回 ok
  curl -sf --max-time 3 http://127.0.0.1:8734/ping >/dev/null 2>&1 \
    && curl -sf --max-time 3 "http://127.0.0.1:8734/token?key=$K" 2>/dev/null | grep -q '"ok": true'
}
stop() { echo "STOP: $1"; rm -rf "$S"; exit 1; }

echo "=== 0. 部署前"
echo "token_store: $(systemctl is-active token_store)  健康=$(healthy && echo yes || echo NO)"
ls "$S" >/dev/null 2>&1 || stop "暂存目录不存在"
cd "$S"
sed -i 's/\r$//' $FILES
python3 -m py_compile $FILES || stop "暂存文件语法检查失败"
rm -rf __pycache__
echo "暂存文件: $(echo $FILES | wc -w) 个, 语法检查通过"

echo "=== 1. 位置表拉取脚本的回归(模拟平台, 不联网, 约 15 秒)"
python3 selftest_fetch_devices.py fetch_devices.py > out_fetch.txt 2>&1; RC=$?
grep -E "^FAIL" out_fetch.txt; tail -1 out_fetch.txt
[ "$RC" = 0 ] || stop "拉取脚本的回归没有通过"

echo "=== 2. 在线上文件的副本上打补丁并跑自检"
cp /opt/evcharge/token_store.py live_copy.py
python3 selftest_token_store.py live_copy.py > out_store.txt 2>&1; RC=$?
grep -E "^FAIL|打上|已打过|新增行数|FAILED_CASES" out_store.txt
[ "$RC" = 0 ] || stop "令牌服务的自检没有通过"

echo "=== 3. 把暂存文件换进 /opt/mitm"
for f in $FILES; do install -m 644 "$f" "/opt/mitm/$f" || stop "安装 $f 失败"; done
rm -rf "$S"
rm -rf /opt/mitm/__pycache__
echo "已安装: $(ls -la /opt/mitm/fetch_devices.py | awk '{print $1, $3, $5" 字节"}')"

echo "=== 4. 给正式文件打补丁"
python3 /opt/mitm/patch_token_store_gids.py || stop "打补丁失败(线上文件未改动)"
BAK=$(ls -t /opt/evcharge/token_store.py.bak-* | head -1)
echo "回滚用的备份: $BAK"

echo "=== 5. 重启令牌服务并检查"
# 重启会让服务中断约 1 秒。如果正好有新令牌在这时推送, 推送会失败, 仓库里留着已作废的旧令牌。
# 换令牌时 evcharge-renew.service 处于运行状态, 所以等它结束再重启(它每 5 分钟运行一次, 每次不到 1 分钟)。
for i in $(seq 1 90); do [ "$(systemctl is-active evcharge-renew.service)" != active ] && break; sleep 1; done
if [ "$(systemctl is-active evcharge-renew.service)" = active ]; then
  cp "$BAK" /opt/evcharge/token_store.py      # 文件恢复成运行中的那个版本, 保持一致; 不需要重启
  stop "续期服务一直在运行, 没有重启。已把文件恢复为备份, 线上仍是旧版本"
fi
systemctl restart token_store
OK=no
for i in $(seq 1 30); do sleep 0.5; if healthy; then OK=yes; break; fi; done
if [ "$OK" != yes ]; then
  echo "重启后服务不正常。恢复备份并再次重启"
  cp "$BAK" /opt/evcharge/token_store.py
  systemctl restart token_store; sleep 3
  echo "回滚后: token_store=$(systemctl is-active token_store) 健康=$(healthy && echo yes || echo NO)"
  stop "已回滚。新版本启动后不正常, 需要排查"
fi
echo "token_store: $(systemctl is-active token_store)  健康=yes"

echo "=== 6. 验证接口"
python3 - <<'EOF'
import json, urllib.error, urllib.request
import re
K = re.search(r'^ACCESS_KEY = "([^"]+)"', open('/opt/evcharge/token_store.py').read(), re.M).group(1)
B = 'http://127.0.0.1:8734'
def get(p):
    return urllib.request.urlopen(B + p, timeout=15).read()
raw = open('/opt/mitm/data/devices.json', 'rb').read()
whole = get('/devices?key=' + K)
full = json.loads(whole)
print('整张表: %d 台, %d 字节, 与文件逐字节一致=%s' % (full['count'], len(whole), whole == raw))
want = ['FFFF000102108484', 'FFFF000102075629', 'FFFF000102079310', 'FFFF000102078890']
body = get('/devices?key=' + K + '&gids=' + ','.join(want))
part = json.loads(body)
print('按编号: 请求 %d 个, 返回 %d 个, %d 字节, count=%d, fetchedAt 与整张表相同=%s' % (
    len(want), len(part['devices']), len(body), part['count'], part['fetchedAt'] == full['fetchedAt']))
for g in want:
    e = part['devices'].get(g)
    print('   ', g, (e['name'] + '  与整张表一致=%s' % (e == full['devices'].get(g))) if e else '不在表里')
try:
    get('/devices?key=wrong&gids=' + want[0]); print('错密钥: 200 (不应该)')
except urllib.error.HTTPError as e:
    print('错密钥: HTTP', e.code)
EOF
echo DONE
