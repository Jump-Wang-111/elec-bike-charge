"""ForegroundLockTimeout 防抢焦点实验(2026-11-22, 契约文档第九节)

步骤:
  1. 读当前值: 若已是200000且微信至今能抢焦点 → 微信绕过, 方案出局, 零修改
  2. 备份原值 → SPI_SETFOREGROUNDLOCKTIMEOUT=200000(即时生效)
  3. 前台采样(100ms×45s) + 无守卫拉起小程序(保留零帧守卫藏窗, 禁用焦点守卫
     以免污染测量; 采样器兼任安全网: 检测到微信前台即还原)
  4. 判定: 采样窗口内 Weixin.exe 是否成为过前台
"""
import ctypes
import importlib.util
import os
import sys
import threading
import time
from ctypes import wintypes as wt
import winreg

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _here)
spec = importlib.util.spec_from_file_location("tks", os.path.join(_here, "token_server.py"))
tks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tks)

user32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi

SPI_GET_FGLOCK, SPI_SET_FGLOCK = 0x2000, 0x2001
SPIF_F = 0x1 | 0x2  # UPDATEINIFILE | SENDCHANGE
REG_PATH = r"Control Panel\Desktop"


def get_fglock() -> int:
    v = wt.DWORD(0)
    user32.SystemParametersInfoW(SPI_GET_FGLOCK, 0, ctypes.byref(v), 0)
    return v.value


def set_fglock(ms: int) -> bool:
    # MSDN: pvParam即超时值(毫秒), uiParam必须为0
    return bool(user32.SystemParametersInfoW(SPI_SET_FGLOCK, 0,
                                             ctypes.c_void_p(ms), SPIF_F))


def reg_fglock():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as k:
            v, _ = winreg.QueryValueEx(k, "ForegroundLockTimeout")
            return v
    except OSError:
        return None


def hwnd_proc(h) -> str:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    buf = ctypes.create_string_buffer(260)
    ph = k32.OpenProcess(0x0410, False, pid.value)
    if ph:
        psapi.GetModuleBaseNameA(ph, None, buf, 260)
        k32.CloseHandle(ph)
        return buf.value.decode("ascii", "ignore")
    return "?"


def main():
    cur = get_fglock()
    rcur = reg_fglock()
    print(f"[1] 当前 ForegroundLockTimeout: SPI={cur}ms  注册表={rcur}", flush=True)
    if cur >= 200000:
        print("    已≥200000而微信至今能抢焦点 → 微信有绕过手段, 方案出局, 零修改止损", flush=True)
        return

    with open(os.path.join(_here, "fglock_backup.txt"), "w") as f:
        f.write(str(cur))
    print(f"[2] 备份原值 {cur} → 应用 200000ms", flush=True)
    if not set_fglock(200000):
        print("    SPI设置失败, 终止", flush=True)
        return
    time.sleep(0.5)
    print(f"    验证: SPI={get_fglock()}ms 注册表={reg_fglock()}", flush=True)

    # ── 前台采样线程: 100ms×50s, 变化落日志; 检测到微信前台兼任还原安全网 ──
    samples, verdict = [], {"wechat_foreground": False}
    baseline = user32.GetForegroundWindow()
    base_proc = hwnd_proc(baseline)
    print(f"[3] 基准前台: {base_proc} (hwnd={hex(baseline)})", flush=True)
    stop = threading.Event()

    def sampler():
        last = baseline
        restored = False
        t_end = time.time() + 50
        while not stop.is_set() and time.time() < t_end:
            h = user32.GetForegroundWindow()
            if h != last:
                p = hwnd_proc(h)
                samples.append((time.strftime("%H:%M:%S.") + f"{int(time.time()*1000)%1000:03d}", p, hex(h)))
                print(f"    前台变化: {base_proc if last==baseline else ''}->{p} @{samples[-1][0]}", flush=True)
                if p == "Weixin.exe":
                    verdict["wechat_foreground"] = True
                    if not restored:  # 安全网: 微信拿到前台1秒后还原基准(仅一次)
                        time.sleep(1.0)
                        user32.SetForegroundWindow(baseline)
                        restored = True
                last = h
            time.sleep(0.1)

    ts = threading.Thread(target=sampler, daemon=True)
    ts.start()
    time.sleep(2)

    # ── 拉起刺激: 保留零帧守卫(藏窗减扰), 禁用焦点守卫(避免污染测量) ──
    print("[4] 拉起小程序(无焦点守卫)", flush=True)
    url = tks._fetch_scheme_url()
    if not url:
        print("    scheme获取失败, 终止", flush=True)
        stop.set(); ts.join(); return
    tks.close_existing_miniprogram()
    tks._zero_frame_guard(60)
    threading.Thread(target=tks._park_guard, kwargs={"duration": 60}, daemon=True).start()
    tks.shell32.ShellExecuteW(None, "open", url, None, None, 4)

    ts.join(timeout=52)
    stop.set()
    time.sleep(1)
    tks.close_existing_miniprogram()

    print(f"[5] 判定: 微信成为过前台={verdict['wechat_foreground']} "
          f"({'失败-微信绕过' if verdict['wechat_foreground'] else '成功-注册表拦截生效'})", flush=True)
    print(f"    前台变化共{len(samples)}次", flush=True)


if __name__ == "__main__":
    main()
