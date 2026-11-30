#!/bin/bash
# 部署"设备位置表": 拉取脚本 + 每2小时的定时器, 并给令牌服务增加 GET /devices。幂等。
set -u
cd /opt/mitm
sed -i 's/\r$//' fetch_devices.py patch_token_store.py evcharge-devices.service evcharge-devices.timer
python3 -m py_compile fetch_devices.py patch_token_store.py || { echo SYNTAX_ERROR; exit 1; }
rm -rf /opt/mitm/__pycache__
install -m 644 fetch_devices.py /opt/mitm/fetch_devices.py
install -m 644 evcharge-devices.service evcharge-devices.timer /etc/systemd/system/
systemctl daemon-reload

echo "=== 1. 令牌服务打补丁 ==="
python3 /opt/mitm/patch_token_store.py || { echo PATCH_FAILED; exit 1; }

echo "=== 2. 首次拉取位置表(每页约18秒) ==="
T0=$(date '+%Y-%m-%d %H:%M:%S')
systemctl start evcharge-devices.service; echo "fetch exit=$?"
journalctl -u evcharge-devices --since "$T0" --no-pager | cut -c60-200 | tail -8
python3 - <<'EOF'
import json, os
p = '/opt/mitm/data/devices.json'
if not os.path.exists(p):
    print('DEVICES_FILE_MISSING'); raise SystemExit
d = json.load(open(p, encoding='utf-8'))
print('devices.json: count=%s fetchedAt=%s size=%s' % (d['count'], d['fetchedAt'], os.path.getsize(p)))
for g in ('FFFF000102108484', 'FFFF000102079310', 'FFFF000102075629', 'FFFF000102078890'):
    print('  ', g, d['devices'].get(g) or '不在表里')
EOF

echo "=== 3. 定时器 ==="
systemctl enable --now evcharge-devices.timer 2>&1 | tail -1
echo "timer: $(systemctl is-active evcharge-devices.timer)"

echo "=== 4. 重启令牌服务, 验证接口 ==="
systemctl restart token_store; sleep 1.5; echo "token_store: $(systemctl is-active token_store)"
K=$(sed -n 's/^ACCESS_KEY = "\([0-9a-f]*\)".*/\1/p' /opt/evcharge/token_store.py)   # 运行时读, 不写死
[ -n "$K" ] || { echo "读不到令牌服务的密钥(/opt/evcharge/token_store.py 里没有 ACCESS_KEY)"; exit 1; }
echo "ping:    $(curl -s --max-time 5 http://127.0.0.1:8734/ping)"
echo "token:   $(curl -s --max-time 5 "http://127.0.0.1:8734/token?key=$K" | python3 -c 'import sys,json; o=json.load(sys.stdin); print("ok=%s openId=%s..." % (o.get("ok"), o.get("openId","")[:8]))')"
echo "devices: $(curl -s --max-time 15 -o /tmp/dev_check.json -w 'http=%{http_code} bytes=%{size_download} %{time_total}s' "http://127.0.0.1:8734/devices?key=$K")"
echo "same as file: $(cmp -s /tmp/dev_check.json /opt/mitm/data/devices.json && echo yes || echo NO)"
echo "no key:  $(curl -s --max-time 5 "http://127.0.0.1:8734/devices")"
rm -f /tmp/dev_check.json
echo DONE
