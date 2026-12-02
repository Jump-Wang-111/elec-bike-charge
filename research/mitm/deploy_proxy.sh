#!/bin/bash
# 部署"App 经由令牌服务查询平台"的补丁, 分步部署(2026-11-30):
#   keepalive  给令牌服务(/opt/evcharge/token_store.py)打开保持连接(patch_token_store_keepalive.py)
#   nodelay    关掉 Nagle(patch_token_store_nodelay.py, 只加一行): 保持连接上线后公网实测, 每个应答的正文要等 75 毫秒才发得出
#   proxy      增加代理接口 POST /platform/<接口名> 和 GET /platform/stats(patch_token_store_proxy.py)
#   piles      增加"全校充电桩的名单"接口 GET /piles(2026-12-02, patch_token_store_piles.py + 辅助文件 piles_rules.py):
#              名单改为在服务器上维护, 文件用 publish_piles.py 发布, 可以在这一步之前或之后发
#   byid       概况补查 + 扫码接口接受插口码(2026-12-02, patch_token_store_byid.py): 名单上有、附近查询没有返回的设备按编号逐台查并进概况;
#              扫码查设备的 qrCodeType 也接受 channel。要在 piles 之后装, 名单文件要先发布
#   logmask    修日志脱敏的缺陷(2026-12-02, patch_token_store_logmask.py, 只加两行): 密钥不在第一个参数位置时也打码
# 分步的原因: 保持连接能不能穿过公网网关, 事先没有实测过。先只装保持连接, 从外面实测通过之后再装后面的;
# 某一步实测不通过就只回退那一步(回退命令在部署结束时会打印)。
# 新文件先上传到 /opt/mitm/_staging: 这一步的补丁脚本和 selftest_token_store.py(piles 这一步还有 piles_rules.py)。顺序:
#   核对暂存文件 -> 在线上文件的副本上打补丁并跑自检 -> 【不带 --run 到此为止】
#   -> 等安全窗口 -> 装辅助脚本 -> 给正式文件打补丁(自动留备份) -> 重启令牌服务并检查, 不正常就自动回滚
#   -> 在服务器本机验证接口。任何一步失败都停在原地。幂等: 线上已经有这一步的内容时不做修改。
# 脚本里不写密钥: 运行时从服务器上的令牌服务文件里读, 只放进环境变量传给验证程序, 不打印。
# 用法: bash deploy_proxy.sh keepalive           只核对条件, 不做修改
#       bash deploy_proxy.sh <步骤> --verify     这一步已经装好, 只在服务器本机再验证一遍
#       bash deploy_proxy.sh keepalive --run     执行
#       bash deploy_proxy.sh nodelay|proxy|piles|byid|logmask 后面几步, 同上
set -u
MODE="${1:-}"
STG=/opt/mitm/_staging
LIVE=/opt/evcharge/token_store.py
STATE=/opt/mitm/data/last_token.json
PILES_LIVE=/opt/evcharge/school_piles.json
case "$MODE" in
  keepalive) PATCH=patch_token_store_keepalive.py; MARK='protocol_version = "HTTP/1.1"'; EXTRA=""; SELFTEST_ARGS="--without-proxy" ;;
  nodelay)   PATCH=patch_token_store_nodelay.py;   MARK='disable_nagle_algorithm = True'; EXTRA=" patch_token_store_keepalive.py"; SELFTEST_ARGS="--without-proxy" ;;
  proxy)     PATCH=patch_token_store_proxy.py;     MARK='_proxy_handle'; EXTRA=" patch_token_store_keepalive.py patch_token_store_nodelay.py"; SELFTEST_ARGS="" ;;
  piles)     PATCH=patch_token_store_piles.py;     MARK='PILES_FILE'; EXTRA=" patch_token_store_keepalive.py patch_token_store_nodelay.py patch_token_store_proxy.py"; SELFTEST_ARGS="" ;;
  byid)      PATCH=patch_token_store_byid.py;       MARK='BYID_MAX'; EXTRA=" patch_token_store_keepalive.py patch_token_store_nodelay.py patch_token_store_proxy.py patch_token_store_piles.py"; SELFTEST_ARGS="" ;;
  logmask)   PATCH=patch_token_store_logmask.py;    MARK='([?&]key=)'; EXTRA=" patch_token_store_keepalive.py patch_token_store_nodelay.py patch_token_store_proxy.py patch_token_store_piles.py patch_token_store_byid.py"; SELFTEST_ARGS="" ;;
  *) echo "用法: bash deploy_proxy.sh keepalive|nodelay|proxy|piles|byid|logmask [--run]"; exit 1 ;;
esac
FILES="$PATCH selftest_token_store.py"
[ "$MODE" = piles ] && FILES="$FILES piles_rules.py"      # 名单的规则文件: 自检要用, 也装到 /opt/mitm(byid 这一步时它已经装在 /opt/mitm, 下面会复制到暂存目录)

age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$STATE'))['ts']/1000))"; }
# 令牌服务能用 = 能应答 ping, 且令牌接口返回 ok
healthy() {
  curl -sf --max-time 3 http://127.0.0.1:8734/ping >/dev/null 2>&1 \
    && curl -sf --max-time 3 "http://127.0.0.1:8734/token?key=$K" 2>/dev/null | grep -q '"ok": true'
}
# 一次性服务运行中时 is-active 报的是 activating, 不只是 active
busy() { s=$(systemctl is-active "$1" 2>/dev/null); [ "$s" = active ] || [ "$s" = activating ]; }
# 安全窗口: 续期服务、位置表拉取都没在运行, 上一次换令牌在 60~780 秒之前。
# 重启会让服务中断约 1 秒, 正好这时推送新令牌会失败, 仓库里就留着一个已经作废的旧令牌(要等下一次续期才换过来)
in_window() { ! busy evcharge-renew && ! busy evcharge-devices && [ "$(age)" -ge 60 ] && [ "$(age)" -le 780 ]; }
# 停下来。暂存目录保留: 里面的 out_store.txt 是自检的输出, 要看
stop() { echo "STOP: $1"; exit 1; }

K=$(sed -n 's/^ACCESS_KEY = "\([0-9a-f]*\)".*/\1/p' "$LIVE")
[ "${#K}" -ge 16 ] || stop "读不到令牌服务文件里的密钥"

# 在服务器本机验证这一步装的内容。代理接口的计数按前后差值核对, 所以重复验证也不会误报
verify() {
RULES_SHA=""
[ "$MODE" = piles ] && [ -f "$STG/piles_rules.py" ] && RULES_SHA=$(sha256sum "$STG/piles_rules.py" | cut -d' ' -f1)
MODE="$MODE" K="$K" PILES_LIVE="$PILES_LIVE" RULES_SHA="$RULES_SHA" python3 -I - <<'PY'
import hashlib
import http.client, json, os, socket, sys, time, urllib.error, urllib.parse, urllib.request
K, MODE = os.environ['K'], os.environ['MODE']
BASE = os.environ.get('EV_VERIFY_BASE', 'http://127.0.0.1:8734')     # 部署时就是服务器本机; 本机演练时指向本机的测试服务
QR_C = os.environ.get('EV_VERIFY_QR_C', '0000000000054473')          # 验证用的插口码(第二食堂 2 号插口)
PILES_LIVE = os.environ['PILES_LIVE']
bad = 0


def check(ok, name, detail=''):
    global bad
    bad += (not ok)
    print(('  ok  ' if ok else '  失败 ') + name, detail)


DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))    # 一律直连, 不看代理设置


def call(path, method='GET', body=None):
    """返回 (状态码, 正文)"""
    req = urllib.request.Request(BASE + path, data=body, method=method)
    try:
        with DIRECT.open(req, timeout=15) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def post(path, **fields):
    return call(path, 'POST', urllib.parse.urlencode(fields).encode())


def withkey(path):
    """给一个可能已经带参数的路径加上密钥, 密钥放在第一个参数的位置(日志脱敏对这种情况最可靠)"""
    return path.replace('?', '?key=' + K + '&', 1) if '?' in path else path + '?key=' + K


k = '?key=' + K
if MODE in ('keepalive', 'nodelay'):
    c = http.client.HTTPConnection('127.0.0.1', 8734, timeout=10)
    socks, rows = [], []
    for path in ('/ping', '/token' + k, '/devices' + k):
        c.request('GET', path); r = c.getresponse(); b = r.read()
        socks.append(c.sock); rows.append((r.status, r.version, r.getheader('Content-Length'), r.getheader('Connection'), len(b)))
    c.close()
    check([x[0] for x in rows] == [200, 200, 200], '同一条连接上连发 3 个请求: 都是 200', str(rows))
    check(all(x[1] == 11 and x[3] is None and int(x[2]) == x[4] for x in rows),
          '每个应答都是 HTTP/1.1、带 Content-Length、没有要求关闭连接', str(rows))
    check(socks[0] is not None and len(set(map(id, socks))) == 1, '3 个请求用的是同一条连接(没有重新建连接)', '')
    s = socket.create_connection(('127.0.0.1', 8734), timeout=5)
    s.sendall(b'GET /ping HTTP/1.0\r\n\r\n')
    data = b''
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
    s.close()
    check(data.startswith(b'HTTP/1.1 200') and data.endswith(b'}'), 'HTTP/1.0 的客户端(现在的 App): 照常得到应答, 应答后连接被关掉', data[:24])
    c_, b = call('/fixes' + k); check(c_ == 200 and json.loads(b).get('ok'), 'GET /fixes 照常', str(c_))
    c_, b = call('/app/latest' + k); check(c_ == 200 and json.loads(b).get('ok'), 'GET /app/latest 照常', str(c_))
elif MODE == 'proxy':
    # 三个接口各用学校名单里真实的编号问一次平台(5 号教学楼的 1、2、3 号机)。
    # 计数从验证之前的值算起: 没出过的错在计数里没有这个键, 按 0 算
    before = json.loads(call('/platform/stats' + k)[1]).get('stats', {})
    had = lambda name: before.get(name, 0)
    n = {'chargingBike.do': 0, 'getNearDevice.do': 0, 'getChargingBikeByQrCode.do': 0}     # 这次验证各发了几次
    G1, G2, G3 = 'FFFF000102116557', 'FFFF000102116752', 'FFFF000102116008'
    c_, b = post('/platform/chargingBike.do', operatorId='100664', GID=G1); check(c_ == 403, 'POST /platform/chargingBike.do 没带密钥: 403', str(c_))
    c_, b = call('/platform/stats'); check(c_ == 403, 'GET /platform/stats 没带密钥: 403', str(c_))
    c_, b = post('/platform/nope.do?key=' + K, a=1); check(c_ == 404, '没有开放的接口: 404', str(c_))
    c_, b = post('/platform/chargingBike.do?key=' + K, operatorId='100664', GID=G1.lower()); n['chargingBike.do'] += 1; o = json.loads(b)
    check(c_ == 200 and o.get('ok') and o['platform'].get('code') == '00' and o['platform'].get('data'),
          '单桩实时状态: 平台回了 00 和数据', '%d %s %s' % (c_, o.get('platform', {}).get('code'), str(o.get('platform', {}).get('data'))[:70]))
    check(o.get('cached') is None and isinstance(o.get('tokenAge'), int), '单桩实时状态: 应答里有 tokenAge, cached 是空的', str((o.get('tokenAge'), o.get('cached'))))
    # 概况: 10 秒内刚有人问过的话这一次用的是缓存, 先等缓存过期再问, 下面才能看到"这一次是向平台问的"
    c_, b = post('/platform/getNearDevice.do?key=' + K, gids=','.join((G1, G2, G3))); n['getNearDevice.do'] += 1; o = json.loads(b)
    waited = ''
    if c_ == 200 and o.get('cached'):
        time.sleep(10.5); waited = '(先等了 10.5 秒让缓存过期)'
        c_, b = post('/platform/getNearDevice.do?key=' + K, gids=','.join((G1, G2, G3))); n['getNearDevice.do'] += 1; o = json.loads(b)
    got = [e.get('GID') for e in o.get('platform', {}).get('data', {}).get('deviceList', [])]
    check(c_ == 200 and o.get('ok') and o['platform'].get('code') == '00' and sorted(got) == sorted((G1, G2, G3)),
          '全校页概况: 平台回了 00, 只返回问的 3 台', '%d %s' % (c_, got))
    check(c_ == 200 and o.get('cached') == 0.0, '全校页概况: 这一次是向平台问的(cached 是 0)' + waited, str(o.get('cached')))
    c_, b = post('/platform/getNearDevice.do?key=' + K, gids=G1); n['getNearDevice.do'] += 1; o = json.loads(b)
    check(c_ == 200 and [e.get('GID') for e in o['platform']['data']['deviceList']] == [G1] and o.get('cached') is not None,
          '全校页概况: 10 秒内再问, 用同一份回答, 只返回这次要的那一台', '%s 秒前取的' % o.get('cached'))
    c_, b = post('/platform/getChargingBikeByQrCode.do?key=' + K, qrCodeType='device', qrCode='0' * 16); n['getChargingBikeByQrCode.do'] += 1; o = json.loads(b)
    check(c_ == 200 and o.get('ok') and 'code' in o.get('platform', {}),
          '扫码查设备: 接口通了, 平台的回答原样转回(这里用的是编的编号, 平台回什么不要求)',
          '%d %s' % (c_, str(o.get('platform'))[:90]))
    c_, b = call('/platform/stats' + k); st = json.loads(b).get('stats', {})
    now = lambda name: st.get(name, 0)
    d = {a: now(a) - had(a) for a in list(n) + ['platform_calls', 'errors']}
    check(all(d[a] == n[a] for a in n) and d['platform_calls'] >= 3 and d['errors'] == 0,
          '/platform/stats: 三个接口各记了次数, 向平台至少问了 3 次(概况的最后一次用的是缓存), 没出过错', str(d))
    c_, b = post('/platform/chargingBike.do?key=' + K, GID=G1); check(c_ == 400, '字段不对(缺 operatorId): 400', str(c_))
    for path in ('/fixes', '/devices?gids=' + G1, '/app/latest'):
        c_, b = call(withkey(path)); o = json.loads(b)
        check(c_ == 200 and o.get('ok') is not False, 'GET ' + path.split('?')[0] + ' 照常', str(c_))
elif MODE == 'logmask':
    # 日志脱敏。故意把密钥放在第二个参数的位置发一个请求(2026-12-02 之前这样发会把密钥记进日志); 日志本身由下面的 shell 核对
    c_, b = call('/devices?gids=FFFF000102116557&key=' + K); o = json.loads(b)
    check(c_ == 200 and o.get('ok') is not False, 'GET /devices(密钥不在第一个参数位置) 照常', str(c_))
    c_, b = post('/platform/getNearDevice.do?key=' + K, gids='FFFF000102116557'); o = json.loads(b)
    check(c_ == 200 and o.get('ok') and o['platform'].get('code') == '00', '代理接口照常(全校页概况)', '%d %s' % (c_, o.get('platform', {}).get('code')))
    for path in ('/fixes', '/app/latest'):
        c_, b = call(withkey(path)); o = json.loads(b)
        check(c_ == 200 and o.get('ok') is not False, 'GET ' + path.split('?')[0] + ' 照常', str(c_))
    c_, b = call('/token' + k); o = json.loads(b)
    check(c_ == 200 and o.get('ok'), 'GET /token 照常', str(c_))
elif MODE == 'byid':
    # 概况补查 和 扫码接口接受插口码。名单文件要先发布(补查要知道名单)。插口码用的是 2026-12-02 实测过的第二食堂 2 号插口的码
    check(os.path.exists(PILES_LIVE), '名单文件已经发布(补查要用它)', PILES_LIVE)
    c_, b = call('/piles' + k); o = json.loads(b)
    gids = [p['gid'] for p in (o.get('piles') or [])]
    check(c_ == 200 and len(gids) > 0, 'GET /piles 读到名单', '%d %d 台' % (c_, len(gids)))
    before = json.loads(call('/platform/stats' + k)[1]).get('stats', {})
    had = lambda name: before.get(name, 0)
    n = {'getNearDevice.do': 0, 'getChargingBikeByQrCode.do': 0}
    c_, b = post('/platform/getChargingBikeByQrCode.do?key=' + K, qrCodeType='channel', qrCode=QR_C); n['getChargingBikeByQrCode.do'] += 1; o = json.loads(b)
    d_ = o.get('platform', {}).get('data') if isinstance(o.get('platform'), dict) else None
    check(c_ == 200 and o.get('ok') and o.get('platform', {}).get('code') == '00' and isinstance(d_, dict) and d_.get('GID') and str(d_.get('operatorId')) == '100664',
          '扫码查设备: 插口码(qrCodeType=channel)平台回了 00 和所属的设备', '%d %s %s' % (c_, o.get('platform', {}).get('code'), str(d_)[:90]))
    c_, b = post('/platform/getChargingBikeByQrCode.do?key=' + K, qrCodeType='CHANNEL', qrCode=QR_C); n['getChargingBikeByQrCode.do'] += 1
    check(c_ == 400, 'qrCodeType 只认小写的 device、channel: 大写的回 400', str(c_))
    # 概况: 10 秒内刚有人问过的话用的是缓存(补查的结果也在缓存里), 先等缓存过期, 下面看到的才是这一次补查的
    c_, b = post('/platform/getNearDevice.do?key=' + K, gids=','.join(gids)); n['getNearDevice.do'] += 1; o = json.loads(b)
    waited = ''
    if c_ == 200 and o.get('cached'):
        time.sleep(10.5); waited = '(先等了 10.5 秒让缓存过期)'
        c_, b = post('/platform/getNearDevice.do?key=' + K, gids=','.join(gids)); n['getNearDevice.do'] += 1; o = json.loads(b)
    lst = o.get('platform', {}).get('data', {}).get('deviceList', []) if isinstance(o.get('platform'), dict) else []
    got = sorted(e.get('GID') for e in lst)
    check(c_ == 200 and o.get('cached') == 0.0 and got == sorted(gids), '全校页概况: 名单上每一台都在回答里(附近查询的 + 补查的)' + waited,
          '%d %s 台, 缺: %s' % (c_, len(got), sorted(set(gids) - set(got))))
    byid = [e for e in lst if e.get('byId')]
    KEYS = {'GID', 'deviceName', 'allChannel', 'freeChannel', 'deviceStatus', 'byId'}
    check(bool(byid) and all(set(e) <= KEYS and (e.get('deviceStatus') != '在线' or (isinstance(e.get('freeChannel'), int) and isinstance(e.get('allChannel'), int))) for e in byid),
          '补查到的每一台只有 GID、deviceName、allChannel、freeChannel、deviceStatus、byId 这几项; 在线的带空闲数和总数',
          '%d 台: %s' % (len(byid), [(e.get('deviceName'), e.get('freeChannel'), e.get('allChannel'), e.get('deviceStatus')) for e in byid]))
    text = b.decode('utf-8', 'replace')
    check('userId' not in text and 'channelMap' not in text, '概况的应答里没有平台单桩状态回答里的插口明细和用户编号', '')
    c_, b = call('/platform/stats' + k); st = json.loads(b).get('stats', {})
    now = lambda name: st.get(name, 0)
    d = {a: now(a) - had(a) for a in list(n) + ['platform_calls', 'errors', 'byid_calls', 'byid_failed']}
    check(d['getNearDevice.do'] == n['getNearDevice.do'] and d['getChargingBikeByQrCode.do'] == 2 and d['byid_calls'] == len(byid) and d['byid_failed'] == 0
          and d['errors'] == 0 and d['platform_calls'] >= d['byid_calls'] + 2,
          '/platform/stats: 补查问了平台 %d 次(= 补查到的台数), 没有并不进去的, 没出过错; 向平台至少问了补查 + 附近查询 + 1 次扫码' % len(byid), str(d))
    # 这一步动了 _proxy_overview 和字段检查: 别的接口照常
    for path in ('/fixes', '/devices?gids=' + 'FFFF000102116557', '/app/latest'):
        c_, b = call(withkey(path)); o = json.loads(b)
        check(c_ == 200 and o.get('ok') is not False, 'GET ' + path.split('?')[0] + ' 照常', str(c_))
    c_, b = post('/platform/chargingBike.do?key=' + K, operatorId='100664', GID='FFFF000102116557'); o = json.loads(b)
    check(c_ == 200 and o.get('ok') and o['platform'].get('code') == '00', '代理接口照常(单桩实时状态)', '%d %s' % (c_, o.get('platform', {}).get('code')))
else:
    # 全校充电桩的名单 GET /piles。名单文件发不发过都可以: 发过就核对内容, 没发过就核对 503 和原因
    PL = '/piles'
    c_, b = call(PL); check(c_ == 403, 'GET /piles 没带密钥: 403', str(c_))
    c_, b = call(PL + '?key=wrong'); check(c_ == 403, 'GET /piles 错密钥: 403', str(c_))
    rules = open('/opt/mitm/piles_rules.py', 'rb').read()
    if os.environ.get('RULES_SHA'):
        check(hashlib.sha256(rules).hexdigest() == os.environ['RULES_SHA'], '/opt/mitm/piles_rules.py 和暂存的是同一个文件', '')
    c_, b = call(PL + k); o = json.loads(b)
    if os.path.exists(PILES_LIVE):
        raw = open(PILES_LIVE, 'rb').read()
        check(c_ == 200 and o.get('ok') is True and o.get('count') == len(o.get('piles') or []) and o.get('version') == hashlib.sha256(raw).hexdigest(),
              'GET /piles: 200, 版本就是名单文件内容的 SHA-256', '%d %s 台 版本 %s' % (c_, o.get('count'), str(o.get('version'))[:16]))
        conn = http.client.HTTPConnection('127.0.0.1', 8734, timeout=10)
        conn.request('GET', PL + k); r = conn.getresponse(); etag = r.getheader('ETag'); r.read()
        conn.request('GET', PL + k, headers={'If-None-Match': etag}); r2 = conn.getresponse(); body = r2.read()
        conn.request('GET', '/ping'); r3 = conn.getresponse(); r3.read()
        conn.close()
        check(r.status == 200 and etag == '"%s"' % o.get('version'), '200 的应答头里有 ETag(版本)', str(etag))
        check(r2.status == 304 and body == b'' and r3.status == 200, '带着一样的 If-None-Match 回 304、没有正文, 连接还能用', '%d %d 字节 然后 %d' % (r2.status, len(body), r3.status))
    else:
        check(c_ == 503 and o.get('ok') is False and 'school_piles.json' in o.get('msg', ''),
              'GET /piles: 名单文件还没有发布, 回 503 并写明是哪个文件', '%d %s' % (c_, str(o.get('msg'))[:80]))
        print('  信息  名单文件还没有发布: 用 python -I research/mitm/publish_piles.py research/school_piles.json --run 发布')
    # 这一步动了 do_GET 和 log_request: 别的接口照常
    for path in ('/fixes', '/devices?gids=' + 'FFFF000102116557', '/app/latest'):
        c_, b = call(withkey(path)); o = json.loads(b)
        check(c_ == 200 and o.get('ok') is not False, 'GET ' + path.split('?')[0] + ' 照常', str(c_))
    c_, b = post('/platform/chargingBike.do?key=' + K, operatorId='100664', GID='FFFF000102116557'); o = json.loads(b)
    check(c_ == 200 and o.get('ok') and o['platform'].get('code') == '00', '代理接口照常(单桩实时状态)', '%d %s' % (c_, o.get('platform', {}).get('code')))
sys.exit(1 if bad else 0)
PY
  [ $? -eq 0 ] || stop "接口验证有没有通过的项(见上)"
  N=$(journalctl -u token_store --since "$SINCE" --no-pager -o cat | grep -c 'Traceback')
  [ "$N" = 0 ] || stop "日志里(自 $SINCE)有 $N 处 Traceback: journalctl -u token_store --since '$SINCE'"
  if [ "$MODE" = logmask ]; then
    N=$(journalctl -u token_store --since "$SINCE" --no-pager -o cat | grep -c -F -- "$K")
    [ "$N" = 0 ] || stop "日志里(自 $SINCE)有 $N 行含密钥(密钥不在第一个参数位置的请求没有被打了码)"
    echo "日志(自 $SINCE)里没有密钥, 也没有 Traceback"
  elif [ "$MODE" = byid ]; then
    N=$(journalctl -u token_store --since "$SINCE" --no-pager -o cat | grep -c -e '/piles' -e '/platform/')
    [ "$N" = 0 ] || stop "日志里(自 $SINCE)有 $N 行名单接口或代理接口的请求(它们不应当逐条记日志)"
    echo "日志(自 $SINCE)里没有名单接口、代理接口的请求, 也没有 Traceback"
  elif [ "$MODE" = piles ]; then
    N=$(journalctl -u token_store --since "$SINCE" --no-pager -o cat | grep -c '/piles')
    [ "$N" = 0 ] || stop "日志里(自 $SINCE)有 $N 行名单接口的请求(名单接口不应当逐条记日志)"
    echo "日志(自 $SINCE)里没有名单接口的请求, 也没有 Traceback"
  elif [ "$MODE" = proxy ]; then
    N=$(journalctl -u token_store --since "$SINCE" --no-pager -o cat | grep -c '/platform/')
    [ "$N" = 0 ] || stop "日志里(自 $SINCE)有 $N 行代理接口的请求(代理接口不应当逐条记日志)"
    echo "日志(自 $SINCE)里没有代理接口的请求, 也没有 Traceback"
  else
    echo "日志(自 $SINCE)里没有 Traceback"
  fi
}

finish() {
  BAK=$(ls "$LIVE".bak-* | sort | tail -1)
  echo "-- 文件:"; stat -c '   %U:%G %a %s 字节 %n' "/opt/mitm/$PATCH" /opt/mitm/selftest_token_store.py "$LIVE"$([ "$MODE" = piles ] || [ "$MODE" = byid ] && echo " /opt/mitm/piles_rules.py $PILES_LIVE") 2>&1
  echo "-- 各个服务:"; for u in token_store evcharge-mitm evcharge-wechat evcharge-renew.timer evcharge-devices.timer; do printf '   %-22s %s\n' "$u" "$(systemctl is-active $u)"; done
  echo "完成 $(date -u +%T)"
  echo "回滚到装这一步之前(挑两次换令牌之间做; 之后要是又装了别的补丁, 这条命令会把它们一起退掉):"
  echo "  cp -p $BAK $LIVE && systemctl restart token_store && sleep 2 && curl -sf http://127.0.0.1:8734/ping"
  rm -rf "$STG"
}

# --verify: 这一步已经装好, 只在服务器本机再验证一遍, 不改任何东西。日志从服务最后一次启动算起
if [ "${2:-}" = "--verify" ]; then
  grep -qF -- "$MARK" "$LIVE" || stop "线上文件没有这一步的内容, 没有可验证的"
  echo "== 只验证 $MODE 这一步 $(date -u +%T): token_store=$(systemctl is-active token_store)  健康=$(healthy && echo yes || echo NO)"
  SINCE=$(date -d "$(systemctl show token_store -p ActiveEnterTimestamp --value)" '+%Y-%m-%d %H:%M:%S') || stop "读不到服务的启动时间"
  verify
  finish
  exit 0
fi

echo "== 0. 部署前 $(date -u +%T): 这一步装 $PATCH"
echo "token_store: $(systemctl is-active token_store)  健康=$(healthy && echo yes || echo NO)"
[ -f "$STG/$PATCH" ] && [ -f "$STG/selftest_token_store.py" ] || stop "暂存目录里没有 $PATCH 或 selftest_token_store.py"
[ "$MODE" != piles ] || [ -f "$STG/piles_rules.py" ] || stop "暂存目录里没有 piles_rules.py(名单补丁要用它)"
cd "$STG" || stop "进不了暂存目录"
sed -i 's/\r$//' $FILES
python3 -m py_compile $FILES || stop "暂存文件语法检查失败"
rm -rf __pycache__
echo "暂存文件的散列:"; sha256sum $FILES | sed 's/^/   /'
grep -q 'APP_DIR' "$LIVE" || stop "线上文件里没有 /app 接口, 说明前四个补丁没打全: 不修改"
if grep -qF -- "$MARK" "$LIVE"; then ALREADY=yes; echo "线上文件已经带有这一步的内容(之前部署过)"; else ALREADY=no; fi
if [ "$MODE" = nodelay ] || [ "$MODE" = proxy ]; then
  grep -q 'protocol_version = "HTTP/1.1"' "$LIVE" || stop "线上文件没有保持连接补丁: 这一步要在它之后装"
fi
if [ "$MODE" = piles ]; then
  grep -q '_proxy_handle' "$LIVE" || stop "线上文件没有代理接口补丁: 名单补丁要用它的 PROXY_DIR 找规则文件, 这一步要在它之后装"
fi
if [ "$MODE" = byid ]; then
  grep -q 'PILES_FILE' "$LIVE" || stop "线上文件没有名单接口补丁(PILES_FILE): 补查要用它读名单, 这一步要在它之后装"
  [ -f "$PILES_LIVE" ] || stop "名单文件 $PILES_LIVE 不存在: 先用 publish_piles.py 发布名单, 再装这一步"
fi
if [ "$MODE" = proxy ]; then
  grep -q 'disable_nagle_algorithm = True' "$LIVE" || stop "线上文件没有关掉 Nagle 的那一行(之前回退过)。这种情况下的自检还没准备, 先不装代理接口"
  [ -f /opt/mitm/platform_addr.py ] && [ -f /opt/evcharge/platform.json ] || stop "服务器上缺 /opt/mitm/platform_addr.py 或 /opt/evcharge/platform.json(代理接口要用)"
  BASE=$(python3 -c "import sys; sys.path.insert(0, '/opt/mitm'); import platform_addr; print(platform_addr.api_base())" 2>&1) || stop "读不到平台的接口地址: $BASE"
  echo "平台的接口地址: $BASE"
fi
# 自检要用前几个补丁脚本(验证重复执行是幂等的)和维护工具: 它们已经装在 /opt/mitm, 复制一份到暂存目录
RULES_FILE=""; [ "$MODE" != piles ] && [ -f /opt/mitm/piles_rules.py ] && RULES_FILE=" piles_rules.py"     # 装过名单补丁之后自检要用它
for f in patch_token_store.py patch_token_store_gids.py patch_token_store_fixes.py patch_token_store_app.py fixes_tool.py app_release.py platform_addr.py$EXTRA$RULES_FILE; do
  [ -f "/opt/mitm/$f" ] || stop "服务器上缺 /opt/mitm/$f, 自检要用它"
  cp -p "/opt/mitm/$f" "$STG/$f" || stop "复制 $f 失败"
done

echo "== 1. 在线上文件的副本上打补丁并跑自检(不碰线上的文件)"
cp "$LIVE" live_copy.py && chmod 600 live_copy.py || stop "复制线上文件失败"
python3 -I selftest_token_store.py live_copy.py $SELFTEST_ARGS > out_store.txt 2>&1; RC=$?
rm -f live_copy.py
echo "   通过 $(grep -c '^PASS' out_store.txt) 项, 未通过 $(grep -c '^FAIL ' out_store.txt) 项, 最后一行: $(tail -1 out_store.txt)"
grep -E '^FAIL ' out_store.txt | cut -c1-300 | sed 's/^/   /'
[ "$RC" = 0 ] || stop "令牌服务的自检没有通过"

if [ "${2:-}" != "--run" ]; then
  echo "== 只核对了条件, 没有做修改。$(date -u +%T) 安全窗口: $(in_window && echo 在 || echo 不在)(上次换令牌 $(age) 秒前)"
  exit 0
fi
if [ "$ALREADY" = yes ]; then
  echo "== 线上文件已经带有这一步的内容, 没有做修改。"
  rm -rf "$STG"; exit 0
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
OUT=$(python3 "/opt/mitm/$PATCH" 2>&1); RC=$?
echo "   $OUT"
[ $RC -eq 0 ] || stop "打补丁失败(线上文件未改动)"
grep -qF -- "$MARK" "$LIVE" || stop "补丁之后线上文件里没有新内容"
BAK=$(ls "$LIVE".bak-* | sort | tail -1)
echo "   回滚用的备份: $BAK"

echo "== 5. 重启令牌服务并检查"
in_window || { cp -p "$BAK" "$LIVE"; stop "换入之后安全窗口已经过了。已把文件恢复为备份, 没有重启, 线上仍是旧版本"; }
SINCE=$(date '+%Y-%m-%d %H:%M:%S')      # 本地时间: journalctl --since 按服务器自己的时区解释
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
verify
finish
