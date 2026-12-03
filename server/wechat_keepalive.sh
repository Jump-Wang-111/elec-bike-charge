#!/bin/bash
# 微信掉线自愈的登录环节。进程本身由 evcharge-wechat.service 负责拉起。
# Linux 版微信没有自动登录选项(2026-11-23 查过设置): 重启或掉线后停在登录界面, 快捷登录要手机确认。
# 检测到登录界面时: 关掉可能的"已退出登录"弹窗, 点击 Log In 发起快捷登录。
# 手机端会弹出确认请求 —— 这同时就是"需要人工确认一下"的通知。未确认前每次运行都会再请求一次。
# Xvfb 上没有窗口管理器, 鼠标点击用绝对坐标, 按登录窗口的实际位置计算。
set -u
export DISPLAY=:99
W=$(xdotool search --onlyvisible --name '^Weixin$' | head -1)
[ -n "$W" ] || { echo "RESULT=no_weixin_window"; exit 1; }
eval "$(xdotool getwindowgeometry --shell "$W")"
if [ "$WIDTH" -ge 400 ]; then
  echo "RESULT=main_window_present (${WIDTH}x${HEIGHT})"; exit 0
fi
# 登录界面约 292x396: 弹窗的 OK 在 (中间, 上边+233); Log In 在 (中间, 上边+306)
xdotool mousemove $((X + WIDTH / 2)) $((Y + 233)) click 1; sleep 1.5
import -window root /tmp/wx_keepalive_before.png
xdotool mousemove $((X + WIDTH / 2)) $((Y + 306)) click 1; sleep 2
import -window root /tmp/wx_keepalive.png
echo "RESULT=login_requested login_window=${WIDTH}x${HEIGHT}@${X},${Y} shot_bytes=$(stat -c %s /tmp/wx_keepalive.png)"
