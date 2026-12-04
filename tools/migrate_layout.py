#!/usr/bin/env python3
"""一次性(2026-12-03): 把服务器上的目录改成和仓库的 server/ 一一对应。做完之后日常的改动用 tools/sync_server.py。
核对、上传、换入、重启检查、回滚用的都是 tools/sync_server.py 里的同一段代码。

迁移之前(2026-11-23 起的样子): 脚本和数据分在两个目录 —— /opt/mitm(抓令牌的脚本、数据、证书、虚拟环境、
旧的部署脚本和补丁脚本)和 /opt/evcharge(令牌服务、名单、安装包、配置); 单元文件是 /etc/systemd/system/ 里的普通文件,
两个脚本的副本在 /usr/local/sbin。
迁移之后: /opt/evcharge 下就是仓库 server/ 的入库文件 + 服务器上才有的东西(secrets.json、notify.json、platform.json、
数据、证书、虚拟环境、安装包、备份), 单元文件是 /etc/systemd/system/<名字> -> /opt/evcharge/systemd/<名字> 的链接。

不带参数只核对条件, 不做修改。
  --prepare    只做第 1 步(上传、重建虚拟环境、在服务器上跑四个自检), 做完把暂存目录和新建的虚拟环境删掉, 服务器恢复原状。
               第 1 步的两段脚本在演练里是被假的 venv、假的 mitmdump 顶替的, 没法在本机真的执行; 正式迁移之前先用它
               在服务器上跑一遍(和 --run 的第 1 步是同一段代码, 同样不影响正在运行的服务)
  --run        迁移。分三步, 前一步不通过就停:
    1. 不影响正在运行的服务; 失败时删掉暂存目录和新建的虚拟环境, 服务器恢复原状:
       上传入库的文件到 /opt/evcharge/_migrate/files/, 服务器上核对 SHA-256;
       按 requirements.txt 重建虚拟环境到 /opt/evcharge/venv(包源用 2026-11-23 装 mitmproxy 时的那一个), 核对:
         pip freeze 和 requirements.txt 逐行一致、pip check 没有问题、mitmdump --version 是 10.4.2、里面没有 /opt/mitm 字样;
       在暂存目录里跑四个自检(只在本机回环地址和临时目录里), 全部通过
    2. 切换(在安全窗口里; 回滚脚本在改动任何东西之前写好):
       单元文件备份 -> 等安全窗口 -> 从线上 token_store.py 的 ACCESS_KEY 那一行取值写成 /opt/evcharge/secrets.json
       (root:mitm 0640)并核对 -> /opt/mitm/data、conf 原样复制(cp -a)到 /opt/evcharge/ 下 -> 换入入库的文件(已有的备份)
       -> 单元文件换成链接、daemon-reload -> 重启 token_store、evcharge-mitm、evcharge-redirect 并检查, 不通过就运行回滚脚本
       -> 核对: 各服务的状态、启用状态、名单接口、经 systemd 运行一次 keepalive、位置表拉取、续期(会真的换一次令牌)、
          verify_capture.py(查一次平台)
       续期这一轮没有成功时不自动回滚(可能是网络或微信登录状态的原因): 打印日志, 退出码 2, 由人判断
    3. 打印回滚命令: backup/migrate-<时间>/rollback.sh —— 单元文件恢复成原来的普通文件、入库的文件恢复成迁移之前
       (新加的删掉)、重启三个服务并检查。/opt/mitm 在 --finalize 之前一直原样留着, 旧的服务用的就是它
  --finalize   迁移成功、观察过一个续期周期之后运行: 把 /opt/mitm、/usr/local/sbin 里的副本、各处的 .bak-* 旧备份
               打包成 backup/before-migrate-<时间>.tar.gz(只有 root 能读: 里面有写死密钥的旧脚本、数据、证书的私钥),
               核对归档里的条目数之后才删掉它们。条件: 服务健康, 单元文件都是链接, 迁移之后定时器触发的续期至少成功过一次
用法(在项目根目录):  python -I tools/migrate_layout.py             只核对
                     python -I tools/migrate_layout.py --run       迁移
                     python -I tools/migrate_layout.py --finalize  归档并删掉旧的
退出码: 0 成功; 1 失败(说明见输出); 2 本机的条件不满足, 或切换之后续期那一轮没有成功
连接中途断开时: 服务器上的脚本会继续跑完(输出在 /tmp/evcharge_<脚本名>.log, 退出码在 .rc), 重连后先看它们, 不要直接重跑
服务器上的脚本都是这里生成出来的; 旧目录、单元目录、sbin 目录、组名是生成时填进去的参数:
线上用下面的默认值; tests/tools/rehearse_migrate.py 用临时目录和假的 systemctl 等命令, 在 WSL 里演练切换、回滚、归档三段
(第 1 步不在演练里: 它要真的装包, 由 --prepare 在服务器上验证)。
迁移做完、--finalize 之后, 这个文件和 tests/tools/rehearse_migrate.py 从仓库里删掉(一次性工具, 历史里有; 过程记在契约文档第三十节)
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)      # 输出重定向到文件时也一行一行地写: 迁移要跑二十分钟左右, 中途要看进度
import sync_server as s  # noqa: E402

OLD = '/opt/mitm'                                                   # 旧的脚本目录
SBIN = '/usr/local/sbin'                                            # 两个脚本的副本所在
GROUP = 'mitm'                                                      # secrets.json 的属组: 抓令牌的脚本以 mitm 用户的身份运行, 要能读
MIRROR = 'https://mirrors.cloud.tencent.com/pypi/simple'            # 2026-11-23 装 mitmproxy 时用的就是这一个包源
SWITCH = ['token_store', 'evcharge-mitm', 'evcharge-redirect']     # 切换时换了代码和单元文件、要重启并检查的服务
# 单元文件里启动命令写着服务器目录的全部服务: 切换之后(以及 --finalize 之前)核对 systemd 读到的启动命令就是新目录。
# 后三个平时不运行、由定时器拉起, 没法靠"重启之后是不是健康"看出来它们用的是不是新路径
PATH_SERVICES = ['token_store', 'evcharge-mitm', 'evcharge-redirect', 'evcharge-renew', 'evcharge-devices',
                 'evcharge-wechat-keepalive']
READ_KEY = """K=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["token_key"])' "$R/secrets.json" 2>/dev/null)"""


def check_script(units, old=OLD):
    """只读: 核对迁移的条件"""
    return s.fill(r"""#!/bin/bash
# 由 tools/migrate_layout.py 生成。只读: 核对迁移的条件, 不改任何东西
set -u
OLD=@OLD@; R=@REMOTE@; ETC=@ETC@; SBIN=@SBIN@
if [ -d "$OLD" ]; then echo "== 旧目录 $OLD: 在, $(ls -A "$OLD" | wc -l) 项, $(du -sh "$OLD" | cut -f1)"; else echo "== 旧目录 $OLD: 不在"; fi
plain=0; linked=0; none=0
for u in @UNITS@; do
  if [ -L "$ETC/$u" ]; then linked=$((linked+1)); elif [ -f "$ETC/$u" ]; then plain=$((plain+1)); else none=$((none+1)); fi
done
echo "== 单元文件(共 @N@ 个): 普通文件 $plain 个, 已经是链接 $linked 个, 没有 $none 个"
echo "== $SBIN 里的副本: $(ls $SBIN/evcharge-* 2>/dev/null | wc -l) 个; $ETC 里的单元备份: $(ls $ETC/evcharge-*.bak-* $ETC/token_store.service.bak-* 2>/dev/null | wc -l) 个; $R 里的旧备份: $(ls $R/*.bak-* 2>/dev/null | wc -l) 个"
if [ -d "$OLD/venv" ]; then
  echo "== 旧虚拟环境: 解释器一行写着 $OLD/venv 的脚本 $(grep -l -F "#!$OLD/venv/bin/python" "$OLD"/venv/bin/* 2>/dev/null | wc -l) 个; $($OLD/venv/bin/mitmdump --version 2>/dev/null | head -1)"
fi
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 @MIRROR@/mitmproxy/ 2>/dev/null || echo 000)
echo "== 包源能不能访问(@MIRROR@): HTTP $code(200 才能重建虚拟环境)"
echo "== 磁盘: $(df -h "$R" | tail -1 | awk '{print "共 "$2", 已用 "$3", 可用 "$4}')"
echo "== $R 里迁移时会新建的、现在应当还没有的(下面没有输出就是都还没有):"
for p in secrets.json data conf venv systemd _migrate; do [ -e "$R/$p" ] && echo "   已经有了: $p ($(stat -c '%U:%G %a' "$R/$p"))"; done
ls -d "$R"/backup/migrate-* 2>/dev/null | sed 's/^/   上一次迁移留下的备份目录: /'
LT=$(systemctl show evcharge-renew.timer -p LastTriggerUSec --value)
if [ "$LT" = "[not set]" ]; then echo "== 续期定时器上一次触发: 还没有触发过"; else
  echo "== 续期定时器上一次触发: $LT ($(( $(date +%s) - $(date -d "$LT" +%s) )) 秒前)"; fi
for u in @SERVICES@; do printf '   %-28s %s\n' "$u" "$(systemctl is-active $u)"; done
""", {'OLD': old, 'REMOTE': s.REMOTE, 'ETC': s.ETC_SYSTEMD, 'SBIN': SBIN, 'UNITS': ' '.join(units), 'N': str(len(units)),
       'MIRROR': MIRROR, 'SERVICES': ' '.join(s.SERVICES)})


def venv_script():
    """第 1 步: 按 requirements.txt 重建虚拟环境到 /opt/evcharge/venv(这时还没有服务用它), 并核对"""
    return s.fill(r"""#!/bin/bash
# 由 tools/migrate_layout.py 生成: 按 requirements.txt 重建虚拟环境。失败时删掉新建的虚拟环境, 服务器上没有别的改动
set -u
R=@REMOTE@; F=$R/_migrate/files; V=$R/venv
die() { echo "RESULT=FAILED $1"; rm -rf "$V"; exit 1; }
rm -rf "$V"
python3 -m venv "$V" || die "建不了虚拟环境"
echo "== pip install -r requirements.txt(包源 @MIRROR@)"
"$V/bin/pip" install -q -i @MIRROR@ -r "$F/requirements.txt" 2>&1 | tail -8
rc=${PIPESTATUS[0]}
[ "$rc" = 0 ] || die "pip install 没有成功(退出码 $rc)"
"$V/bin/pip" check || die "pip check 报告了问题"
"$V/bin/pip" freeze > /tmp/evcharge_freeze.txt
grep -v -e '^#' -e '^$' "$F/requirements.txt" | sort > /tmp/evcharge_req.txt
if sort /tmp/evcharge_freeze.txt | diff /tmp/evcharge_req.txt - > /tmp/evcharge_diff.txt; then
  echo "-- pip freeze 和 requirements.txt 逐行一致($(wc -l < /tmp/evcharge_req.txt) 行)"
else
  echo "-- pip freeze 和 requirements.txt 不一致(< 只在前者里, > 只在后者里):"; cat /tmp/evcharge_diff.txt
  rm -f /tmp/evcharge_*.txt; die "pip freeze 和 requirements.txt 不一致"
fi
rm -f /tmp/evcharge_freeze.txt /tmp/evcharge_req.txt /tmp/evcharge_diff.txt
"$V/bin/mitmdump" --version | head -2
"$V/bin/mitmdump" --version | grep -q 'Mitmproxy: 10.4.2' || die "mitmdump 的版本不是 10.4.2"
# 导入的是 capture.py 用到的那几个名字(2026-12-04 第一次在服务器上运行时, 这里写的是打印 mitmproxy.__version__,
# mitmproxy 没有这个属性, 虚拟环境本身是好的却按失败处理了; 版本号上面已经用 mitmdump --version 核对过)
"$V/bin/python" -c 'from mitmproxy import ctx, http; import mitmproxy_rs, cryptography, OpenSSL; print("-- import 正常: mitmproxy.ctx、mitmproxy.http(capture.py 用到的), mitmproxy_rs, cryptography, OpenSSL")' \
  || die "venv 里 import 不成功"
n=$(grep -rIl -F '@OLD@' "$V" 2>/dev/null | wc -l)
echo "-- venv 里含 @OLD@ 字样的文本文件: $n 个(应当是 0)"
[ "$n" = 0 ] || { grep -rIl -F '@OLD@' "$V" | head -5; die "新的虚拟环境里还有旧目录的字样"; }
echo "-- venv/bin 里解释器一行写着 $V 的脚本: $(grep -l -F "#!$V/bin/python" "$V"/bin/* 2>/dev/null | wc -l) 个(旧目录里是 8 个)"
echo "-- 大小: $(du -sh "$V" | cut -f1)"
echo "RESULT=OK"
""", {'REMOTE': s.REMOTE, 'MIRROR': MIRROR, 'OLD': OLD})


def selftest_script():
    """第 1 步: 在暂存目录里跑四个自检"""
    return s.fill(r"""#!/bin/bash
# 由 tools/migrate_layout.py 生成: 在暂存目录里跑四个自检(它们只用本机回环地址和临时目录, 不读服务器上的数据和密钥)
set -u
R=@REMOTE@; F=$R/_migrate/files
die() { echo "RESULT=FAILED $1"; rm -rf "$R/_migrate" "$R/venv"; exit 1; }
cd "$F" || die "暂存目录不在了"
for t in selftest_token_store.py selftest_push.py selftest_renew.py selftest_fetch_devices.py; do
  L=/tmp/evcharge_selftest_$t.log
  python3 -I "$F/$t" > "$L" 2>&1; rc=$?
  # 四个自检每一项的结果行: 三个打印 "PASS 名字"/"FAIL 名字", selftest_push 打印 "ok 序号 名字"; 最后的摘要行(FAILED_CASES 0)不算
  echo "== $t: 退出码 $rc; 通过 $(grep -c -E '^(PASS|ok) ' "$L") 项; 失败 $(grep -c -E '^FAIL ' "$L") 项; 最后一行: $(tail -1 "$L" | cut -c1-160)"
  [ "$rc" = 0 ] || { grep -v '^ok ' "$L" | tail -25; rm -f "$L"; die "自检 $t 没有通过(已删掉暂存目录和新建的虚拟环境, 服务器恢复原状)"; }
  rm -f "$L"
done
echo "RESULT=OK"
""", {'REMOTE': s.REMOTE})


def rollback_script(name, units, old=OLD, etc=s.ETC_SYSTEMD, remote=s.REMOTE):
    """服务器上的 backup/migrate-<时间>/rollback.sh"""
    return s.fill(r"""#!/bin/bash
# 回滚目录迁移 @NAME@(由 tools/migrate_layout.py 生成): 单元文件恢复成迁移之前的普通文件, 入库的文件恢复成迁移之前
# (这一次新加的删掉), 然后重启 token_store、evcharge-mitm、evcharge-redirect 并检查。挑两次换令牌之间运行, 脚本自己会等。
# @REMOTE@/venv、secrets.json、data、conf 的副本留着不删: 旧的服务不读它们。@OLD@ 在 --finalize 之前一直原样留着
set -u
R=@REMOTE@; B=$R/backup/@NAME@; ETC=@ETC@
fail() { echo "!! 回滚之后仍然不正常: $1"; exit 1; }
@PRELUDE@
SVC="@SERVICES@"
for u in @UNITS@; do
  rm -f "$ETC/$u"
  cp -p "$B/etc-systemd/$u" "$ETC/$u"
done
systemctl daemon-reload
systemctl show evcharge-mitm -p ExecStart --no-pager | grep -q '@OLD@/' || fail "单元文件没有恢复成迁移之前的样子"
@RESTORE_PY@
wait_window || exit 1
restart_and_check
echo "已回滚(单元文件和入库的文件都恢复成迁移之前的样子, 服务已重启并检查通过)"
""", {'NAME': name, 'REMOTE': remote, 'OLD': old, 'ETC': etc, 'PRELUDE': s.PRELUDE, 'SERVICES': ' '.join(SWITCH),
       'UNITS': ' '.join(units), 'RESTORE_PY': s.fill(s.RESTORE_PY, {'REMOTE': remote, 'NAME': name})})


def switch_script(name, entries, units, old=OLD, etc=s.ETC_SYSTEMD, group=GROUP, remote=s.REMOTE, manifest_file=s.MANIFEST_FILE):
    """第 2 步: 切换(在安全窗口里)"""
    return s.fill(r"""#!/bin/bash
# 由 tools/migrate_layout.py 生成: 切换到新的目录布局(@NAME@)
set -u
OLD=@OLD@; R=@REMOTE@; ETC=@ETC@; F=$R/_migrate/files; B=$R/backup/@NAME@; V=$R/venv
die() { echo "RESULT=FAILED $1"; exit 1; }
fail() { echo "!! $1"; echo "!! 回滚到迁移之前"; bash "$B/rollback.sh"; echo "RESULT=ROLLED_BACK ($1)"; exit 1; }
# ---- 0. 条件 ----
[ -d "$OLD" ] && [ -d "$F" ] && [ -x "$V/bin/mitmdump" ] || die "$OLD、暂存目录、新的虚拟环境里有一个不在"
for p in secrets.json data conf systemd; do [ -e "$R/$p" ] && die "$R/$p 已经有了"; done
[ -e "$B" ] && die "$B 已经有了"
for u in @UNITS@; do
  { [ -f "$ETC/$u" ] && [ ! -L "$ETC/$u" ]; } || die "$ETC/$u 不是普通文件"
done
@PRELUDE@
STATE=$OLD/data/last_token.json          # 切换之前数据还在旧目录里; 复制之后换成新的位置
SVC="@SERVICES@"
# ---- 1. 单元文件先备份; 回滚脚本在改动任何东西之前写好 ----
mkdir -p "$B/etc-systemd"
for u in @UNITS@; do cp -p "$ETC/$u" "$B/etc-systemd/$u"; done
cat > "$B/rollback.sh" <<'EOF'
@ROLLBACK@
EOF
chmod 700 "$B/rollback.sh"
# ---- 2. 等安全窗口 ----
wait_window || { echo "RESULT=FAILED 没有等到安全窗口; 服务器上只有 backup/@NAME@ 里的单元文件备份和回滚脚本"; exit 1; }
date +%s > "$B/switched_at"
echo "== $(date -u '+%F %T') UTC 开始切换"
# ---- 3. 密钥: 线上 token_store.py 里写死的那个值, 写成 secrets.json ----
python3 -I - "$R" "@GROUP@" <<'PY'
import grp, json, os, re, sys
R, GROUP = sys.argv[1], sys.argv[2]
src = open(R + '/token_store.py', encoding='utf-8').read()
found = re.findall(r'^ACCESS_KEY\s*=\s*"([^"]*)"', src, re.M)
if len(found) != 1 or not re.fullmatch(r'[0-9a-f]{32}', found[0]):
    print('STOP: 线上 token_store.py 里的 ACCESS_KEY 不是预想的样子(一行、32 位十六进制)')
    sys.exit(1)
p = R + '/secrets.json'
if os.path.exists(p):
    print('STOP:', p, '已经有了')
    sys.exit(1)
with open(p, 'w', encoding='utf-8') as f:
    json.dump({'token_key': found[0]}, f, indent=2)
    f.write('\n')
os.chmod(p, 0o640)
os.chown(p, 0, grp.getgrnam(GROUP).gr_gid)
sys.path.insert(0, R + '/_migrate/files')
import access_key                                  # 暂存目录里的那一份, 和要换入的是同一个文件
access_key.FILE = p
same = access_key.load() == found[0]
print('   secrets.json 已写好(root:@GROUP@ 640), 用 access_key.py 读出来和线上文件里的值%s' % ('一致' if same else '不一致!!'))
sys.exit(0 if same else 1)
PY
[ $? = 0 ] || die "写 secrets.json 没有成功(见上面的输出; 这时除了 backup/@NAME@ 没有别的改动)"
@READ_KEY@
[ -n "$K" ] || die "读不到刚写的 secrets.json"
# ---- 4. 数据和证书: 原样复制(属主、权限不变) ----
cp -a "$OLD/data" "$R/data" && cp -a "$OLD/conf" "$R/conf" || die "复制 data、conf 没有成功(备份目录和 secrets.json 留着, 没有别的改动)"
diff -r "$OLD/data" "$R/data" > /dev/null && diff -r "$OLD/conf" "$R/conf" > /dev/null || die "复制之后和原来不一样"
echo "   data/、conf/ 已复制: $(stat -c '%U:%G %a %n' "$R/data" "$R/conf" | tr '\n' ';')"
STATE=$R/data/last_token.json
# ---- 5. 换入入库的文件 ----
@MANIFEST@
trap 'rm -f @MANIFEST_FILE@' EXIT
@INSTALL_PY@
# ---- 6. 单元文件换成链接 ----
for u in @UNITS@; do rm -f "$ETC/$u" && ln -s "$R/systemd/$u" "$ETC/$u"; done
systemctl daemon-reload
for u in @SERVICES@; do systemctl show "$u" -p ExecStart --no-pager | grep -q "$R/" || fail "systemd 读到的 $u 的启动命令里没有 $R"; done
echo "   单元文件已换成链接"
# 启动命令里写着服务器目录的那几个服务: systemd 现在读到的必须已经是新目录。前三个刚重启过; 后三个平时不运行、由定时器拉起,
# --finalize 会删掉旧目录, 所以这里就要确认 systemd 重新读取之后它们用的也是新路径(不是的话回滚, 不带着隐患往下走)
for u in @PATH_SERVICES@; do systemctl show "$u" -p ExecStart --no-pager | grep -q "$R/" || fail "systemd 读到的 $u 的启动命令里没有 $R"; done
# ---- 7. 重启并检查 ----
restart_and_check
# ---- 8. 核对 ----
echo "== 核对"
for u in @ALL_SERVICES@; do printf '   %-28s %s\n' "$u" "$(systemctl is-active $u)"; done
echo "   启用状态: $(systemctl is-enabled @UNITS@ | sort | uniq -c | tr -s ' ' | tr '\n' ';')"
echo "   /piles: $(curl -s "http://127.0.0.1:8734/piles?key=$K" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("ok=%s, %d 台" % (d.get("ok"), d.get("count", -1)))')"
T1=$(date '+%Y-%m-%d %H:%M:%S'); systemctl start evcharge-wechat-keepalive.service
echo "   keepalive: $(journalctl -u evcharge-wechat-keepalive --since "$T1" --no-pager -o cat | grep '^RESULT=' | tail -1)"
T1=$(date '+%Y-%m-%d %H:%M:%S'); systemctl start evcharge-devices.service; RC=$?
echo "   devices: 退出码 $RC; $(journalctl -u evcharge-devices --since "$T1" --no-pager -o cat | grep '^wrote' | tail -1)"
echo "   devices.json: $(stat -c '%U:%G %a, %s 字节' "$R/data/devices.json" 2>&1)"
T1=$(date '+%Y-%m-%d %H:%M:%S'); systemctl start evcharge-renew.service; RC=$?
echo "   renew: 退出码 $RC; $(journalctl -u evcharge-renew --since "$T1" --no-pager -o cat | grep '^RESULT=' | tail -1)"
if [ "$RC" != 0 ]; then
  echo "!! 切换之后服务都健康, 但经 systemd 运行的一次续期没有成功。没有自动回滚。续期和代理的日志:"
  journalctl -u evcharge-renew --since "$T1" --no-pager -o cat | tail -15 | cut -c1-200 | sed 's/^/     /'
  journalctl -u evcharge-mitm --since "$T1" --no-pager -o cat | grep -E 'capture |captured|NOT usable|Traceback|Error' | tail -6 | cut -c1-200 | sed 's/^/     /'
  echo "RESULT=SWITCHED_RENEW_FAILED"; exit 2
fi
( cd "$R" && python3 verify_capture.py 2>&1 | sed 's/^/   /' )
echo "RESULT=OK"
""", {'OLD': old, 'REMOTE': remote, 'ETC': etc, 'GROUP': group, 'NAME': name, 'PRELUDE': s.PRELUDE, 'READ_KEY': READ_KEY,
       'SERVICES': ' '.join(SWITCH), 'ALL_SERVICES': ' '.join(s.SERVICES), 'UNITS': ' '.join(units),
       'PATH_SERVICES': ' '.join(PATH_SERVICES),
       'ROLLBACK': rollback_script(name, units, old, etc, remote),
       'MANIFEST': s.manifest_block(entries, {e[0]: 'U' for e in entries}, manifest_file),
       'INSTALL_PY': s.fill(s.INSTALL_PY, {'REMOTE': remote, 'STAGING': '_migrate/files', 'NAME': name, 'MANIFEST_FILE': manifest_file}),
       'MANIFEST_FILE': manifest_file})


def finalize_script(units, old=OLD, etc=s.ETC_SYSTEMD, sbin=SBIN, remote=s.REMOTE):
    """--finalize: 归档并删掉旧的"""
    return s.fill(r"""#!/bin/bash
# 由 tools/migrate_layout.py 生成: 归档旧目录、副本、旧备份, 核对归档之后删掉
set -u
OLD=@OLD@; R=@REMOTE@; ETC=@ETC@; SBIN=@SBIN@
die() { echo "RESULT=FAILED $1"; exit 1; }
[ "$(ls -d "$R"/backup/migrate-* 2>/dev/null | wc -l)" = 1 ] || die "backup/ 里应当正好有一个 migrate-*/ 目录; 现在有 $(ls -d "$R"/backup/migrate-* 2>/dev/null | wc -l) 个"
B=$(ls -d "$R"/backup/migrate-* | sort | tail -1)
[ -f "$B/switched_at" ] || die "$B 里没有 switched_at(不是一次完成的切换留下的)"
@PRELUDE@
healthy || die "令牌服务现在不健康"
for u in @UNITS@; do [ "$(readlink -f "$ETC/$u")" = "$R/systemd/$u" ] || die "$ETC/$u 不是指向 $R/systemd/ 的链接"; done
for u in @PATH_SERVICES@; do systemctl show "$u" -p ExecStart --no-pager | grep -q "$R/" || die "systemd 读到的 $u 的启动命令里没有 $R(删掉 $OLD 之后它每次运行都会出错)"; done
[ -d "$OLD" ] || die "$OLD 已经不在了(是不是已经 finalize 过了)"
SW=$(cat "$B/switched_at")
LT=$(systemctl show evcharge-renew.timer -p LastTriggerUSec --value)
LAST=$(date -d "$LT" +%s 2>/dev/null || echo 0)
[ "$LAST" -gt "$SW" ] || die "迁移($(date -u -d "@$SW" '+%F %T') UTC)之后定时器还没有触发过续期(定时器上一次触发: $LT)"
journalctl -u evcharge-renew --since "@$((LAST - 1))" --no-pager -o cat | grep -q '^RESULT=renewed_ok' \
  || die "定时器上一次触发($(date -u -d "@$LAST" '+%F %T') UTC)的那一轮续期没有换到令牌"
echo "== 条件都满足: 迁移于 $(date -u -d "@$SW" '+%F %T') UTC; 定时器在那之后触发的续期($(date -u -d "@$LAST" '+%F %T') UTC)成功了"
umask 077                                   # 归档里有密钥、数据、证书的私钥: 只有 root 能读
python3 - "$OLD" "$R" "$SBIN" "$ETC" <<'PY'
import glob, os, shutil, sys, tarfile
OLD, R, SBIN, ETC = sys.argv[1:5]
B = sorted(glob.glob(R + '/backup/migrate-*'))[-1]
ts = os.path.basename(B)[len('migrate-'):]
items = ([OLD] + sorted(glob.glob(SBIN + '/evcharge-*'))
         + sorted(glob.glob(ETC + '/evcharge-*.bak-*')) + sorted(glob.glob(ETC + '/token_store.service.bak-*'))
         + sorted(glob.glob(R + '/*.bak-*')) + [R + '/_migrate'])
items = [p for p in items if os.path.lexists(p)]

# 删之前先查: 留下来的、会被运行或者被读到的文件里不能有还写着旧目录的(有 1 个, 删掉旧目录之后它才会坏, 那时就晚了)。
# 查的范围: 服务器目录和它的 systemd/、单元目录、sbin 目录里的脚本、单元文件、配置(.py .sh .service .timer .json),
# 不包括这次要归档删除的那些(它们当然写着旧目录), 也不包括自检(selftest_*.py 里有一项检查专门断言源码里没有旧目录的字样)和说明、模板
# (2026-12-04 加: 之前这一条只是删完之后打印一个数字, 不拦)
left = []
for d in (R, R + '/systemd', ETC, SBIN):
    for n in sorted(os.listdir(d)):
        p = os.path.join(d, n)
        if p in items or not os.path.isfile(p):
            continue
        if not n.endswith(('.py', '.sh', '.service', '.timer', '.json')) or n.startswith('selftest'):
            continue
        try:
            if OLD.encode() in open(p, 'rb').read():
                left.append(p)
        except OSError:
            pass
if left:
    print('STOP: 这些要留下来的文件里还写着旧目录 %s, 删掉它之后会出错; 什么都没有做:' % OLD)
    for p in left:
        print('   ', p)
    sys.exit(1)
print('留下来的脚本、单元文件、配置里写着旧目录的: 0 个')


def count(p):                                # 归档里的条目数: 每个文件、链接、目录各算一条
    if os.path.isdir(p) and not os.path.islink(p):
        return 1 + sum(count(os.path.join(p, n)) for n in os.listdir(p))
    return 1


want = sum(count(p) for p in items)
archive = R + '/backup/before-migrate-%s.tar.gz' % ts
if os.path.exists(archive):
    print('STOP: 归档已经在:', archive)
    sys.exit(1)
with tarfile.open(archive, 'w:gz') as t:
    for p in items:
        t.add(p, arcname=p.lstrip('/'))
with tarfile.open(archive) as t:
    got = len(t.getnames())
print('归档 %s: %d 项(磁盘上数出来的是 %d 项), %.1f MB, 权限 %o' % (archive, got, want, os.path.getsize(archive) / 1e6,
                                                    os.stat(archive).st_mode & 0o777))
if got != want:
    print('STOP: 归档里的条目数和磁盘上的不一样, 什么都没有删')
    sys.exit(1)
with tarfile.open(archive) as t:
    names = set(t.getnames())
must = [p for p in (OLD + '/capture.py', OLD + '/data/last_token.json', OLD + '/conf/mitmproxy-ca.pem') if os.path.lexists(p)]
missing = [p for p in must if p.lstrip('/') not in names]
if missing:
    print('STOP: 归档里没有这些, 什么都没有删:', missing)
    sys.exit(1)
for p in items:
    if os.path.isdir(p) and not os.path.islink(p):
        shutil.rmtree(p)
    else:
        os.remove(p)
print('已删掉 %d 处:' % len(items))
for p in items:
    print('   ', p)
PY
[ $? = 0 ] || die "归档没有成功, 什么都没有删"
echo "== $ETC、$SBIN、$R(不含 venv 和 backup)里还引用 $OLD 的文本文件(应当是 0 个): $(grep -rIl -F "$OLD" "$ETC" "$SBIN" "$R" --exclude-dir=venv --exclude-dir=backup 2>/dev/null | wc -l)"
for u in @ALL_SERVICES@; do printf '   %-28s %s\n' "$u" "$(systemctl is-active $u)"; done
echo "RESULT=OK"
""", {'OLD': old, 'REMOTE': remote, 'ETC': etc, 'SBIN': sbin, 'PRELUDE': s.PRELUDE, 'UNITS': ' '.join(units),
       'ALL_SERVICES': ' '.join(s.SERVICES), 'PATH_SERVICES': ' '.join(PATH_SERVICES)})


def run_step(title, name, script, expect_result=True):
    """跑一步, 打印输出。expect_result: 这一步的脚本最后应当打印 RESULT=…(只读的核对脚本不打印)。返回 (退出码, 输出)"""
    rc, out = s.sh(name, script)
    print(out.rstrip())
    if expect_result:
        print('== %s: 退出码 %d, %s' % (title, rc, result_of(out) or '输出里没有 RESULT(连接可能断了)'))
    return rc, out


def result_of(out):
    results = [l for l in out.splitlines() if l.startswith('RESULT=')]
    return results[-1] if results else ''


def no_leftovers():
    """/opt/evcharge 里不能有迁移才会建的东西(上次没有做完, 或者回滚过)"""
    rc, out = s.vps('run', 'for p in secrets.json data conf systemd backup/migrate-*; do [ -e %s/$p ] && echo "已经有了: $p"; done; true' % s.REMOTE)
    if '已经有了' in out:
        raise s.Stop('/opt/evcharge 里已经有迁移才会建的东西(上次没有做完, 或者回滚过):\n%s\n'
                     '看清楚是什么留下的, 处理掉之后再迁移(脚本不替你删)' % out.strip())


def step1(entries):
    """第 1 步(不影响正在运行的服务): 上传、重建虚拟环境、在暂存目录里跑四个自检。失败时服务器上的脚本自己清理, 服务器恢复原状"""
    print('== 第 1 步(不影响正在运行的服务)')
    s.vps('run', 'rm -rf %s/_migrate %s/venv' % (s.REMOTE, s.REMOTE))       # 上一次在第 1 步失败时留下的; 这时还没有服务用它们
    print('-- 上传 %d 个文件到 %s/_migrate/files' % (len(entries), s.REMOTE))
    s.upload(entries, s.REMOTE + '/_migrate/files')
    rc, out = run_step('重建虚拟环境', 'migrate_venv', venv_script())
    if result_of(out) != 'RESULT=OK':
        failed = result_of(out).startswith('RESULT=FAILED')
        if failed:
            s.vps('run', 'rm -rf %s/_migrate' % s.REMOTE, check=False)
        raise s.Stop('重建虚拟环境没有成功(见上面的输出)。%s' % (
            '暂存目录和新建的虚拟环境已删掉, 服务器恢复原状' if failed else
            '输出里没有 RESULT: 连接可能断了, 重连后先看 /tmp/evcharge_migrate_venv_*.sh.log 和 .rc, 弄清楚之前不要重跑'))
    rc, out = run_step('在服务器上跑四个自检', 'migrate_selftest', selftest_script())
    if result_of(out) != 'RESULT=OK':
        raise s.Stop('自检没有全部通过(见上面的输出)。%s' % (
            '脚本已删掉暂存目录和新建的虚拟环境, 服务器恢复原状' if result_of(out).startswith('RESULT=FAILED') else
            '输出里没有 RESULT: 连接可能断了, 重连后先看 /tmp/evcharge_migrate_selftest_*.sh.log 和 .rc'))


def prepare(entries):
    """--prepare: 只做第 1 步, 做完把暂存目录和新建的虚拟环境删掉, 服务器恢复原状。
    用意: 第 1 步的两段脚本(重建虚拟环境、跑自检)在演练里是被假的 venv、假的 mitmdump 顶替的, 没有真的执行过;
    2026-12-04 第一次迁移就停在了其中一处笔误上(mitmproxy.__version__)。正式迁移之前先用它在服务器上真跑一遍, 和 --run 走的是同一段代码"""
    no_leftovers()
    step1(entries)
    rc, out = s.vps('run', 'rm -rf %s/_migrate %s/venv; for p in _migrate venv; do [ -e %s/$p ] && echo "还在: $p"; done; true'
                    % (s.REMOTE, s.REMOTE, s.REMOTE))
    if '还在' in out:
        raise s.Stop('第 1 步做完了, 但暂存目录和新建的虚拟环境没有删干净(它们不影响正在运行的服务; 看清楚之后再处理):\n' + out.strip())
    print('== 第 1 步在服务器上通过了(上传、重建虚拟环境、四个自检)。暂存目录和新建的虚拟环境已删掉, 服务器恢复原状。\n'
          '   正式迁移(python -I tools/migrate_layout.py --run)时会用同一段代码重新做一遍第 1 步, 然后切换')


def migrate(entries, units):
    no_leftovers()
    step1(entries)
    name = 'migrate-' + time.strftime('%Y%m%d-%H%M%S')
    rollback_cmd = 'python -I tools/vps.py run "bash %s/backup/%s/rollback.sh"' % (s.REMOTE, name)
    print('== 第 2 步: 切换(在安全窗口里, 最多等 15 分钟)')
    rc, out = run_step('切换', 'migrate_switch', switch_script(name, entries, units))
    r = result_of(out)
    if r == 'RESULT=OK':
        print('== 迁移完成。旧的 /opt/mitm 原样留着; 观察一个续期周期之后归档并删掉它: python -I tools/migrate_layout.py --finalize')
        print('回滚(挑两次换令牌之间, 脚本自己会等):\n  %s' % rollback_cmd)
    elif r.startswith('RESULT=ROLLED_BACK'):
        print('== 切换之后检查没有通过, 已经自动回滚到迁移之前的样子。回滚脚本还在:\n  %s\n需要排查原因, 见上面的输出' % rollback_cmd)
        sys.exit(1)
    elif r == 'RESULT=SWITCHED_RENEW_FAILED':
        print('== 已经切换到新的目录布局, 重启后的检查通过; 但经 systemd 运行的一次续期没有成功, 没有自动回滚。回滚命令:\n  %s' % rollback_cmd)
        sys.exit(2)
    elif r.startswith('RESULT=FAILED'):
        print('== 切换停在改动之前或改动到一半(见上面的输出)。backup/%s/ 里是单元文件的备份和回滚脚本' % name)
        sys.exit(1)
    else:
        print('!! 输出里没有 RESULT: 连接可能断了, 服务器上的脚本会继续跑完。重连后先看 '
              '/tmp/evcharge_migrate_switch_*.sh.log 和 .rc, 弄清楚之前不要重跑。回滚命令(需要时):\n  %s' % rollback_cmd)
        sys.exit(1)


def finalize(entries, units):
    rc, out = run_step('归档并删掉旧的', 'migrate_finalize', finalize_script(units))
    if result_of(out) != 'RESULT=OK':
        sys.exit(1)
    print('== 最后再核对一遍服务器和仓库是否一致:')
    res = s.check(entries)
    sys.exit(0 if not res['bad'] else 1)


def main():
    mode = sys.argv[1:]
    if mode not in ([], ['--prepare'], ['--run'], ['--finalize']):
        print(__doc__)
        sys.exit(2)
    try:
        head, dirty, st = s.git_state()
        if dirty:
            raise s.Stop('server/ 里有没提交的改动, 不部署。先提交(或者撤掉):\n' + st)
        entries = s.manifest()
        units = [rel[len('systemd/'):] for rel, _, _ in entries if rel.startswith('systemd/')]
        print('== 本机: 提交 %s; server/ 下入库的文件 %d 个(其中单元文件 %d 个), 没有未提交的改动' % (head, len(entries), len(units)))
        rc, out = run_step('迁移的条件(只读)', 'migrate_check', check_script(units), expect_result=False)
        if rc != 0:
            raise s.Stop('服务器上的核对脚本没有跑完')
        res = s.check(entries)
        plain = [r for r, n in res['units'] if n == '不是链接']
        if not mode:
            if len(plain) == len(units):
                print('结论: 是迁移之前的样子, 可以迁移(python -I tools/migrate_layout.py --run)')
            elif not res['bad_links']:
                print('结论: 已经迁移过了(单元文件都是链接); 日常的改动用 python -I tools/sync_server.py')
            else:
                print('结论: 单元文件的状态既不是"迁移之前"也不是"迁移之后", 要看上面的输出')
            sys.exit(0)
        if mode in (['--run'], ['--prepare']):
            if len(plain) != len(units):
                raise s.Stop('%d 个单元文件里只有 %d 个是普通文件: 不是迁移之前的状态, 不迁移' % (len(units), len(plain)))
            if mode == ['--prepare']:
                prepare(entries)
            else:
                migrate(entries, units)
        else:
            if res['bad_links']:
                raise s.Stop('单元文件还不都是指向 /opt/evcharge/systemd/ 的链接, 还没有迁移')
            finalize(entries, units)
    except s.Stop as e:
        print('STOP: %s' % e)
        sys.exit(2)


if __name__ == '__main__':
    main()
