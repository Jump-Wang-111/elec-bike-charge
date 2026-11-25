"""测试: 对屏幕外常驻实例做 隐藏→无激活显示 触发小程序onShow自动重登。"""
import ctypes
import ctypes.wintypes as wt
import importlib.util
import json
import time
import urllib.request

spec = importlib.util.spec_from_file_location("ts", "token_server.py")
ts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ts)
user32 = ctypes.windll.user32

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4


def find_parked_windows():
    """找充电小程序窗口: 按标题'车充安'优先, 其次按屏幕外位置(DPI缩放下约-16000)。"""
    by_title, by_pos = [], []

    class RECT(ctypes.Structure):
        _fields_ = [("l", wt.LONG), ("t", wt.LONG), ("r", wt.LONG), ("b", wt.LONG)]

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def on_win(hwnd, _):
        if not user32.IsWindow(hwnd) or not ts._is_appex_hwnd(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, buf, 64)
        if "车充安" in buf.value:
            by_title.append(hwnd)
            return True
        rc = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        if rc.l <= -10000:
            by_pos.append(hwnd)
        return True

    user32.EnumWindows(on_win, 0)
    return by_title or by_pos


def main():
    print("1. 确保有一个常驻实例(屏幕外)...")
    hwnds = find_parked_windows()
    if not hwnds:
        print("   无常驻实例, 拉起一次(这一次会有可见动作)...")
        ts.relaunch_miniprogram()
        time.sleep(25)
        hwnds = find_parked_windows()
    print(f"   常驻实例窗口: {[hex(h) for h in hwnds]}")

    print("2. 记录当前令牌...")
    tok_before = ts.find_live_token()
    print(f"   {tok_before or '无'}")
    if not hwnds or not tok_before:
        print("   条件不足，退出")
        return

    print("3. 触发: 隐藏→1秒→无激活显示(窗口保持屏幕外)...")
    for h in hwnds:
        user32.ShowWindow(h, SW_HIDE)
    time.sleep(1.2)
    for h in hwnds:
        user32.ShowWindow(h, SW_SHOWNOACTIVATE)
    # 补一组激活消息增强效果
    for h in hwnds:
        user32.PostMessageW(h, 0x0006, 1, 0)  # WM_ACTIVATE

    print("4. 等20秒后看是否产生新登录和新令牌...")
    time.sleep(20)
    ts._cache.update(token=None, at=0)
    tok_after = ts.find_live_token()
    print(f"   令牌: {tok_after}")
    if tok_after and tok_after != tok_before:
        print(f"   ✓✓✓ 触发成功! 新令牌={tok_after} (旧={tok_before[:8]}...)")
        print("   验证:", ts.verify(tok_after))
    elif tok_after == tok_before:
        print("   ✗ 令牌没变(未触发重登)")
    else:
        print("   ✗ 未取到令牌")


if __name__ == "__main__":
    main()
