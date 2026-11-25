#!/bin/bash
# 让充电小程序重新走一遍 显示 -> wx.login -> userAuthorization.do (响应由 mitmproxy 捕获)。
# 每次先关掉其他窗口, 再从主窗口全局搜索的"最近使用的小程序"重新打开。
# 条目位置每次在截图里定位(面板布局不固定), 见 find_mp_icon.py。
# Xvfb 上没有窗口管理器: 焦点靠鼠标点击取得, 输入走 XTEST(不带 --window)。
set -u
export DISPLAY=:99
shot() { import -window root "$1"; }
wins() { for w in $(xdotool search --onlyvisible --name '.'); do xdotool getwindowname $w; done | grep -v '^$' | sort | tr '\n' ','; }

# 退出码: 0=已触发; 1=找不到微信窗口; 2=搜索面板里找不到条目; 3=有别的窗口挡着主窗口关不掉; 4=微信未登录
MAIN=$(xdotool search --onlyvisible --name '^Weixin$' | head -1)
[ -n "$MAIN" ] || { echo "RESULT=no_main_window"; exit 1; }
eval "$(xdotool getwindowgeometry --shell "$MAIN")"
# 标题为 Weixin 但宽度不足 400 的是登录界面(微信重启或掉线后停在这里)。登录由 evcharge-wechat-keepalive 负责
if [ "$WIDTH" -lt 400 ]; then echo "RESULT=wechat_not_logged_in"; exit 4; fi

# 1. 关闭除主窗口外的所有窗口(搜索/网页、小程序、设置等), 它们会挡住主窗口的搜索面板
#    标题栏关闭按钮在 (右边-28, 上边+21) 或 (右边-28, 上边+42), 两种位置各试一轮
for dy in 21 42; do
  for w in $(xdotool search --onlyvisible --name '.'); do
    n=$(xdotool getwindowname "$w" 2>/dev/null)
    { [ -n "$n" ] && [ "$n" != "Weixin" ]; } || continue
    eval "$(xdotool getwindowgeometry --shell "$w")"
    xdotool mousemove $((X + WIDTH - 28)) $((Y + dy)) click 1; sleep 2
  done
done
OTHERS=$(for w in $(xdotool search --onlyvisible --name '.'); do
  n=$(xdotool getwindowname "$w" 2>/dev/null)
  { [ -n "$n" ] && [ "$n" != "Weixin" ]; } && echo "$n"
done | sort -u | tr '\n' ',')
if [ -n "$OTHERS" ]; then echo "RESULT=blocking_window [$OTHERS]"; exit 3; fi
eval "$(xdotool getwindowgeometry --shell "$MAIN")"

LOG=$(find /home/wxuser/.xwechat -path '*wx4585*/miniprogramLog/log1' | head -1)
before=$(wc -l < "$LOG")

# 2. 聊天列表视图 -> 点击搜索框取得焦点 -> 输入关键词 (坐标相对主窗口左上角)
xdotool mousemove $((X + 32)) $((Y + 118)) click 1; sleep 1.5
xdotool mousemove $((X + 169)) $((Y + 60)) click 1; sleep 1.5
xdotool key ctrl+a; xdotool key BackSpace; sleep 0.5
xdotool type --delay 120 '车充安'; sleep 3

# 3. 定位条目: 先确认搜索框已聚焦(面板已弹出), 再在面板里找"车充安充电助手"条目, 点击该行
#    面板里"最近使用的小程序"、"搜索建议"、服务号等区块的上下顺序不固定(2026-11-23 实测三种布局),
#    小号注册后面板里还多了一个用同一图标的"车充安"服务号; 所以裁剪整块面板, 由 find_mp_icon.py
#    找出所有图标条目并选文字最宽的那个。找不到时隔2秒重新截图, 最多3次(面板内容是异步加载的)。
#    搜索框竖条: 窗口左边+171, 上边+40 起 1x40; 面板条目区: 窗口左边+90, 上边+83 起 170x480
CX=$((X + 90)); CY=$((Y + 83))
for attempt in 1 2 3; do
  shot /tmp/wx_poke_search.png
  convert /tmp/wx_poke_search.png -crop 1x40+$((X + 171))+$((Y + 40)) +repage -depth 8 /tmp/wx_box.ppm
  convert /tmp/wx_poke_search.png -crop 170x480+${CX}+${CY} +repage -depth 8 /tmp/wx_panel.ppm
  LOC=$(python3 /opt/mitm/find_mp_icon.py /tmp/wx_box.ppm /tmp/wx_panel.ppm)
  case "$LOC" in NOT_FOUND*) echo "icon locate (try $attempt): $LOC"; sleep 2;; *) break;; esac
done
echo "icon locate: $LOC"
case "$LOC" in NOT_FOUND*) echo "RESULT=mp_entry_not_found"; echo "windows: [$(wins)]"; exit 2;; esac
DY=${LOC%% *}
xdotool mousemove $((X + 184)) $((CY + DY)) click 1
echo "click entry at ($((X + 184)),$((CY + DY)))"
sleep 14
shot /tmp/wx_poke.png

echo "windows: [$(wins)]"
echo "--- 小程序日志(新增) ---"
tail -n +$((before+1)) "$LOG" | grep -aE 'wx.login|request' | tail -5
echo "--- mitmproxy(本次) ---"
journalctl -u evcharge-mitm --since '-35 sec' --no-pager | cut -c72-260 | grep -E 'captured|NOT|userAuthorization|fail' | tail -5
echo DONE
