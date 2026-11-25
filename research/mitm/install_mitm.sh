#!/bin/bash
# 安装 mitmproxy(独立 venv) + 专用运行用户。幂等, 可重复执行。
export DEBIAN_FRONTEND=noninteractive
set -x
apt-get install -y -qq python3-pip python3-venv 2>&1 | tail -2
id mitm >/dev/null 2>&1 || useradd -r -M -s /usr/sbin/nologin mitm
[ -x /opt/mitm/venv/bin/mitmdump ] || python3 -m venv /opt/mitm/venv
/opt/mitm/venv/bin/pip install -q -i https://mirrors.cloud.tencent.com/pypi/simple 'mitmproxy<11' 2>&1 | tail -3
chown -R root:root /opt/mitm/venv
chmod -R a+rX /opt/mitm/venv
/opt/mitm/venv/bin/mitmdump --version
touch /opt/mitm/INSTALL_DONE
echo INSTALL_OK
