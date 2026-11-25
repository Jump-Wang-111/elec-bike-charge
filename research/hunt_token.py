"""循环扫描：一旦 WeChatAppEx 内存中出现 authorization/openId 立即保存退出。
用法: python hunt_token.py  (持续运行，结果写入 token_found.json)
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import time

k32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token_found.json")


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


def enum_pids():
    arr = (wt.DWORD * 4096)()
    cb = ctypes.sizeof(arr)
    psapi.EnumProcesses(arr, cb, None)
    out = []
    for pid in arr[: cb // ctypes.sizeof(wt.DWORD)]:
        if not pid:
            continue
        buf = ctypes.create_string_buffer(260)
        h = k32.OpenProcess(0x0410, False, pid)
        if h:
            psapi.GetModuleBaseNameA(h, None, buf, 260)
            k32.CloseHandle(h)
            if buf.value == b"WeChatAppEx.exe":
                out.append(pid)
    return out


def utf16le(s: bytes) -> bytes:
    return b"".join(bytes([c, 0]) for c in s)


PATS = {
    "auth_json": re.compile(rb'"authorization"\s*:\s*"([^"\\]{8,200})"'),
    "auth_esc": re.compile(rb'\\\\"authorization\\\\"\s*:\s*\\\\"([^\\"]{8,200})\\\\"'),
    "auth_u16": re.compile(utf16le(rb"authorization") + utf16le(rb'"\s*:\s*"') + rb"((?:o[A-Za-z0-9_-][^\"\x00]){8,100})" + utf16le(b'"')),
    "open_json": re.compile(rb'"openId"\s*:\s*"(o[A-Za-z0-9_-]{10,40})"'),
    "open_esc": re.compile(rb'\\\\"openId\\\\"\s*:\s*\\\\"(o[A-Za-z0-9_-]{10,40})\\\\"'),
    "open_u16": re.compile(utf16le(rb'"openId"\s*:\s*"(o)') + rb"(?:[A-Za-z0-9_-]\x00){10,40}"),
}


def scan_pid(pid, hits):
    h = k32.OpenProcess(0x0410, False, pid)
    if not h:
        return
    mbi = MBI()
    addr = 0
    buf = ctypes.create_string_buffer(4 * 1024 * 1024)
    nread = ctypes.c_size_t(0)
    while addr < 0x7FFFFFFFFFFF:
        if not k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        rs = mbi.RegionSize or 0x1000
        if mbi.State == 0x1000 and mbi.Protect in (0x02, 0x04, 0x20, 0x40, 0x80):
            off = 0
            while off < rs:
                chunk = min(rs - off, len(buf))
                if k32.ReadProcessMemory(h, ctypes.c_void_p(addr + off), buf, chunk,
                                         ctypes.byref(nread)) and nread.value:
                    data = buf.raw[:nread.value]
                    for name, p in PATS.items():
                        for m in p.finditer(data):
                            v = m.group(1)
                            if b"\x00" in v:  # utf16 -> 还原
                                v = v.replace(b"\x00", b"")
                            hits.setdefault(name, set()).add(v)
                off += chunk
        addr += rs
    k32.CloseHandle(h)


def main():
    print("守候模式：请现在在PC微信打开充电小程序并停留在充电页面...", flush=True)
    deadline = time.time() + 300  # 最多5分钟
    seen_pids = set()
    while time.time() < deadline:
        pids = enum_pids()
        new = [p for p in pids if p not in seen_pids]
        if new:
            print(f"[{time.strftime('%H:%M:%S')}] 新进程: {new}", flush=True)
            seen_pids.update(new)
        hits = {}
        for pid in pids:
            try:
                scan_pid(pid, hits)
            except Exception as e:
                pass
        if hits.get("auth_json") or hits.get("auth_esc") or hits.get("auth_u16"):
            result = {k: [x.decode("utf-8", "ignore") for x in sorted(v)]
                      for k, v in hits.items()}
            with open(OUT, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1)
            print(f"\n*** 命中! 已保存到 {OUT} ***", flush=True)
            for k, v in result.items():
                for x in v[:5]:
                    print(f"  {k}: {x[:110]}", flush=True)
            return
        opens = hits.get("open_json") or hits.get("open_esc") or hits.get("open_u16")
        if opens:
            print(f"  (发现openId {[x[:20] for x in list(opens)[:3]]}，还没抓到authorization，继续...)", flush=True)
        time.sleep(2)
    print("5分钟内未捕获，退出。")


if __name__ == "__main__":
    main()
