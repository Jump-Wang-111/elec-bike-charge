#!/bin/bash
# 只读检查(第二次): 推送改造要用到的细节。不输出令牌和密钥
set -u
echo "== 工具"
for t in runuser flock iptables python3; do printf '%-9s %s\n' "$t" "$(command -v $t || echo 没有)"; done
/opt/mitm/venv/bin/python3 --version
/opt/mitm/venv/bin/mitmdump --version 2>&1 | head -1
echo "== 文件的所有者和权限"
ls -la --time-style=long-iso /opt/mitm/ | grep -v -E '\.png$' | head -40
ls -la --time-style=long-iso /usr/local/sbin/ | grep -i evcharge
stat -c '%U:%G %a %n' /opt/mitm/capture.py /usr/local/sbin/evcharge-renew.sh /opt/mitm/data /opt/mitm/data/last_token.json
echo "== 本地 capture.py 的散列(服务器上的那份)"
sha256sum /opt/mitm/capture.py /opt/mitm/poke.sh /opt/mitm/find_mp_icon.py
echo "== 以 mitm 用户的身份写一个临时文件再删掉(确认目录可写)"
runuser -u mitm -- sh -c 'f=/opt/mitm/data/.selftest_write_$$; echo x > "$f" && ls -la "$f" && rm -f "$f" && echo 写入正常'
echo "== 令牌服务的状态文件"
ls -la --time-style=long-iso /opt/evcharge/ | head -12
echo "== iptables filter 表 OUTPUT 链(现状)"
iptables -S OUTPUT | head -10
echo "== 上一次换令牌距今"
python3 -c "import json,time; d=json.load(open('/opt/mitm/data/last_token.json')); print(int(time.time()-d['ts']/1000), '秒')"
systemctl is-active evcharge-renew evcharge-devices
