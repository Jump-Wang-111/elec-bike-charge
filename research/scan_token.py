"""扫描本机 WeChatAppEx 进程内存，提取充电小程序的 authorization/openId 令牌。
原理: globalData 会被 JSON.stringify (含 authorization/openId 字段) 后写缓存,
      字符串在渲染进程 JS 堆中留有副本。
"""
import ctypes
import ctypes.wintypes as wt
import re
import sys

k32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010

mem_open = k32.OpenProcess
mem_open.restype = wt.HANDLE
read_mem = k32.ReadProcessMemory

PATTERNS = [
    re.compile(rb'"authorization"\s*:\s*"([^"\\]{8,200})"'),
    re.compile(rb'"openId"\s*:\s*"(o[A-Za-z0-9_-]{10,40})"'),
]


def scan_pid(pid):
    found = {}
    h = mem_open(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return found
    class MBI(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p),
                    ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", wt.DWORD),
                    ("RegionSize", ctypes.c_size_t),
                    ("State", wt.DWORD),
                    ("Protect", wt.DWORD),
                    ("Type", wt.DWORD)]
    mbi = MBI()
    addr = 0
    buf = ctypes.create_string_buffer(4 * 1024 * 1024)
    nread = ctypes.c_size_t(0)
    while addr < 0x7FFFFFFFFFFF:
        if not k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        # MEM_COMMIT 且可读
        if mbi.State == 0x1000 and mbi.Protect in (0x02, 0x04, 0x20, 0x40, 0x80):
            size = mbi.RegionSize
            while size > 0:
                chunk = min(size, len(buf))
                if read_mem(h, ctypes.c_void_p(addr), buf, chunk, ctypes.byref(nread)) and nread.value:
                    data = buf.raw[:nread.value]
                    for pat in PATTERNS:
                        for m in pat.finditer(data):
                            found.setdefault(pat.pattern, set()).add(m.group(1))
                addr += chunk
                size -= chunk
        else:
            addr += mbi.RegionSize if mbi.RegionSize else 0x1000
    k32.CloseHandle(h)
    return found


def main():
    # 枚举进程
    arr = (wt.DWORD * 2048)()
    cb = ctypes.sizeof(arr)
    psapi.EnumProcesses(arr, cb, None)
    count = cb // ctypes.sizeof(wt.DWORD)
    targets = []
    for i in range(count):
        pid = arr[i]
        if not pid:
            continue
        name_buf = ctypes.create_string_buffer(260)
        h = mem_open(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if h:
            psapi.GetModuleBaseNameA(h, None, name_buf, 260)
            k32.CloseHandle(h)
            if name_buf.value == b"WeChatAppEx.exe":
                targets.append(pid)
    print(f"WeChatAppEx 进程: {targets}")
    all_auth, all_open = set(), set()
    for pid in targets:
        try:
            r = scan_pid(pid)
        except Exception as e:
            print(f"  pid {pid} 扫描异常: {e}")
            continue
        for pat, vals in r.items():
            for v in vals:
                if "authorization" in pat:
                    all_auth.add(v)
                else:
                    all_open.add(v)
    print(f"\nauthorization 候选 ({len(all_auth)}):")
    for v in sorted(all_auth):
        print("  ", v[:120])
    print(f"\nopenId 候选 ({len(all_open)}):")
    for v in sorted(all_open):
        print("  ", v.decode())


if __name__ == "__main__":
    main()
