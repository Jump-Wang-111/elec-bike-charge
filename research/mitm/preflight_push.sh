#!/bin/bash
# 在服务器的暂存目录里核对上传的文件并跑本地回归(不碰线上的文件, 不连真实的令牌服务)
set -u
cd /opt/mitm/_staging
echo "== 散列"; sha256sum push_token.py capture.py evcharge-renew.sh selftest_push.py
echo "== 换行符(应当都没有 CR)"; grep -c $'\r' push_token.py capture.py evcharge-renew.sh selftest_push.py
echo "== 语法"; bash -n evcharge-renew.sh && echo "evcharge-renew.sh 语法正确"
python3 -m py_compile push_token.py capture.py selftest_push.py && echo "三个 py 文件语法正确"
echo "== 本地回归"; python3 selftest_push.py /opt/mitm/_staging
echo "selftest 退出码 $?"
