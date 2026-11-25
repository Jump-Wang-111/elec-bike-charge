#!/bin/bash
# 部署"现场记录的桩位置": 给令牌服务(/opt/evcharge/token_store.py)增加 POST /fix 和 GET /fixes, 并装上维护工具。
# 新文件先上传到 /opt/mitm/_staging(patch_token_store_fixes.py、fixes_tool.py、selftest_token_store.py)。顺序:
#   核对暂存文件 -> 在线上文件的副本上打补丁并跑自检 -> 【不带 --run 到此为止】
#   -> 等安全窗口 -> 装辅助脚本 -> 给正式文件打补丁(自动留备份) -> 重启令牌服务并检查, 不正常就自动回滚
#   -> 验证接口(含用一台不存在的桩做上传、分组、删除)。
# 任何一步失败都停在原地。幂等: 重复执行时补丁脚本报 already patched。
# 脚本里不写密钥: 运行时从服务器上的令牌服务文件里读。
# 用法: bash deploy_fixes.sh          只核对条件, 不做修改
#       bash deploy_fixes.sh --run    执行
set -u
STG=/opt/mitm/_staging
LIVE=/opt/evcharge/token_store.py
STATE=/opt/mitm/data/last_token.json
FILES="patch_token_store_fixes.py fixes_tool.py selftest_token_store.py"
TEST_GID=FFFF000000000000          # 验证用的桩编号: 不是任何一台真实的桩

age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$STATE'))['ts']/1000))"; }
# 令牌服务能用 = 能应答 ping, 且令牌接口返回 ok
healthy() {
  curl -sf --max-time 3 http://127.0.0.1:8734/ping >/dev/null 2>&1 \
    && curl -sf --max-time 3 "http://127.0.0.1:8734/token?key=$K" 2>/dev/null | grep -q '"ok": true'
}
# 安全窗口: 续期服务、位置表拉取都没在运行, 上一次换令牌在 60~780 秒之前。
# 重启会让服务中断约 1 秒, 正好这时推送新令牌会失败, 仓库里就留着一个已经作废的旧令牌(要等下一次续期才换过来)
in_window() {
  [ "$(systemctl is-active evcharge-renew)" != "active" ] && [ "$(systemctl is-active evcharge-devices)" != "active" ] \
    && [ "$(age)" -ge 60 ] && [ "$(age)" -le 780 ]
}
stop() { echo "STOP: $1"; rm -rf "$STG"; exit 1; }

K=$(sed -n 's/^ACCESS_KEY = "\([0-9a-f]*\)".*/\1/p' "$LIVE")
[ "${#K}" -ge 16 ] || stop "读不到令牌服务文件里的密钥"

echo "== 0. 部署前 $(date -u +%T)"
echo "token_store: $(systemctl is-active token_store)  健康=$(healthy && echo yes || echo NO)"
systemctl show token_store -p User -p Group -p ExecStart --no-pager | cut -c1-120
ls -la /opt/evcharge/ | sed 's/^/   /'
ls "$STG" >/dev/null 2>&1 || stop "暂存目录不存在"
cd "$STG" || stop "进不了暂存目录"
sed -i 's/\r$//' $FILES
python3 -m py_compile $FILES || stop "暂存文件语法检查失败"
rm -rf __pycache__
echo "暂存文件的散列:"; sha256sum $FILES | sed 's/^/   /'
grep -q 'def _query' "$LIVE" || stop "线上文件里没有 /devices 的按编号过滤, 说明前两个补丁没打全: 不修改"
# 自检要用前两个补丁脚本(验证重复执行是幂等的): 它们已经装在 /opt/mitm, 复制一份到暂存目录
for f in patch_token_store.py patch_token_store_gids.py; do
  [ -f "/opt/mitm/$f" ] || stop "服务器上缺 /opt/mitm/$f, 自检要用它"
  cp -p "/opt/mitm/$f" "$STG/$f" || stop "复制 $f 失败"
done
if grep -q 'FIXES_FILE' "$LIVE"; then echo "线上文件已经带有 /fix 接口(之前部署过)"; else echo "线上文件还没有 /fix 接口"; fi
echo "最近三天令牌服务看到的来源地址(用来判断机房的网关有没有保留各人的地址):"
journalctl -u token_store --since '-3 days' --no-pager -o cat 2>/dev/null | grep -oE '^\[[0-9:]+\] [0-9a-f.:]+' | cut -d' ' -f2 | sort | uniq -c | sort -rn | head -6 | sed 's/^/   /'

echo "== 1. 在线上文件的副本上打补丁并跑自检(不碰线上的文件)"
cp "$LIVE" live_copy.py && chmod 600 live_copy.py || stop "复制线上文件失败"
python3 selftest_token_store.py live_copy.py > out_store.txt 2>&1; RC=$?
rm -f live_copy.py
echo "   通过 $(grep -c '^PASS' out_store.txt) 项, 未通过 $(grep -c '^FAIL' out_store.txt) 项, 最后一行: $(tail -1 out_store.txt)"
grep -E '^FAIL' out_store.txt | sed 's/^/   /'
[ "$RC" = 0 ] || stop "令牌服务的自检没有通过"

if [ "${1:-}" != "--run" ]; then
  echo "== 只核对了条件, 没有做修改。$(date -u +%T) 安全窗口: $(in_window && echo 在 || echo 不在)(上次换令牌 $(age) 秒前)"
  exit 0
fi

echo "== 2. 等安全窗口"
for i in $(seq 1 60); do
  if in_window; then break; fi
  echo "  $(date -u +%T) 上次换令牌 $(age) 秒前, renew=$(systemctl is-active evcharge-renew) devices=$(systemctl is-active evcharge-devices); 等 15 秒"
  sleep 15
done
in_window || stop "15 分钟内没有等到安全窗口, 线上的文件没有动"
echo "   $(date -u +%T) 进入安全窗口, 上次换令牌 $(age) 秒前"

echo "== 3. 装辅助脚本"
for f in $FILES; do install -o root -g root -m 644 "$f" "/opt/mitm/$f" || stop "安装 $f 失败"; done
rm -rf /opt/mitm/__pycache__

echo "== 4. 给正式文件打补丁"
OUT=$(python3 /opt/mitm/patch_token_store_fixes.py 2>&1); RC=$?
echo "   $OUT"
[ $RC -eq 0 ] || stop "打补丁失败(线上文件未改动)"
grep -q 'FIXES_FILE' "$LIVE" || stop "补丁之后线上文件里没有新接口"
BAK=$(ls "$LIVE".bak-* | sort | tail -1)
echo "   回滚用的备份: $BAK"

echo "== 5. 重启令牌服务并检查"
in_window || { cp -p "$BAK" "$LIVE"; stop "换入之后安全窗口已经过了。已把文件恢复为备份, 没有重启, 线上仍是旧版本"; }
systemctl restart token_store
OK=no
for i in $(seq 1 30); do sleep 0.5; if healthy; then OK=yes; break; fi; done
if [ "$OK" != yes ]; then
  echo "重启之后服务不正常。恢复备份并再次重启"
  cp -p "$BAK" "$LIVE"
  systemctl restart token_store; sleep 3
  echo "回滚后: token_store=$(systemctl is-active token_store) 健康=$(healthy && echo yes || echo NO)"
  stop "已回滚。新版本启动之后不正常, 需要排查"
fi
echo "token_store: $(systemctl is-active token_store)  健康=yes"

echo "== 6. 验证接口(服务器本机)"
K="$K" python3 - <<'PY'
import json, os, subprocess, sys, urllib.error, urllib.request
K, G = os.environ['K'], 'FFFF000000000000'
B = 'http://127.0.0.1:8734'


def call(method, path, body=None):
    req = urllib.request.Request(B + path, data=body, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def post(o):
    c, b = call('POST', '/fix?key=' + K, json.dumps(o, ensure_ascii=False).encode())
    return c, json.loads(b)


bad = 0


def check(ok, name, detail=''):
    global bad
    bad += (not ok)
    print(('  ok  ' if ok else '  失败 ') + name, detail)


c, b = call('GET', '/fixes?key=' + K); o = json.loads(b)
check(c == 200 and o.get('ok') and isinstance(o.get('fixes'), dict), 'GET /fixes', '%d 台有记录, %d 字节' % (len(o.get('fixes', {})), len(b)))
c, b = call('GET', '/fixes'); check(c == 403, 'GET /fixes 无密钥', str(c))
c, b = call('GET', '/fixes?key=wrong'); check(c == 403, 'GET /fixes 错密钥', str(c))
c, b = call('POST', '/fix?key=wrong', b'{}'); check(c == 403, 'POST /fix 错密钥', str(c))
c, o = post({'gid': G, 'lat': 40.0, 'lng': 116.3192, 'acc': 5, 'name': ''}); check(c == 400 and '学校范围' in o.get('msg', ''), '位置不在学校范围: 400', o.get('msg', ''))
c, o = post({'gid': G, 'lat': 39.9571, 'lng': 116.3192, 'acc': 80, 'name': ''}); check(c == 400 and '精度' in o.get('msg', ''), '精度 80 米: 400', o.get('msg', ''))
c, o = post({'gid': G, 'lat': 39.9571, 'lng': 116.3192, 'acc': 5, 'name': '一二三四五六七八九十十一十二十三'}); check(c == 400 and '名字' in o.get('msg', ''), '名字 13 个字: 400', o.get('msg', ''))
c, o = post({'gid': G, 'lat': 39.95710, 'lng': 116.31920, 'acc': 5, 'name': '测试甲'}); check(c == 200 and o.get('n') == 1, '第 1 条测试记录', 'n=%s' % o.get('n'))
c, o = post({'gid': G, 'lat': 39.95705, 'lng': 116.31925, 'acc': 6, 'name': '测试乙'}); check(c == 200 and o.get('n') == 2 and o.get('names') == ['测试甲', '测试乙'], '第 2 条(相邻)', 'n=%s 名字=%s' % (o.get('n'), o.get('names')))
c, o = post({'gid': G, 'lat': 39.95440, 'lng': 116.31920, 'acc': 6, 'name': '测试丙'}); check(c == 200 and o.get('n') == 2 and o.get('second') == 1 and 290 <= o.get('farM', 0) <= 315, '第 3 条(300 米外, 不采用)', 'n=%s 第二多=%s 最远=%s' % (o.get('n'), o.get('second'), o.get('farM')))
c, b = call('GET', '/fixes?key=' + K); o = json.loads(b)['fixes'].get(G, {})
check(o.get('n') == 2 and o.get('names') == ['测试甲', '测试乙'], 'GET /fixes 里有这台的分组结果', '')
for _ in range(3):
    r = subprocess.run(['python3', '/opt/mitm/fixes_tool.py', 'drop', G, '0'], capture_output=True)
    if r.returncode != 0:
        break
check(r.returncode == 0 and '已删除' in r.stdout.decode(), '维护工具 drop 三次', r.stdout.decode().strip()[-40:])
r = subprocess.run(['python3', '/opt/mitm/fixes_tool.py', 'list', G], capture_output=True)
check(r.returncode == 1 and '没有' in r.stdout.decode(), '维护工具 list: 测试记录已经没有了', r.stdout.decode().strip())
c, b = call('GET', '/fixes?key=' + K)
check(json.loads(b)['fixes'].get(G) is None, 'GET /fixes: 测试记录已经没有了', '')
c, b = call('GET', '/devices?key=' + K + '&gids=FFFF000102078890')
check(c == 200 and 'FFFF000102078890' in json.loads(b).get('devices', {}), '原有的 GET /devices 照常', str(c))
c, b = call('GET', '/ping'); check(c == 200, 'GET /ping', str(c))
sys.exit(1 if bad else 0)
PY
[ $? -eq 0 ] || stop "接口验证有没有通过的项(见上)"
echo "-- 新文件:"; stat -c '   %U:%G %a %s 字节 %n' /opt/evcharge/fixes.json /opt/evcharge/fixes.lock /opt/mitm/fixes_tool.py /opt/mitm/patch_token_store_fixes.py 2>&1
echo "-- 临时文件不应当还在:"; ls /opt/evcharge/fixes.json.tmp 2>&1 | sed 's/^/   /'
echo "-- 旧接口:"; for u in evcharge-mitm token_store evcharge-wechat evcharge-renew.timer evcharge-devices.timer; do printf '   %-22s %s\n' "$u" "$(systemctl is-active $u)"; done
echo "部署完成 $(date -u +%T)"
echo "回滚(挑两次换令牌之间做):"
echo "  cp -p $BAK $LIVE && systemctl restart token_store && sleep 2 && curl -sf http://127.0.0.1:8734/ping"
echo "回滚之后 /opt/evcharge/fixes.json 可以留着, 也可以删掉"
rm -rf "$STG"
