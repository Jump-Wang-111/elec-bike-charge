"""在进程内存中找 needle 的所有出现，打印上下文，用于确定真实编码格式。"""
import ctypes
import ctypes.wintypes as wt
import sys

k32 = ctypes.windll.kernel32


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


def scan(pid, needle, max_show=25):
    h = k32.OpenProcess(0x0410, False, pid)
    if not h:
        return
    mbi = MBI()
    addr = 0
    shown = 0
    buf = ctypes.create_string_buffer(4 * 1024 * 1024)
    nread = ctypes.c_size_t(0)
    while addr < 0x7FFFFFFFFFFF and shown < max_show:
        if not k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        rs = mbi.RegionSize or 0x1000
        if mbi.State == 0x1000 and mbi.Protect in (0x02, 0x04, 0x08, 0x20, 0x40, 0x80):
            off = 0
            while off < rs and shown < max_show:
                chunk = min(rs - off, len(buf))
                if k32.ReadProcessMemory(h, ctypes.c_void_p(addr + off), buf, chunk,
                                         ctypes.byref(nread)) and nread.value:
                    data = buf.raw[:nread.value]
                    pos = 0
                    while shown < max_show:
                        i = data.find(needle, pos)
                        if i < 0:
                            break
                        ctx = data[max(0, i - 30):i + 130]
                        printable = "".join(chr(c) if 32 <= c < 127 else "." for c in ctx)
                        print(f"  @0x{addr + off + i:x}: {printable}")
                        shown += 1
                        pos = i + 1
                off += chunk
        addr += rs
    k32.CloseHandle(h)
    return shown


if __name__ == "__main__":
    pid = int(sys.argv[1])
    needle = sys.argv[2].encode()
    print(f"=== pid {pid} needle={needle!r} ===")
    n = scan(pid, needle)
    print(f"共显示 {n or 0} 处")
