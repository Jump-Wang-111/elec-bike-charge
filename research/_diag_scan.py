"""诊断循环: 拉起→交换成功后, 直接倾倒内存扫描候选集+三态校验结果。
目的: 区分 scan_failed 的两种失败模式 (指纹未命中 vs 校验被丢包拒绝)。
令牌输出打码。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import importlib.util
spec = importlib.util.spec_from_file_location("tks", os.path.join(os.path.dirname(os.path.abspath(__file__)), "token_server.py"))
tks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tks)
from mprog_log import MiniLog  # noqa: E402

mlog = MiniLog()
mask = lambda c: f"len={len(c)} {c[:6]}...{c[-4:]}" if c else "-"  # noqa: E731

print(f'[{time.strftime("%H:%M:%S")}] 诊断: 拉起', flush=True)
pos2 = mlog.size()
if not tks.relaunch_miniprogram():
    print("relaunch failed (scheme_api_down)", flush=True)
    sys.exit(1)
try:
    pos2 = mlog.size()
    loaded, _ = mlog.wait_for("onLoad", after=pos2, timeout=15)
    if not loaded:
        print("launch_noop", flush=True)
        sys.exit(1)
    ok_login, _ = mlog.wait_for("wx.login success", after=pos2, timeout=40)
    if not ok_login:
        print("login_timeout", flush=True)
        sys.exit(1)
    for attempt in range(3):
        base = pos2 if attempt == 0 else mlog.size()
        ok_ex, text = mlog.wait_for("wx.request success callback", after=base, timeout=20)
        if ok_ex:
            break
        if "request:fail" not in text:
            print(f"exchange_unknown: {text[-100:]!r}", flush=True)
            sys.exit(1)
        if attempt < 2:
            base2 = mlog.size()
            print(f"  交换失败(尝试{attempt+1}/3), 激活重发", flush=True)
            if not tks.reactivate_miniprogram():
                print("reactivate failed", flush=True)
                sys.exit(1)
    else:
        print("mp_net_flake_3tries", flush=True)
        sys.exit(1)

    print(f'[{time.strftime("%H:%M:%S")}] 交换成功, 5秒后扫描', flush=True)
    time.sleep(5)

    pids = tks.enum_appex()
    print(f"AppEx进程数: {len(pids)}", flush=True)
    found, found3 = set(), set()
    scanned = 0
    for pid in pids:
        try:
            tks.scan_candidates(pid, found, found3)
            scanned += 1
        except Exception as e:
            print(f"  pid {pid} 扫描异常: {e!r}", flush=True)
    print(f"扫描成功进程: {scanned}/{len(pids)}; 候选: found={len(found)} found3={len(found3)}", flush=True)

    okf = lambda c: 12 <= len(c) <= 80 and not c.startswith("Oauth") and c.isascii()  # noqa: E731
    c3 = sorted({c for c in found3 if okf(c)}, key=len, reverse=True)
    rest = sorted({c for c in found - found3 if okf(c) and c.endswith("==")}, key=len, reverse=True)
    print(f"过滤后: c3={len(c3)} rest={len(rest)}", flush=True)
    for c in (c3 + rest)[:6]:
        print(f"  候选 {mask(c)}", flush=True)
    tok, scan_st = tks.find_live_token()  # 含校验重试, 返回(令牌, 三态扫描态)
    if tok:
        print(f"  find_live_token: {mask(tok)} (alive)", flush=True)
        import token_pusher as tp
        tp.remember(tok, time.time())
        pushed = tp.push(tok)
        print(f"  已推送: {pushed}", flush=True)
    else:
        print("  find_live_token: 未取得", flush=True)
finally:
    tks.close_existing_miniprogram()
    print("已收尾关窗", flush=True)
