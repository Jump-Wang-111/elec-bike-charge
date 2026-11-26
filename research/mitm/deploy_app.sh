#!/bin/bash
# 部署"App 更新": 给令牌服务(/opt/evcharge/token_store.py)增加 GET /app/latest 和 GET /app/apk, 并装上发布工具 app_release.py。
# 新文件先上传到 /opt/mitm/_staging(patch_token_store_app.py、app_release.py、selftest_token_store.py)。顺序:
#   核对暂存文件 -> 在线上文件的副本上打补丁并跑自检 -> 【不带 --run 到此为止】
#   -> 等安全窗口 -> 装辅助脚本 -> 给正式文件打补丁(自动留备份) -> 重启令牌服务并检查, 不正常就自动回滚
#   -> 验证接口。还没有发布过时: 用一个 2 MB 的假安装包走一遍发布、下载、断点续传, 最后撤掉, 服务器上不留任何发布;
#      已经有发布时: 线上只做只读的核对, 发布工具的检查在临时目录里做(不碰真实的发布)。
# 任何一步失败都停在原地。幂等: 重复执行时补丁脚本报 already patched。
# 脚本里不写密钥: 运行时从服务器上的令牌服务文件里读。
# 用法: bash deploy_app.sh          只核对条件, 不做修改
#       bash deploy_app.sh --run    执行
set -u
STG=/opt/mitm/_staging
LIVE=/opt/evcharge/token_store.py
STATE=/opt/mitm/data/last_token.json
APP=/opt/evcharge/app
FILES="patch_token_store_app.py app_release.py selftest_token_store.py"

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
df -h /opt | sed 's/^/   /'
ls -la /opt/evcharge/ | sed 's/^/   /'
ls "$STG" >/dev/null 2>&1 || stop "暂存目录不存在"
cd "$STG" || stop "进不了暂存目录"
sed -i 's/\r$//' $FILES
python3 -m py_compile $FILES || stop "暂存文件语法检查失败"
rm -rf __pycache__
echo "暂存文件的散列:"; sha256sum $FILES | sed 's/^/   /'
grep -q 'FIXES_FILE' "$LIVE" || stop "线上文件里没有 /fix 接口, 说明前三个补丁没打全: 不修改"
# 自检要用前三个补丁脚本(验证重复执行是幂等的)和维护工具 fixes_tool.py: 它们已经装在 /opt/mitm, 复制一份到暂存目录
for f in patch_token_store.py patch_token_store_gids.py patch_token_store_fixes.py fixes_tool.py; do
  [ -f "/opt/mitm/$f" ] || stop "服务器上缺 /opt/mitm/$f, 自检要用它"
  cp -p "/opt/mitm/$f" "$STG/$f" || stop "复制 $f 失败"
done
if grep -q 'APP_DIR' "$LIVE"; then echo "线上文件已经带有 /app 接口(之前部署过)"; else echo "线上文件还没有 /app 接口"; fi
if [ -f "$APP/release.json" ]; then echo "服务器上已经有发布: $(python3 /opt/mitm/app_release.py show 2>&1 | head -1)"; else echo "服务器上还没有发布过"; fi
echo "最近三天令牌服务看到的来源地址:"
journalctl -u token_store --since '-3 days' --no-pager -o cat 2>/dev/null | grep -oE '^\[[0-9:]+\] [0-9a-f.:]+' | cut -d' ' -f2 | sort | uniq -c | sort -rn | head -6 | sed 's/^/   /'

echo "== 1. 在线上文件的副本上打补丁并跑自检(不碰线上的文件)"
cp "$LIVE" live_copy.py && chmod 600 live_copy.py || stop "复制线上文件失败"
python3 selftest_token_store.py live_copy.py > out_store.txt 2>&1; RC=$?
rm -f live_copy.py
echo "   通过 $(grep -c '^PASS' out_store.txt) 项, 未通过 $(grep -c '^FAIL ' out_store.txt) 项, 最后一行: $(tail -1 out_store.txt)"
grep -E '^FAIL ' out_store.txt | sed 's/^/   /'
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
mkdir -p "$APP/incoming" || stop "建不了 $APP/incoming"
chown root:root "$APP" "$APP/incoming" && chmod 755 "$APP" "$APP/incoming" || stop "设不了 $APP 的属主和权限"

echo "== 4. 给正式文件打补丁"
OUT=$(python3 /opt/mitm/patch_token_store_app.py 2>&1); RC=$?
echo "   $OUT"
[ $RC -eq 0 ] || stop "打补丁失败(线上文件未改动)"
grep -q 'APP_DIR' "$LIVE" || stop "补丁之后线上文件里没有新接口"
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
K="$K" APP="$APP" python3 - <<'PY'
import hashlib, http.client, json, os, shutil, subprocess, sys, tempfile, urllib.error, urllib.request
K, APP = os.environ['K'], os.environ['APP']
TOOL = ['python3', '/opt/mitm/app_release.py']
bad = 0


def check(ok, name, detail=''):
    global bad
    bad += (not ok)
    print(('  ok  ' if ok else '  失败 ') + name, detail)


def call(path):
    """JSON 接口。返回 (状态码, 正文)"""
    req = urllib.request.Request('http://127.0.0.1:8734' + path)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def get(path, headers=None):
    """带响应头的请求。返回 (状态码, 响应头(名字小写), 正文)"""
    c = http.client.HTTPConnection('127.0.0.1', 8734, timeout=30)
    c.request('GET', path, headers=headers or {})
    r = c.getresponse()
    h = {x.lower(): v for x, v in r.getheaders()}
    b = r.read()
    c.close()
    return r.status, h, b


def tool(*args):
    r = subprocess.run(TOOL + list(args), capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip().replace('\n', ' | ')


k = '?key=' + K
c, b = call('/app/latest'); check(c == 403, 'GET /app/latest 无密钥: 403', str(c))
c, b = call('/app/apk?key=wrong'); check(c == 403, 'GET /app/apk 错密钥: 403', str(c))
c, b = call('/app/latest' + k); o = json.loads(b); rel = o.get('release')
check(c == 200 and o.get('ok'), 'GET /app/latest', '%d release=%s' % (c, 'null' if rel is None else '%s (版本号 %s)' % (rel.get('versionName'), rel.get('versionCode'))))
had_release = isinstance(rel, dict)
if had_release:
    c, h, b = get('/app/apk' + k, {'Range': 'bytes=0-99'})
    with open(os.path.join(APP, rel['file']), 'rb') as f:
        first = f.read(100)
    check(c == 206 and b == first and h.get('content-range') == 'bytes 0-99/%d' % rel['size'], '已有发布: 断点续传(前 100 个字节)与文件一致',
          '%d %s' % (c, h.get('content-range')))
    signer = rel['signer']
else:
    c, b = call('/app/apk' + k); check(c == 404 and '还没有发布' in b.decode('utf-8', 'replace'), '还没发布过: GET /app/apk 应答 404', str(c))
    signer = 'ab' * 32

data = os.urandom(2 << 20)
sha = hashlib.sha256(data).hexdigest()
args = ['publish', '--file', 'deploy-test.apk', '--version-code', '999999', '--version-name', 'deploy-test',
        '--size', str(len(data)), '--sha256', sha, '--signer', signer]
if had_release:
    # 有真实的发布时不碰它: 发布工具的检查在临时目录里做
    d = tempfile.mkdtemp(prefix='evcharge_deploy_')
    os.makedirs(d + '/incoming')
    open(d + '/incoming/deploy-test.apk', 'wb').write(data)
    rc, out = tool('--dir', d, *args); check(rc == 0 and '已发布' in out, '发布工具 publish(在临时目录里)', out[:50])
    rc, out = tool('--dir', d, 'show'); check(rc == 0 and 'deploy-test' in out, '发布工具 show(在临时目录里)', out[:50])
    rc, out = tool('--dir', d, 'clear'); check(rc == 0 and '已删除' in out, '发布工具 clear(在临时目录里)', out[:50])
    shutil.rmtree(d, ignore_errors=True)
else:
    open(os.path.join(APP, 'incoming', 'deploy-test.apk'), 'wb').write(data)
    rc, out = tool(*args); check(rc == 0 and '已发布' in out, '发布工具 publish(2 MB 的假安装包)', out[:50])
    c, b = call('/app/latest' + k); r2 = json.loads(b).get('release') or {}
    check(c == 200 and r2.get('sha256') == sha and r2.get('size') == len(data) and r2.get('versionCode') == 999999,
          '发布之后 GET /app/latest', '%s %s 字节' % (r2.get('versionName'), r2.get('size')))
    c, h, b = get('/app/apk' + k)
    check(c == 200 and b == data and h.get('content-length') == str(len(data)) and h.get('accept-ranges') == 'bytes'
          and h.get('content-type', '').startswith('application/vnd.android.package-archive'),
          '整包下载: 与发布的文件逐字节一致', '%d %d 字节 类型=%s' % (c, len(b), h.get('content-type')))
    c, h, b = get('/app/apk' + k, {'Range': 'bytes=1000000-'})
    check(c == 206 and b == data[1000000:] and h.get('content-range') == 'bytes 1000000-%d/%d' % (len(data) - 1, len(data)),
          '断点续传: 从第 1000000 个字节到末尾', '%d %s %d 字节' % (c, h.get('content-range'), len(b)))
    c, h, b = get('/app/apk' + k, {'Range': 'bytes=%d-' % len(data)}); check(c == 416, '断点续传: 起点超出文件, 416', str(c))
    c, h, b = get('/app/apk' + k, {'Range': 'bytes=abc'}); check(c == 200 and b == data, '断点续传: Range 写得不对, 回完整的 200', str(c))
    rc, out = tool('rollback'); check(rc == 1 and '不能回退' in out, '只发布过一版时不能回退', out[:40])
    rc, out = tool('clear'); check(rc == 0 and '已删除' in out, '发布工具 clear: 撤掉测试发布', out[:60])
    c, b = call('/app/latest' + k); check(c == 200 and json.loads(b)['release'] is None, '撤掉之后 release 为 null', str(c))
    check(not [n for n in os.listdir(APP) if n.endswith('.apk')] and not os.path.exists(APP + '/release.json'),
          '目录里没有留下安装包和版本信息', str(sorted(os.listdir(APP))))

c, b = call('/fixes' + k); check(c == 200 and json.loads(b).get('ok'), 'GET /fixes 照常', str(c))
c, b = call('/devices' + k + '&gids=FFFF000102078890'); check(c == 200 and 'FFFF000102078890' in json.loads(b).get('devices', {}), 'GET /devices 照常', str(c))
c, b = call('/ping'); check(c == 200, 'GET /ping', str(c))
sys.exit(1 if bad else 0)
PY
[ $? -eq 0 ] || stop "接口验证有没有通过的项(见上)"
echo "-- 新文件:"; stat -c '   %U:%G %a %s 字节 %n' /opt/mitm/app_release.py /opt/mitm/patch_token_store_app.py "$LIVE" 2>&1
echo "-- $APP:"; ls -la "$APP" "$APP/incoming" 2>&1 | sed 's/^/   /'
echo "-- 旧接口:"; for u in evcharge-mitm token_store evcharge-wechat evcharge-renew.timer evcharge-devices.timer; do printf '   %-22s %s\n' "$u" "$(systemctl is-active $u)"; done
echo "部署完成 $(date -u +%T)"
echo "回滚(挑两次换令牌之间做):"
echo "  cp -p $BAK $LIVE && systemctl restart token_store && sleep 2 && curl -sf http://127.0.0.1:8734/ping"
echo "回滚之后 $APP 可以整个删掉"
rm -rf "$STG"
