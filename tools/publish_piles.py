#!/usr/bin/env python3
"""把全校充电桩的名单(server/school_piles.json)发布到服务器。名单在服务器上维护: 加桩、删桩、改坐标只改这个文件再发布,
装了 App 的人下次打开 App 时就拿到新的名单, 不用发新的安装包。

用法(在项目根目录):
  python -I tools/publish_piles.py [名单文件]           只核对: 本地按规则核对, 并和服务器上现在的名单比较, 列出差别
  python -I tools/publish_piles.py [名单文件] --run     发布
做法:
  1. 本地按规则核对(规则在 server/piles_rules.py), 打印台数和版本
  2. 取服务器上现在的名单, 和新的比较: 新增、删除、改动的各是哪些
  3. 【不带 --run 到此为止】
  4. 上传到 /opt/evcharge/piles/incoming/school_piles.json。在服务器上核对三件事, 任何一件不对都停, 不替换文件:
       服务器上的 /opt/evcharge/piles_rules.py 和仓库里的逐字节一致(两边对"合格"的理解必须一样);
       名单接口在(GET /piles 回 200 或 503);
       用服务器上的规则文件再核对一遍上传的文件(排除上传损坏)
  5. 原子替换 /opt/evcharge/school_piles.json, 旧的留一份备份 school_piles.json.bak-<时间>。不用重启令牌服务
  6. 在服务器本机问一次 GET /piles: 数量和版本要和新名单一致
不打印密钥。退出码: 0 发布成功(只核对时: 核对通过); 1 没有发布, 原因见输出
读服务器上的名单时只解析 vps.py 的标准输出(那是数据); vps.py 自己的提示和远程命令的标准错误在标准错误里, 只用来写出错信息。
自检: tests/tools/selftest_vps_streams.py。
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'server'))
import piles_rules   # noqa: E402

VPS = os.path.join(HERE, 'vps.py')
DEFAULT = os.path.join(ROOT, 'server', 'school_piles.json')
LIVE = '/opt/evcharge/school_piles.json'
INCOMING = '/opt/evcharge/piles/incoming/school_piles.json'
RULES = '/opt/evcharge/piles_rules.py'
# 在服务器上读令牌服务密钥(服务器上的 secrets.json, 只 root 和 mitm 组能读), 只放进变量, 不打印
READ_KEY = '''K=$(python3 -c 'import json; print(json.load(open("/opt/evcharge/secrets.json"))["token_key"])' 2>/dev/null)
[ "${#K}" -ge 16 ] || { echo "STOP: 读不到服务器上的令牌服务密钥(/opt/evcharge/secrets.json 的 token_key)"; exit 1; }'''


class PublishError(Exception):
    """没有发布; 消息就是原因"""


def run(args):
    """运行一个子进程。返回 (退出码, 标准输出, 标准错误)。两个流分开返回: 标准输出是数据(比如服务器上名单文件的内容),
    标准错误只用来写进出错信息。2026-12-05 之前把两个流合在一起当数据解析, 见 tests/tools/selftest_vps_streams.py 的说明"""
    r = subprocess.run(args, capture_output=True)
    return r.returncode, r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace')


def vps(*args):
    """运行 vps.py(连接服务器)。返回 (退出码, 远程命令的标准输出, 标准错误)"""
    return run([sys.executable, '-I', VPS] + list(args))


def sh(script, *args):
    """在服务器上执行一段 shell 脚本(写进临时文件, 用 vps.py sh 上传执行; 参数原样传给它)。返回 (退出码, 脚本的标准输出, 标准错误)"""
    fd, path = tempfile.mkstemp(suffix='.sh')
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
        f.write(script)
    try:
        return vps('sh', path, *args)
    finally:
        os.remove(path)


def show(out, err):
    """把一次远程执行的两个流打印出来给人看(空的流不打)"""
    for text in (out, err):
        if text.strip():
            print(text.strip())


SHOW = r'''#!/bin/bash
# 只读: 输出服务器上现在的名单文件的内容; 没有这个文件时输出 NONE
if [ -f "$1" ]; then cat "$1"; else echo NONE; fi
'''

# 参数: 规则文件的路径、规则文件应当有的 SHA-256、上传的名单文件
CHECK = r'''#!/bin/bash
# 发布前在服务器上核对, 不改任何东西: 规则文件的散列、名单接口在不在、上传的文件合不合格
set -u
RULES="$1"; HASH="$2"; FILE="$3"
GOT=$(sha256sum "$RULES" 2>/dev/null | cut -d' ' -f1)
[ "$GOT" = "$HASH" ] || { echo "STOP: 服务器上的 $RULES 和仓库里的不一致(服务器 ${GOT:0:16}, 仓库 ${HASH:0:16}), 先部署它"; exit 1; }
[ -f "$FILE" ] || { echo "STOP: 服务器上没有上传的文件 $FILE"; exit 1; }
@@READ_KEY@@
CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:8734/piles?key=$K")
case "$CODE" in
  200|503) echo "名单接口在(GET /piles 回 $CODE)" ;;
  404) echo "STOP: 服务器上还没有名单接口(GET /piles 回 404): 先用 tools/sync_server.py 同步服务器上的文件"; exit 1 ;;
  *) echo "STOP: GET /piles 回了 HTTP $CODE"; exit 1 ;;
esac
python3 -I -B - "$RULES" "$FILE" <<'PY'
import os, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
import piles_rules
try:
    version, piles = piles_rules.check(open(sys.argv[2], 'rb').read())
except Exception as e:
    print('STOP: 服务器上核对不合格: %s: %s' % (type(e).__name__, e)); sys.exit(1)
print('服务器上核对通过: %d 台, 版本 %s' % (len(piles), version))
PY
'''

# 参数: 上传的文件、正式文件的路径、期望的版本、期望的台数
PUBLISH = r'''#!/bin/bash
# 替换名单文件(原子替换, 旧的留备份), 然后在服务器本机问一次接口核对
set -u
FILE="$1"; LIVE="$2"; WANT="$3"; N="$4"
[ -f "$FILE" ] || { echo "STOP: 服务器上没有上传的文件 $FILE"; exit 1; }
BAK="$LIVE.bak-$(date -u +%Y%m%d-%H%M%S)"
if [ -f "$LIVE" ]; then cp -p "$LIVE" "$BAK" || { echo "STOP: 备份旧的名单失败"; exit 1; }; fi
chown root:root "$FILE" && chmod 644 "$FILE" || { echo "STOP: 改不了上传文件的属主或权限"; exit 1; }
mv -f "$FILE" "$LIVE" || { echo "STOP: 替换 $LIVE 失败"; exit 1; }
@@READ_KEY@@
BODY=$(curl -s --max-time 5 "http://127.0.0.1:8734/piles?key=$K")
python3 -I -B - "$BODY" "$WANT" "$N" <<'PY'
import json, sys
try:
    o = json.loads(sys.argv[1])
except ValueError:
    o = {}
if not o.get('ok') or o.get('version') != sys.argv[2] or o.get('count') != int(sys.argv[3]):
    print('STOP: 替换之后 GET /piles 的应答和新名单对不上:', {k: o.get(k) for k in ('ok', 'version', 'count', 'msg')}); sys.exit(1)
print('GET /piles: %d 台, 版本 %s, 和新名单一致' % (o['count'], o['version'][:16]))
PY
[ $? -eq 0 ] || { echo "STOP: 接口没有返回新名单"; exit 1; }
if [ -f "$BAK" ]; then echo "旧的名单备份在 $BAK"; echo "回滚: cp -p $BAK $LIVE"; else echo "之前服务器上没有名单文件(这是第一次发布)"; fi
'''

CHECK = CHECK.replace('@@READ_KEY@@', READ_KEY)
PUBLISH = PUBLISH.replace('@@READ_KEY@@', READ_KEY)


def diff(old, new):
    """两份名单(piles_rules.check 的格式)的差别, 写成几行文字"""
    a = {p['gid']: p for p in old}
    b = {p['gid']: p for p in new}
    lines = []
    for g in sorted(b.keys() - a.keys(), key=lambda g: b[g]['name']):
        lines.append('  新增  %s  %s' % (g, b[g]['name']))
    for g in sorted(a.keys() - b.keys(), key=lambda g: a[g]['name']):
        lines.append('  删除  %s  %s' % (g, a[g]['name']))
    for g in sorted(a.keys() & b.keys(), key=lambda g: b[g]['name']):
        ch = ['%s: %r -> %r' % (k, a[g][k], b[g][k]) for k in ('name', 'lat', 'lng', 'address') if a[g][k] != b[g][k]]
        if ch:
            lines.append('  改动  %s  %s' % (g, '; '.join(ch)))
    return lines


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description='把全校充电桩的名单发布到服务器')
    ap.add_argument('file', nargs='?', default=DEFAULT)
    ap.add_argument('--run', action='store_true', help='执行发布(不带它只核对)')
    a = ap.parse_args()
    try:
        path = os.path.abspath(a.file)
        if not os.path.isfile(path):
            raise PublishError('找不到名单文件: ' + a.file)
        raw = open(path, 'rb').read()
        try:
            version, new = piles_rules.check(raw)
        except piles_rules.PilesError as e:
            raise PublishError('本机核对不合格: %s' % e)
        print('本机核对通过: %d 台, 版本 %s (%d 字节)' % (len(new), version[:16], len(raw)))
        rc, out, err = sh(SHOW, LIVE)
        if rc != 0:
            raise PublishError('读不到服务器上现在的名单(vps.py 退出码 %d): %s' % (rc, (out + err)[-300:]))
        old, old_v = [], None
        if out.strip() not in ('NONE', ''):
            try:
                old_v, old = piles_rules.check(out.encode('utf-8'))
            except piles_rules.PilesError as e:
                raise PublishError('服务器上现在的名单读不出来或不合格(%s)。先修好它(或者手工删掉那个文件)再发布' % e)
            print('服务器上现在: %d 台, 版本 %s' % (len(old), old_v[:16]))
        else:
            print('服务器上现在还没有名单文件')
        if old_v == version:
            print('和服务器上现在的名单一样, 没有要发布的改动')
            return 0
        lines = diff(old, new)
        print('和服务器上现在的名单相比:')
        for l in lines:
            print(l)
        if not a.run:
            print('只做了核对, 没有发布。要发布加上 --run')
            return 0
        rc, out, err = vps('run', 'mkdir -p /opt/evcharge/piles/incoming')
        if rc != 0:
            raise PublishError('在服务器上建不了 /opt/evcharge/piles/incoming: %s' % (out + err)[-200:])
        rc, out, err = vps('put', path, INCOMING)
        if rc != 0:
            raise PublishError('上传失败: %s' % (out + err)[-300:])
        print('已上传 %s -> %s' % (path, INCOMING))
        rules_hash = hashlib.sha256(open(os.path.join(ROOT, 'server', 'piles_rules.py'), 'rb').read()).hexdigest()
        rc, out, err = sh(CHECK, RULES, rules_hash, INCOMING)
        show(out, err)
        if rc != 0:
            vps('run', 'rm -f %s' % INCOMING)
            raise PublishError('服务器上的核对没有通过, 没有替换文件(上传的文件已删掉)')
        rc, out, err = sh(PUBLISH, INCOMING, LIVE, version, str(len(new)))
        show(out, err)
        if rc != 0:
            raise PublishError('发布没有完成, 见上面的 STOP')
        print('已发布: %d 台, 版本 %s。装了 1.3.1 及以后版本的人下次打开 App 时拿到新名单' % (len(new), version[:16]))
        return 0
    except PublishError as e:
        print('没有发布:', e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
