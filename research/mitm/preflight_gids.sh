#!/bin/bash
# 部署前预检: 暂存文件的校验和(与本地比对, 确认上传完整), 以及服务器当前状态。只读, 不改任何东西。
set -u
cd /opt/mitm/_staging || { echo "没有暂存目录 /opt/mitm/_staging"; exit 1; }
echo "--- 暂存文件校验和"
sha256sum fetch_devices.py patch_token_store.py patch_token_store_gids.py selftest_token_store.py selftest_fetch_devices.py
echo "--- 服务器状态"
echo "token_store: $(systemctl is-active token_store)   evcharge-renew: $(systemctl is-active evcharge-renew.service)"
echo "线上文件:    $(sha256sum /opt/evcharge/token_store.py | cut -c1-64)"
echo "线上拉取脚本: $(sha256sum /opt/mitm/fetch_devices.py | cut -c1-64)"
echo "位置表:      $(ls -la --time-style=long-iso /opt/mitm/data/devices.json | awk '{print $5" 字节", $6, $7}')"
echo "--- 路径被改写的那次上传有没有留下杂物(应为空)"
ls -d /root/C:* /C:* /root/Program* 2>/dev/null
exit 0
