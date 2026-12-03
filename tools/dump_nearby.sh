#!/bin/bash
# 向平台查一次学校周边的设备, 输出每台的原始字段, 供 tools/gen_school_piles.py 和仓库里的名单比较。只读, 不输出令牌。
# 用法(在项目根目录): MSYS_NO_PATHCONV=1 python -I tools/vps.py sh tools/dump_nearby.sh > <输出文件>
# 以 mitm 用户运行: 它的出站流量不经过本机重定向规则, 直连平台。令牌取自 /opt/evcharge/data/last_token.json(服务器上的目录对应仓库的 server/)。
# 接口参数 latitudeAndLongitude 实际是"经度,纬度"(与参数名相反), 处理时间与返回条数成正比。
set -u
cat > /tmp/evcharge_dump_nearby.py <<'PYEOF'
import json, sys, time, urllib.parse, urllib.request
sys.path.insert(0, '/opt/evcharge')
import platform_addr
CENTER, RADIUS = '116.316,39.960', 1500      # 学校中心(经度,纬度), 半径 1500 米
tok = json.load(open('/opt/evcharge/data/last_token.json'))
body = urllib.parse.urlencode({
    'openId': tok['openId'], 'operatorId': '100664', 'timestamp': str(int(time.time() * 1000)),
    'latitudeAndLongitude': CENTER, 'distance': str(RADIUS), 'offSet': '0', 'pageSize': '500'}).encode()
req = urllib.request.Request(platform_addr.api_base() + 'getNearDevice.do', data=body, headers={
    'authorization': tok['authorization'], 'Content-Type': 'application/x-www-form-urlencoded'})
t0 = time.time()
r = json.loads(urllib.request.urlopen(req, timeout=120).read().decode('utf-8', 'replace'))
lst = (r.get('data') or {}).get('deviceList') or []
print('code=%s msg=%s 耗时 %.1fs 返回 %d 条 (中心 %s 半径 %s 米)' % (r.get('code'), r.get('msg'), time.time() - t0, len(lst), CENTER, RADIUS))
if r.get('code') != '00':
    raise SystemExit(1)
print('JSON=' + json.dumps(lst, ensure_ascii=False))
PYEOF
chmod 644 /tmp/evcharge_dump_nearby.py
runuser -u mitm -- python3 /tmp/evcharge_dump_nearby.py
rc=$?
rm -f /tmp/evcharge_dump_nearby.py
exit $rc
