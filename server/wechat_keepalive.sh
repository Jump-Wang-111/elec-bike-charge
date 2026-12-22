#!/bin/bash
# 微信掉线自愈的登录环节(定时器 evcharge-wechat-keepalive.timer 每 10 分钟运行一次)。进程本身由 evcharge-wechat.service 负责拉起。
# Linux 版微信没有自动登录选项(2026-11-23 查过设置): 重启或掉线后停在登录界面; 界面上有一个绿色的大按钮(2026-12-02 的截图上是 Enter Weixin),
# 点它发起快捷登录, 由手机确认。
#
# 每次运行: 找到可见的微信窗口。主窗口在(宽 400 以上)就什么都不做。否则只截窗口那一块, 交给同目录的 wx_screen.py 看图判断, 只在认得出的时候才点:
#   绿色的大按钮: 点它在图里的实际位置(提示框的 OK、登录按钮)。点完等 2 秒, 重新截图再看; 一次运行最多点两下
#   二维码界面(被封禁、解封之后会出现): 不点 —— 点二维码没有用, 要人来扫码(2026-11-26 那一次就是这样, 见契约文档第二章)
#   别的(等手机确认的界面, 或者认不出的界面): 不点
# 认的是"绿色的大按钮"这个样子, 不是某一个按钮: 别的小窗口(比如提示框)里的绿色确认按钮也会被点一下。
# 2026-12-22 之前: 窗口小就按写死的坐标点两下, 结果一律报告 login_requested —— 分不出"等手机确认"和"要扫码", 要扫码期间照样每 10 分钟去点。
#
# 结果(journalctl -u evcharge-wechat-keepalive):
#   RESULT=main_window_present (宽x高)                  主窗口在: 已经登录
#   RESULT=login_requested buttons=N window=宽x高@X,Y   点过 N 下按钮(1 或 2), 现在的界面上没有可点的东西了(在等手机确认)
#   RESULT=qr_code_required window=…                    二维码界面, 要人扫码。二维码那一块存在 /tmp/wx_keepalive_qr.png
#   RESULT=nothing_to_click window=… green=… dark=…     一开始就没有可点的东西, 也不是二维码
#   RESULT=button_still_there buttons=2 window=…        点了两下之后界面上还有按钮
#   RESULT=no_weixin_window                              没找到可见的微信窗口
#   RESULT=no_window_geometry                            找到了窗口, 但取不到它的位置和大小
#   RESULT=screenshot_failed / screen_unreadable         截图不成功 / 截了但看不了
# 窗口的图存在 /tmp/wx_keepalive_window.png(每次覆盖): 人要看界面是什么样子, 取这张。
# 退出码: 0 主窗口在, 或者点了按钮; 1 其余(要人处理, 或者出了错)
# Xvfb 上没有窗口管理器, 鼠标点击用绝对坐标。
# 用到的命令: xdotool、import(ImageMagick)、python3。
# 演练: tests/tools/rehearse_keepalive.py —— 把这三个命令换成假的放在 PATH 最前面, 用环境变量 WX_SHOT_DIR 把两张图放到临时目录, 不截真的屏、不点真的鼠标。
set -u
export DISPLAY=:99
DIR=$(dirname "$(readlink -f "$0")")
SHOT_DIR=${WX_SHOT_DIR:-/tmp}             # 两张图放在哪个目录
WIN_PNG=$SHOT_DIR/wx_keepalive_window.png
QR_PNG=$SHOT_DIR/wx_keepalive_qr.png
MAX_CLICKS=2

win=$(xdotool search --onlyvisible --name '^Weixin$' 2>/dev/null | head -1)
case "$win" in '' | *[!0-9]*) echo "RESULT=no_weixin_window"; exit 1 ;; esac
eval "$(xdotool getwindowgeometry --shell "$win")"
WIDTH=${WIDTH:-} HEIGHT=${HEIGHT:-} X=${X:-} Y=${Y:-}      # xdotool 什么都没回答时, 这四个是空的(不然 set -u 会让脚本带着"未定义的变量"退出)
for v in WIDTH HEIGHT X Y; do
  case "${!v}" in '' | *[!0-9]*) echo "RESULT=no_window_geometry"; exit 1 ;; esac
done
if [ "$WIDTH" -ge 400 ]; then
  echo "RESULT=main_window_present (${WIDTH}x${HEIGHT})"; exit 0
fi

shot() {                       # 只截窗口那一块(+repage: 让存下来的图就是窗口本身的大小, 不带它在整块屏幕上的偏移)
  import -window root -crop "${WIDTH}x${HEIGHT}+${X}+${Y}" +repage "$1"
}
look() {                       # 看图。wx_screen.py 输出一行"键=值", 读进变量: state cx cy green dark qx qy qs
  local line
  line=$(python3 -I "$DIR/wx_screen.py" "$WIN_PNG" 2>/dev/null) || { echo "RESULT=screen_unreadable"; exit 1; }
  eval "$line"
  case "$state$cx$cy" in *[^a-z0-9]*) echo "RESULT=screen_unreadable"; exit 1 ;; esac
}

clicked=0
for attempt in 1 2 3; do       # 最多点两下, 点完最后一下之后还要再看一次: 所以最多看三次
  shot "$WIN_PNG" || { echo "RESULT=screenshot_failed"; exit 1; }
  look
  if [ "$state" = button ] && [ "$clicked" -lt "$MAX_CLICKS" ]; then
    xdotool mousemove "$((X + cx))" "$((Y + cy))" click 1
    clicked=$((clicked + 1))
    sleep 2
    continue
  fi
  break
done

geom="window=${WIDTH}x${HEIGHT}@${X},${Y}"
case "$state" in
  button)
    echo "RESULT=button_still_there buttons=$clicked $geom"; exit 1 ;;
  qr)
    if [ "$WIDTH" -ge "$((qx + qs))" ] && [ "$HEIGHT" -ge "$((qy + qs))" ]; then
      # 二维码那一块单独存一张, 给人取回来看
      import -window root -crop "${qs}x${qs}+$((X + qx))+$((Y + qy))" +repage "$QR_PNG" || echo "二维码那一块没有存下来: import 不成功"
    else
      echo "二维码那一块没有存下来: 窗口比它小"
    fi
    echo "RESULT=qr_code_required $geom"; exit 1 ;;
  plain)
    if [ "$clicked" -gt 0 ]; then
      echo "RESULT=login_requested buttons=$clicked $geom"; exit 0
    fi
    echo "RESULT=nothing_to_click $geom green=$green dark=$dark"; exit 1 ;;
  *)
    echo "RESULT=screen_unreadable $geom"; exit 1 ;;
esac
