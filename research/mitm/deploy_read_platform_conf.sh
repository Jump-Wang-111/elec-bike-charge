#!/bin/bash
# 部署"所有访问平台的脚本都从配置文件读接口地址"(2026-11-30, 契约文档第二十二节)里与代理、推送有关的一批:
#   /opt/mitm/platform_addr.py      读 /opt/evcharge/platform.json(这一版放行"本机回环地址上的 http", 自检要用)
#   /opt/mitm/capture.py            验证时出了网络错误的令牌(probe_code 是 ERR), 推送线程每 RETRY_SEC 秒重新验证一次
#   /opt/mitm/push_token.py         密钥改为运行时从 /opt/evcharge/token_store.py 读(文件里不再有密钥); 新增 peek_state、set_probe_result
#   /opt/mitm/fetch_devices.py      接口地址从配置读
#   /opt/mitm/selftest_push.py  selftest_fetch_devices.py  verify_capture.py  diag_user.py  diag_location.py
# renew.py 只是为了在服务器上跑 selftest_push.py 才一起上传的, 这一部署不装它(装它的是 deploy_renew_controller.sh)。
# dump_nearby.sh、probe_location.sh、deploy_devices.sh、deploy_gids.sh 只在暂存目录里运行, 服务器上不装副本。
#
# 新文件先上传到 /opt/mitm/_staging。顺序: 核对暂存文件 -> 在服务器上跑自检(只用暂存的副本和模拟的令牌服务)
#   -> 等安全窗口 -> 备份 -> 换入 -> 以 mitm 用户的身份推一次 -> 重启代理程序 -> 验证。
# 换入之后, 与代理、推送有关的任何一步失败都回滚到部署之前的状态。令牌服务(token_store)不重启、不改动。
#   不带参数: 只核对、跑自检, 不改动任何东西
#   --run:   执行
# 退出码: 0 成功(或只核对); 1 没做成
set -u
STG=/opt/mitm/_staging
M=/opt/mitm
STATE=$M/data/last_token.json
FILES="platform_addr.py capture.py push_token.py fetch_devices.py selftest_push.py selftest_fetch_devices.py verify_capture.py diag_user.py diag_location.py"
stop() { echo "STOP: $1"; exit 1; }
age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$STATE'))['ts']/1000))"; }

echo "== 0. 部署前: 核对暂存文件"
for f in $FILES renew.py; do
    [ -f "$STG/$f" ] || stop "暂存目录里没有 $f"
    grep -q $'\r' "$STG/$f" && stop "$f 里有 Windows 换行符"
    python3 -m py_compile "$STG/$f" || stop "$f 语法检查失败"
done
rm -rf "$STG/__pycache__"
K1=$(sed -n 's/^ACCESS_KEY = "\([0-9a-f]*\)".*/\1/p' /opt/evcharge/token_store.py)
[ -n "$K1" ] || stop "读不到令牌服务的密钥(/opt/evcharge/token_store.py 里没有 ACCESS_KEY)"
K2=$(python3 -c "import json; print(json.load(open('/opt/evcharge/notify.json'))['password'])") || stop "读不到发信配置 /opt/evcharge/notify.json"
grep -rqF -- "$K1" "$STG" && stop "暂存的文件里有令牌服务的密钥, 不部署"
grep -rqF -- "$K2" "$STG" && stop "暂存的文件里有邮箱密码, 不部署"
echo "   暂存文件里没有令牌服务的密钥、邮箱密码; 语法检查通过"
[ -f /opt/evcharge/platform.json ] || stop "/opt/evcharge/platform.json 不在(先运行 deploy_platform_addr.sh)"
echo "   配置里的平台: $(python3 "$STG/platform_addr.py" api_base 2>&1)"
echo "   服务: mitm=$(systemctl is-active evcharge-mitm) renew.timer=$(systemctl is-active evcharge-renew.timer) devices.timer=$(systemctl is-active evcharge-devices.timer) token_store=$(systemctl is-active token_store)"
echo "   上一次换令牌在 $(age) 秒前"
echo "   线上和新的文件的散列(前 16 位):"
for f in $FILES; do
    if [ -f "$M/$f" ]; then printf '   线上 %s  %s\n' "$(sha256sum "$M/$f" | cut -c1-16)" "$f"; else printf '   线上 (还没有)      %s\n' "$f"; fi
    printf '   新的 %s  %s\n' "$(sha256sum "$STG/$f" | cut -c1-16)" "$f"
done

echo "== 1. 在服务器上跑自检(暂存的副本 + 模拟的令牌服务, 不碰线上的文件)"
OUT=$(python3 "$STG/selftest_push.py" 2>&1); RC=$?
echo "   selftest_push.py: $(echo "$OUT" | tail -n 1) (退出码 $RC)"
[ $RC -eq 0 ] || { echo "部署停止: selftest_push.py 没有通过"; echo "$OUT" | tail -n 12 | sed 's/^/   /'; exit 1; }
OUT=$(python3 "$STG/selftest_fetch_devices.py" "$STG/fetch_devices.py" 2>&1); RC=$?
echo "   selftest_fetch_devices.py: $(echo "$OUT" | tail -n 1) (退出码 $RC)"
[ $RC -eq 0 ] || { echo "部署停止: selftest_fetch_devices.py 没有通过"; echo "$OUT" | tail -n 12 | sed 's/^/   /'; exit 1; }
rm -rf "$STG/__pycache__"
[ "${1:-}" = "--run" ] || { echo "只核对了条件、跑了自检, 没有改动线上的文件。加 --run 执行"; exit 0; }

echo "== 2. 等安全窗口: 续期服务、位置表拉取都没在运行, 上一次换令牌在 60~780 秒之前(离下一次定期更换至少 7 分钟)"
idle() { s=$(systemctl is-active "$1"); [ "$s" != active ] && [ "$s" != activating ]; }   # 一次性服务运行中的状态是 activating, 不只是 active
in_window() {
    idle evcharge-renew && idle evcharge-devices && [ "$(age)" -ge 60 ] && [ "$(age)" -le 780 ]
}
for i in $(seq 1 61); do
    if in_window; then break; fi
    echo "   $(date -u +%T) 上次换令牌 $(age) 秒前, renew=$(systemctl is-active evcharge-renew) devices=$(systemctl is-active evcharge-devices); 等 15 秒"
    sleep 15
done
in_window || stop "15 分钟内没有等到安全窗口, 线上的文件没有动"
echo "   $(date -u +%T) 进入安全窗口, 上次换令牌 $(age) 秒前"

echo "== 3. 备份"
STAMP=$(date +%Y%m%d-%H%M%S)
for f in $FILES; do
    if [ -f "$M/$f" ]; then
        cp -p "$M/$f" "$M/$f.bak-$STAMP" || stop "备份 $f 失败。线上的文件没有动"
    fi
done
echo "   备份: $M/<文件名>.bak-$STAMP"

rollback() {
    echo "!! 回滚到部署之前的状态"
    for f in $FILES; do
        if [ -f "$M/$f.bak-$STAMP" ]; then cp -p "$M/$f.bak-$STAMP" "$M/$f"; else rm -f "$M/$f"; fi
    done
    systemctl restart evcharge-mitm; sleep 3
    echo "   已恢复部署之前的文件, 代理程序: $(systemctl is-active evcharge-mitm)"
}
die() { echo "部署失败: $*"; rollback; exit 1; }

echo "== 4. 换入"
in_window || die "换入之前安全窗口已经过了"
for f in $FILES; do
    install -o root -g root -m 644 "$STG/$f" "$M/.$f.new" && mv -f "$M/.$f.new" "$M/$f" || die "安装 $f 失败"
done
for f in $FILES; do
    [ "$(sha256sum "$STG/$f" | cut -d' ' -f1)" = "$(sha256sum "$M/$f" | cut -d' ' -f1)" ] || die "换入后的 $f 和暂存的文件不一致"
done
echo "   $(date -u +%T) 已换入 $(echo $FILES | wc -w) 个文件, 散列与暂存的一致"

echo "== 5. 新的 push_token.py 以 mitm 用户的身份运行一次(令牌没有换, 预期\"已经推送过\")"
OUT=$(runuser -u mitm -- /usr/bin/python3 "$M/push_token.py" 2>&1); RC=$?
echo "   $OUT (退出码 $RC)"
[ $RC -eq 0 ] || die "push_token.py 以 mitm 用户的身份运行失败"

echo "== 6. 重启代理程序(新的 capture.py 要重启才生效)"
T0=$(date -u '+%Y-%m-%d %H:%M:%S')
systemctl restart evcharge-mitm || die "重启 evcharge-mitm 失败"
for i in $(seq 1 25); do
    if journalctl -u evcharge-mitm --since "$T0" --no-pager | grep -qE '\[capture [0-9:]+\] (已经推送过|推送成功)'; then break; fi
    sleep 1
done
[ "$(systemctl is-active evcharge-mitm)" = active ] || die "evcharge-mitm 没有处在运行状态"
journalctl -u evcharge-mitm --since "$T0" --no-pager | grep -E '\[capture ' | tail -3 | sed -E 's/^.*mitmdump\[[0-9]*\]: //; s/^/   /'
journalctl -u evcharge-mitm --since "$T0" --no-pager | grep -qE '\[capture [0-9:]+\] (已经推送过|推送成功)' || die "代理程序启动后没有看到推送线程的输出"

echo "== 7. 验证"
echo "-- 各个服务"
for u in evcharge-mitm token_store evcharge-wechat evcharge-renew.timer evcharge-devices.timer; do
    printf '   %-22s %s\n' "$u" "$(systemctl is-active $u)"
done
echo "-- 用令牌服务里的令牌查一次充电桩(新的 platform_addr.py、push_token.py; 输出打码)"
OUT=$(python3 "$M/verify_capture.py" 2>&1); RC=$?
echo "$OUT" | sed 's/^/   /'
echo "$OUT" | grep -q "读不到令牌服务的密钥" && die "新的 push_token.py 读不到令牌服务的密钥"
[ $RC -eq 0 ] || echo "   (verify_capture.py 退出码 $RC: 见上面的输出。它查的是平台, 平台那边的原因不算部署的问题)"
echo "-- 位置表拉取跑一次(新的 fetch_devices.py 以 mitm 用户的身份从配置读地址)"
systemctl start evcharge-devices.service; DRC=$?
echo "   退出码 $DRC  $(systemctl show evcharge-devices.service -p Result -p ExecMainStatus | tr '\n' ' ')"
journalctl -u evcharge-devices --since '-3min' --no-pager -o cat | tail -n 7 | sed 's/^/   /'
echo "-- last_token.json(令牌打码)"
python3 - <<'PY'
import json
d = json.load(open('/opt/mitm/data/last_token.json'))
print('  ', {k: (v[:4] + '…' if isinstance(v, str) and k in ('openId', 'authorization') else v) for k, v in d.items()})
PY
echo "-- 文件的所有者"
stat -c '   %U:%G %a %n' "$M"/capture.py "$M"/push_token.py "$M"/fetch_devices.py "$M"/platform_addr.py "$M"/data/last_token.json
if [ $DRC -ne 0 ]; then
    echo "STOP: 代理和推送已经验证通过, 新文件保持装着(没有回滚); 但位置表拉取这一次没有成功, 请看上面的输出。"
    echo "回滚命令: for f in $FILES; do if [ -f $M/\$f.bak-$STAMP ]; then cp -p $M/\$f.bak-$STAMP $M/\$f; else rm -f $M/\$f; fi; done && systemctl restart evcharge-mitm"
    exit 1
fi
echo "== 部署完成 $(date -u +%T)"
echo "回滚命令: for f in $FILES; do if [ -f $M/\$f.bak-$STAMP ]; then cp -p $M/\$f.bak-$STAMP $M/\$f; else rm -f $M/\$f; fi; done && systemctl restart evcharge-mitm"
rm -rf "$STG"
echo DONE
