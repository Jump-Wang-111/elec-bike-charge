#!/bin/bash
# 部署续期控制器(2026-11-30, 契约文档第二十二节): 用 renew.py 取代 evcharge-renew.sh。
#   /opt/mitm/renew.py            定期更换: 定时器每触发一次就换一次令牌; 失败后马上重试两次; 区分网络波动和真故障;
#                                 没截到时自动检查小程序包里的接口地址; 发通知邮件
#   /opt/mitm/netcheck.py         本机能不能上网、平台通不通(以 mitm 用户的身份运行)
#   /opt/mitm/platform_check.py   读最新小程序包里的接口地址和配置比; 变了就改配置、重装拦截规则
#   /opt/mitm/notify.py           发通知邮件(账号在 /opt/evcharge/notify.json, 只有 root 能读)
#   /opt/mitm/poke.sh             只负责"点开小程序"并报告结果(读日志的部分移到了 renew.py)
#   /etc/systemd/system/evcharge-renew.service    ExecStart 改为 renew.py, TimeoutStartSec=10min
#   /opt/mitm/selftest_renew.py  selftest_push.py  自检
# 旧脚本的两份副本(/usr/local/sbin/evcharge-renew.sh、/opt/mitm/evcharge-renew.sh)删除, 备份保留。
# 依赖旧脚本的 /opt/mitm/run_poke_test.sh 删除, 不备份(里面有写死的密钥); 手动运行一次续期改用 systemctl start evcharge-renew.service。
# 前提: deploy_read_platform_conf.sh 已经部署过(新的 push_token.py、capture.py、platform_addr.py)。
# 新文件先上传到 /opt/mitm/_staging; 线上的 capture.py、push_token.py、platform_addr.py 也传一份(自检要用, 必须和线上相同)。
# 顺序: 核对 -> 只读检查(小程序包里的地址、连通性)和自检 -> 等正在运行的续期结束、停定时器 -> 备份 -> 换入
#   -> 经 systemd 运行一次(会真的换一次令牌) -> 核对 -> 启动定时器。换入之后失败就回滚。
#   不带参数: 只核对、只读检查、自检, 不改动任何东西
#   --run:   执行
# 退出码: 0 成功(或只核对); 1 没做成
set -u
STG=/opt/mitm/_staging
M=/opt/mitm
UNIT=/etc/systemd/system/evcharge-renew.service
NEW="renew.py netcheck.py platform_check.py notify.py poke.sh selftest_renew.py selftest_push.py"   # 装到 /opt/mitm
SAME="capture.py push_token.py platform_addr.py"                                                    # 自检要用, 不重装, 必须和线上的相同
OLD="/usr/local/sbin/evcharge-renew.sh /opt/mitm/evcharge-renew.sh"
NEW_DST=""
for f in $NEW; do NEW_DST="$NEW_DST $M/$f"; done
stop() { echo "STOP: $1"; exit 1; }

echo "== 0. 部署前: 核对暂存文件"
for f in $NEW $SAME evcharge-renew.service; do
    [ -f "$STG/$f" ] || stop "暂存目录里没有 $f"
    grep -q $'\r' "$STG/$f" && stop "$f 里有 Windows 换行符"
done
for f in renew.py netcheck.py platform_check.py notify.py selftest_renew.py selftest_push.py $SAME; do
    python3 -m py_compile "$STG/$f" || stop "$f 语法检查失败"
done
rm -rf "$STG/__pycache__"
bash -n "$STG/poke.sh" || stop "poke.sh 语法检查失败"
for f in $SAME; do
    cmp -s "$STG/$f" "$M/$f" || stop "暂存的 $f 和线上的不一样: 自检必须用和线上相同的文件"
done
python3 -c "import sys; sys.path.insert(0, '$M'); import push_token; sys.exit(0 if hasattr(push_token, 'peek_state') else 1)" \
    || stop "线上的 push_token.py 还是旧的(先运行 deploy_read_platform_conf.sh)"
K1=$(sed -n 's/^ACCESS_KEY = "\([0-9a-f]*\)".*/\1/p' /opt/evcharge/token_store.py)
[ -n "$K1" ] || stop "读不到令牌服务的密钥(/opt/evcharge/token_store.py 里没有 ACCESS_KEY)"
K2=$(python3 -c "import json; print(json.load(open('/opt/evcharge/notify.json'))['password'])") || stop "读不到发信配置 /opt/evcharge/notify.json"
grep -rqF -- "$K1" "$STG" && stop "暂存的文件里有令牌服务的密钥, 不部署"
grep -rqF -- "$K2" "$STG" && stop "暂存的文件里有邮箱密码, 不部署"
python3 -c "import json; o = json.load(open('/opt/evcharge/notify.json')); assert all(o.get(k) for k in ('smtp_host', 'smtp_port', 'user', 'password', 'to'))" \
    || stop "发信配置 /opt/evcharge/notify.json 里缺字段"
[ -x /usr/local/sbin/evcharge-iptables.sh ] || stop "规则脚本 /usr/local/sbin/evcharge-iptables.sh 不可执行(platform_check.py --apply 要用它)"
echo "   暂存文件语法正确, 里面没有密钥、邮箱密码; 发信配置齐全"
echo "   线上的续期服务单元:"; systemctl cat evcharge-renew.service | grep -E '^ExecStart|^TimeoutStartSec' | sed 's/^/     /'
echo "   定时器: $(systemctl is-active evcharge-renew.timer); 上一次换令牌在 $(python3 -c "import json,time; d=json.load(open('$M/data/last_token.json')); print(int(time.time()-d['ts']/1000))") 秒前"

echo "== 1. 只读检查和自检(暂存的副本, 不改动任何东西)"
OUT=$(python3 "$STG/platform_check.py" 2>&1); RC=$?
echo "   自动检查地址: $OUT"
if [ $RC -ne 0 ] || ! echo "$OUT" | grep -q '"changed": false'; then
    stop "小程序包里的接口地址和配置里的不一样, 或者读不出来(见上)。先处理这件事, 再换续期脚本"
fi
OUT=$(runuser -u mitm -- /usr/bin/python3 "$STG/netcheck.py" 2>&1); RC=$?
echo "   连通性检查: $OUT"
echo "$OUT" | grep -q '"internet": "ok"' && echo "$OUT" | grep -q '"platform": "ok"' || stop "现在本机不能上网, 或者平台不通(见上)。先不要换续期脚本"
OUT=$(python3 "$STG/selftest_renew.py" 2>&1); RC=$?
echo "   selftest_renew.py: $(echo "$OUT" | tail -n 1) (退出码 $RC)"
if [ $RC -ne 0 ]; then echo "部署停止: selftest_renew.py 没有通过"; echo "$OUT" | grep '^FAIL' | sed 's/^/   /'; exit 1; fi
OUT=$(python3 "$STG/selftest_push.py" 2>&1); RC=$?
echo "   selftest_push.py: $(echo "$OUT" | tail -n 1) (退出码 $RC)"
if [ $RC -ne 0 ]; then echo "部署停止: selftest_push.py 没有通过"; echo "$OUT" | tail -n 8 | sed 's/^/   /'; exit 1; fi
rm -rf "$STG/__pycache__"
[ "${1:-}" = "--run" ] || { echo "只做了核对、只读检查和自检, 没有改动任何东西。加 --run 执行"; exit 0; }

echo "== 2. 等正在运行的这一次续期结束, 停定时器(换入期间不触发)"
idle() { s=$(systemctl is-active evcharge-renew.service); [ "$s" != active ] && [ "$s" != activating ]; }   # 一次性服务运行中是 activating
for i in $(seq 1 300); do
    idle && break
    sleep 1
done
idle || stop "续期服务 5 分钟后仍在运行, 没有换。服务器未改动"
systemctl stop evcharge-renew.timer || stop "停不下 evcharge-renew.timer。服务器未改动"
TIMER_STOPPED=1
on_exit() {
    if [ "${TIMER_STOPPED:-0}" = 1 ]; then systemctl start evcharge-renew.timer; echo "   定时器已重新启动: $(systemctl is-active evcharge-renew.timer)"; fi
}
trap on_exit EXIT

echo "== 3. 备份"
STAMP=$(date +%Y%m%d-%H%M%S)
for f in $UNIT $M/poke.sh $OLD; do
    if [ -f "$f" ]; then
        cp -p "$f" "$f.bak-$STAMP" || stop "备份 $f 失败。服务器未改动(定时器会由 on_exit 重新启动)"
    fi
done
for f in $NEW_DST; do
    if [ -f "$f" ]; then cp -p "$f" "$f.bak-$STAMP" || stop "备份 $f 失败。服务器未改动"; fi
done
echo "   备份后缀: .bak-$STAMP"

rollback() {
    echo "!! 回滚到部署之前的状态"
    for f in $UNIT $M/poke.sh $OLD $NEW_DST; do
        if [ -f "$f.bak-$STAMP" ]; then cp -p "$f.bak-$STAMP" "$f"; else rm -f "$f"; fi
    done
    systemctl daemon-reload
    echo "   已恢复旧的续期脚本、poke.sh 和服务单元"
}
die() { echo "部署失败: $*"; rollback; exit 1; }

echo "== 4. 换入"
for f in $NEW; do
    install -o root -g root -m 644 "$STG/$f" "$M/.$f.new" && mv -f "$M/.$f.new" "$M/$f" || die "安装 $f 失败"
done
for f in $NEW; do
    cmp -s "$STG/$f" "$M/$f" || die "换入后的 $f 和暂存的不一致"
done
install -o root -g root -m 644 "$STG/evcharge-renew.service" "$UNIT.new" && mv -f "$UNIT.new" "$UNIT" || die "装服务单元失败"
systemctl daemon-reload || die "systemctl daemon-reload 失败"
rm -f $OLD /opt/mitm/run_poke_test.sh
echo "   systemd 读到的服务单元:"; systemctl cat evcharge-renew.service | grep -E '^ExecStart|^TimeoutStartSec' | sed 's/^/     /'
systemctl show evcharge-renew.service -p ExecStart | grep -q '/opt/mitm/renew.py' || die "systemd 读到的服务单元还是旧的"

echo "== 5. 经 systemd 运行一次(定时器每触发一次就换一次令牌, 所以这里会真的换一次)"
T0=$(date -u '+%Y-%m-%d %H:%M:%S')
systemctl start evcharge-renew.service; RC=$?
journalctl -u evcharge-renew --since "$T0" --no-pager -o short-iso | sed -E 's/^[^ ]+ [^ ]+ [^ ]+ [^ ]+: //' | cut -c1-220 | sed 's/^/   /'
echo "   退出码 $RC  $(systemctl show evcharge-renew.service -p Result -p ExecMainStatus | tr '\n' ' ')"
journalctl -u evcharge-renew --since "$T0" --no-pager -o cat | grep -q '^RESULT=renewed_ok' || die "新的续期控制器这一次没有换到令牌(见上面的输出)"

echo "== 6. 核对"
echo "-- 代理日志(这一次换令牌)"
journalctl -u evcharge-mitm --since "$T0" --no-pager -o cat | grep -E 'capture |captured|NOT usable' | tail -n 6 | cut -c1-200 | sed 's/^/   /'
echo "-- 用令牌服务里的令牌查一次充电桩(输出打码)"
python3 "$M/verify_capture.py" 2>&1 | sed 's/^/   /'
echo "-- last_token.json(令牌打码)"
python3 - <<'PY'
import json
d = json.load(open('/opt/mitm/data/last_token.json'))
print('  ', {k: (v[:4] + '…' if isinstance(v, str) and k in ('openId', 'authorization') else v) for k, v in d.items()})
PY
echo "-- 各个服务"
for u in evcharge-mitm token_store evcharge-wechat evcharge-renew evcharge-devices.timer; do
    printf '   %-22s %s\n' "$u" "$(systemctl is-active $u)"
done
systemctl start evcharge-renew.timer; TIMER_STOPPED=0
echo "-- 定时器(定时器一启动就会立刻触发一次续期: 单元里的 OnBootSec=3min 早已过去。等它跑完再打印)"
T1=$(date -u '+%Y-%m-%d %H:%M:%S')
RES=""
for i in $(seq 1 150); do
    # 只认 T1 之后"开始"的那一次运行: 第 5 步手动那一次的 RESULT 行和定时器触发几乎是同一秒, 不能拿来充数
    RES=$(journalctl -u evcharge-renew --since "$T1" --no-pager -o cat | awk '/Starting evcharge token renewal/ {s = 1} s && /^RESULT=/ {print; exit}')
    [ -n "$RES" ] && break
    sleep 1
done
echo "   定时器触发的这一次: ${RES:-150 秒内没有看到它结束}"
systemctl list-timers evcharge-renew.timer --no-pager | sed -n '1,2p' | cut -c1-140 | sed 's/^/   /'
echo "-- 旧脚本还在的个数(应为 0): $(ls $OLD 2>/dev/null | wc -l)"
echo "== 部署完成 $(date -u +%T)"
echo "回滚命令: for f in $UNIT $M/poke.sh $OLD $NEW_DST; do if [ -f \$f.bak-$STAMP ]; then cp -p \$f.bak-\$f \$f; else rm -f \$f; fi; done && systemctl daemon-reload && systemctl restart evcharge-renew.timer"
rm -rf "$STG"
echo DONE
