#!/bin/bash
# 部署"续期定时器从每 5 分钟改成每 20 分钟"(2026-11-30, 见契约文档第二十二节)。
# 只换定时器文件(/etc/systemd/system/evcharge-renew.timer 和 /opt/mitm 里那一份), 不改续期脚本, 不重启任何服务。
# 新文件先上传到 /opt/mitm/_staging/evcharge-renew.timer。
#   不带参数: 只核对(显示线上文件与暂存文件的差异), 不改动任何东西
#   --run:    等正在运行的这一次续期结束 -> 备份 -> 换文件 -> 重新加载 -> 重启定时器 -> 核对生效的间隔
# 退出码: 0 成功(或只核对); 1 没做成(线上文件未改动, 或者已恢复备份)
set -u
STG=/opt/mitm/_staging/evcharge-renew.timer
LIVE=/etc/systemd/system/evcharge-renew.timer
COPY=/opt/mitm/evcharge-renew.timer
UNIT=evcharge-renew.timer
stop() { echo "STOP: $1"; exit 1; }

echo "=== 0. 部署前"
[ -f "$STG" ] || stop "暂存文件不存在: 先上传 $STG"
grep -q $'\r' "$STG" && stop "暂存文件里有 Windows 换行符"
grep -q '^OnUnitActiveSec=20min$' "$STG" || stop "暂存文件里没有 OnUnitActiveSec=20min 这一行"
[ -f "$LIVE" ] || stop "线上找不到 $LIVE"
echo "线上: $(grep '^OnUnitActiveSec' "$LIVE")   暂存: $(grep '^OnUnitActiveSec' "$STG")"
echo "差异(线上 -> 新):"
diff "$LIVE" "$STG" | sed 's/^/   /'
[ "${1:-}" = "--run" ] || { echo "只核对了条件, 没有做修改。加 --run 执行"; exit 0; }

echo "=== 1. 等正在运行的这一次续期结束(不动续期服务本身)"
for i in $(seq 1 90); do [ "$(systemctl is-active evcharge-renew.service)" != active ] && break; sleep 1; done
[ "$(systemctl is-active evcharge-renew.service)" != active ] || stop "续期服务一直在运行, 没有换。线上文件未改动"

echo "=== 2. 备份、换文件"
STAMP=$(date +%Y%m%d-%H%M%S)
cp -p "$LIVE" "$LIVE.bak-$STAMP" || stop "备份失败, 线上文件未改动"
install -o root -g root -m 644 "$STG" "$LIVE" || stop "安装 $LIVE 失败(备份在 $LIVE.bak-$STAMP)"
install -o root -g root -m 644 "$STG" "$COPY" || stop "安装 $COPY 失败(备份在 $LIVE.bak-$STAMP)"

echo "=== 3. 重新加载、重启定时器"
systemctl daemon-reload || stop "daemon-reload 失败(备份在 $LIVE.bak-$STAMP)"
systemctl restart "$UNIT" || stop "重启定时器失败(备份在 $LIVE.bak-$STAMP)"

echo "=== 4. 核对"
# 生效的间隔以 systemd 报出来的为准: 新一些的版本打印成 OnUnitActiveUSec=20min, 旧的打印成 OnUnitActiveSec=20min
ACTIVE=$(systemctl is-active "$UNIT")
LOADED=$(systemctl show "$UNIT" -p TimersMonotonic --value)
echo "定时器: $ACTIVE"
echo "生效的设置: $LOADED"
systemctl list-timers "$UNIT" --no-pager | head -2
if [ "$ACTIVE" != active ] || ! echo "$LOADED" | grep -qE 'OnUnitActiveU?Sec=20min'; then
    cp -p "$LIVE.bak-$STAMP" "$LIVE"; cp -p "$LIVE.bak-$STAMP" "$COPY"
    systemctl daemon-reload; systemctl restart "$UNIT"
    echo "回滚后: 定时器=$(systemctl is-active "$UNIT")  $(systemctl show "$UNIT" -p TimersMonotonic --value)"
    stop "新设置没有生效, 已恢复备份"
fi
echo "回滚命令: cp -p $LIVE.bak-$STAMP $LIVE && cp -p $LIVE.bak-$STAMP $COPY && systemctl daemon-reload && systemctl restart $UNIT"
rm -f "$STG"
echo DONE
