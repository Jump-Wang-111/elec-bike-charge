"""多编码模式扫描指定进程内存中的 authorization/openId。"""
import ctypes
import ctypes.wintypes as wt
import re
import sys

k32 = ctypes.windll.kernel32


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


def scan(pid, pats):
    h = k32.OpenProcess(0x0410, False, pid)
    if not h:
        print(f"pid {pid}: OpenProcess失败")
        return {}
    mbi = MBI()
    addr = 0
    hits = {}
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
                    for name, p in pats.items():
                        for m in p.finditer(data):
                            hits.setdefault(name, set()).add(m.group(1))
                off += chunk
        addr += rs
    k32.CloseHandle(h)
    return hits


BS = b"\\\\"  # 反斜杠转义形式

pats = {
    # JSON正常形式: "authorization":"xxx"
    "auth_json": re.compile(rb'"authorization"\s*:\s*"([^"\\]{8,200})"'),
    # 双重转义形式: \"authorization\":\"xxx\"（被再序列化/日志）
    "auth_esc": re.compile(rb'\\\\"authorization\\\\"\s*:\s*\\\\"([^\\"]{8,200})\\\\"'),
    # 无引号key: authorization=xxx （header构造残留）
    "auth_plain": re.compile(rb'authorization=([A-Za-z0-9_\-.]{16,120})'),
    # openId JSON形式
    "open_json": re.compile(rb'"openId"\s*:\s*"(o[A-Za-z0-9_-]{10,40})"'),
    "open_esc": re.compile(rb'\\\\"openId\\\\"\s*:\s*\\\\"(o[A-Za-z0-9_-]{10,40})\\\\"'),
}

if __name__ == "__main__":
    for pid in [int(x) for x in sys.argv[1:]]:
        r = scan(pid, pats)
        print(f"=== pid {pid} ===")
        if not r:
            print("  (无命中)")
        for k, v in r.items():
            for x in sorted(v)[:8]:
                print(f"  {k}: {x[:110]}")
