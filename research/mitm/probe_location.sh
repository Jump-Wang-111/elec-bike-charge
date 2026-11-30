#!/bin/bash
# 只读: 向平台查小程序里另外几个可能带设备位置的接口, 输出原始字段, 用来判断平台有没有第二套(更准的)设备坐标。
# 不写任何文件(临时脚本除外), 不输出令牌。
# 用法(在项目根目录): python -I research/mitm/vps.py sh research/mitm/probe_location.sh > <输出文件>
# 以 mitm 用户运行: 它的出站流量不经过本机重定向规则, 直连平台。令牌取自 /opt/mitm/data/last_token.json, 每次请求前重读一次。
set -u
cat > /tmp/evcharge_probe_location.py <<'PYEOF'
import json, sys, time, urllib.parse, urllib.request
sys.path.insert(0, '/opt/mitm')
import platform_addr
BASE = platform_addr.api_base()
CENTER, RADIUS = '116.316,39.960', 1500          # 学校中心(经度,纬度), 半径 1500 米
BOX = (39.952, 39.968, 116.305, 116.325)         # 校园范围 (南, 北, 西, 东)
SCHOOL = ['FFFF000102076140', 'FFFF000102078981', 'FFFF000102079077', 'FFFF000102116752', 'FFFF000102116008',
          'FFFF000102115804', 'FFFF000102124018', 'FFFF000102123357', 'FFFF000102115796', 'FFFF000102123353',
          'FFFF000102078890', 'FFFF000102124219', 'FFFF000102122177', 'FFFF000102124007', 'FFFF000102124035',
          'FFFF000102122175', 'FFFF000102122197', 'FFFF000102078982', 'FFFF000102108484', 'FFFF000102114489',
          'FFFF000102106373', 'FFFF000102132550', 'FFFF000102099537', 'FFFF000102116557', 'FFFF000102124166',
          'FFFF000102120933', 'FFFF000102116794', 'FFFF000102066589', 'FFFF000102115982', 'FFFF000102116731',
          'FFFF000102124014', 'FFFF000102121747', 'FFFF000102116140', 'FFFF000102079310', 'FFFF000102048204',
          'FFFF000102120435', 'FFFF000102116079', 'FFFF000102115980', 'FFFF000102133318', 'FFFF000102067281',
          'FFFF000102078889', 'FFFF000102124202', 'FFFF000102077200', 'FFFF000102121749', 'FFFF000102124142',
          'FFFF000102067470', 'FFFF000102064446', 'FFFF000102124032', 'FFFF000102123038', 'FFFF000102124121',
          'FFFF000102075595', 'FFFF000102078976']
DEVICE_NUMBERS = ['0400000000011639', '0400000000013985', '0400000000013703', '0400000000013707']


def token():
    """每次请求前重读令牌。不可用时直接停, 不发请求。"""
    tok = json.load(open('/opt/mitm/data/last_token.json'))
    age = time.time() - tok['ts'] / 1000
    if tok.get('probe_code') != '00' or age > 25 * 60:
        raise SystemExit('停: 现在的令牌不可用 (已有 %.0f 秒, 平台探测结果 %s), 没有发出任何请求' % (age, tok.get('probe_code')))
    return tok


def call(name, params, common=True):
    """发一次请求, 返回解析后的 JSON。令牌失效(code 02)时等 6 秒重读令牌再试一次。"""
    for attempt in (0, 1):
        tok = token()
        body = {'openId': tok['openId']}
        if common:
            body['timestamp'] = int(time.time() * 1000)
            body['operatorId'] = '100664'
        body.update(params)
        req = urllib.request.Request(BASE + name, data=urllib.parse.urlencode(body).encode(), headers={
            'authorization': tok['authorization'], 'Content-Type': 'application/x-www-form-urlencoded'})
        t0 = time.time()
        raw = urllib.request.urlopen(req, timeout=120).read().decode('utf-8', 'replace')
        try:
            r = json.loads(raw)
        except ValueError:
            print('  %s: 返回的不是 JSON: %s' % (name, raw[:200]))
            return None
        if r.get('code') != '02' or attempt:
            print('  %s: code=%s msg=%s 用时 %.1f 秒 %d 字节' % (name, r.get('code'), r.get('msg'), time.time() - t0, len(raw)))
            return r
        print('  %s: 令牌失效(code 02), 6 秒后重读令牌再试一次' % name)
        time.sleep(6)


def masked(o):
    """打印用: 把名字像凭据的字段的值盖掉。"""
    if isinstance(o, dict):
        return {k: ('***' if k.lower() in ('openid', 'authorization', 'token', 'access_token', 'programno', 'wechatno') else masked(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [masked(x) for x in o]
    return o


def show(o, limit=1500):
    s = json.dumps(masked(o), ensure_ascii=False)
    print('    ' + (s if len(s) <= limit else s[:limit] + ' …(共 %d 字)' % len(s)))


def keys_of(items):
    out = {}
    for it in items:
        for k, v in it.items():
            out.setdefault(k, set()).add(type(v).__name__)
    return ', '.join('%s(%s)' % (k, '/'.join(sorted(v))) for k, v in out.items())


def in_box(lat, lng):
    return BOX[0] <= lat <= BOX[1] and BOX[2] <= lng <= BOX[3]


print('== 1. 附近场地 getNearbySite.do (中心 %s, 半径 %s 米)' % (CENTER, RADIUS))
r = call('getNearbySite.do', {'latitudeAndLongitude': CENTER, 'distance': str(RADIUS), 'offSet': '0', 'pageSize': '500'})
sites = []
if r and r.get('code') == '00':
    data = r.get('data')
    print('  data 的字段: %s' % (keys_of([data]) if isinstance(data, dict) else type(data).__name__))
    if isinstance(data, dict):
        show({k: v for k, v in data.items() if k != 'sites'}, 600)
        sites = data.get('sites') or []
    print('  场地共 %d 处; 字段: %s' % (len(sites), keys_of(sites)))
    hit = [s for s in sites if '理工' in json.dumps(s, ensure_ascii=False)
           or in_box(float(str(s.get('siteCoordinate') or '0,0').split(',')[1] or 0), float(str(s.get('siteCoordinate') or '0,0').split(',')[0] or 0))]
    print('  名称或地址带"理工"、或坐标在校园范围内的: %d 处' % len(hit))
    for s in hit:
        show(s, 700)
else:
    show(r, 600)

print('== 2. 附近设备 getNearDevice.do (同上范围): 学校的桩在原始返回里的全部字段')
r = call('getNearDevice.do', {'latitudeAndLongitude': CENTER, 'distance': str(RADIUS), 'offSet': '0', 'pageSize': '500'})
devs = []
if r and r.get('code') == '00':
    devs = (r.get('data') or {}).get('deviceList') or []
    print('  设备共 %d 台; 字段: %s' % (len(devs), keys_of(devs)))
    ours = [d for d in devs if d.get('GID') in SCHOOL]
    print('  其中学校的桩 %d 台' % len(ours))
    for d in ours[:3]:
        show(d, 900)
else:
    show(r, 600)

print('== 3. 场地内设备 getDeviceAndChannelsBySite.do (上面筛出的每一处场地)')
for s in sites[:40]:
    sc = str(s.get('siteCoordinate') or '0,0').split(',')
    interesting = '理工' in json.dumps(s, ensure_ascii=False)
    if not interesting and not (len(sc) == 2 and in_box(float(sc[1] or 0), float(sc[0] or 0))):
        continue
    no = s.get('siteNo')
    if no is None:
        print('  场地 %s 没有 siteNo, 跳过' % s.get('siteName'))
        continue
    r = call('getDeviceAndChannelsBySite.do', {'siteNo': no})
    if not r or r.get('code') != '00':
        print('    %s' % s.get('siteName'))
        show(r, 400)
        continue
    data = r.get('data')
    if isinstance(data, dict):
        print('    场地 %s: data 的字段 %s' % (s.get('siteName'), keys_of([data])))
        for k, v in data.items():
            if isinstance(v, list):
                print('      %s: %d 条; 字段 %s' % (k, len(v), keys_of(v) if v else '-'))
                ours = [x for x in v if isinstance(x, dict) and x.get('GID') in SCHOOL]
                print('        其中学校的桩 %d 台' % len(ours))
                for x in (ours[:2] or v[:1]):
                    show(x, 900)
            else:
                show({k: v}, 300)

print('== 4. 扫码查设备 getChargingBikeByQrCode.do (设备号 → 设备资料), 参数与小程序一致')
for n in DEVICE_NUMBERS:
    r = call('getChargingBikeByQrCode.do', {'qrCodeType': 'device', 'qrCode': n}, common=False)
    show(r, 1500)
PYEOF
chmod 644 /tmp/evcharge_probe_location.py
runuser -u mitm -- python3 /tmp/evcharge_probe_location.py
rc=$?
rm -f /tmp/evcharge_probe_location.py
exit $rc
