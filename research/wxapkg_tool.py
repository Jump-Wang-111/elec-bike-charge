"""微信PC端 wxapkg 解密 + 解包工具。

用法:
    python wxapkg_tool.py decrypt <infile> <outfile> <wxid>   # PC加密包 -> 标准wxapkg
    python wxapkg_tool.py unpack <infile> <outdir>            # 标准wxapkg -> 文件树
    python wxapkg_tool.py auto <加密包路径> <outdir> <wxid>    # 解密+解包一步到位

PC加密方案(公开资料): 前6字节magic 'V1MMWX'；随后1024字节 AES-256-CBC
(key=PBKDF2(wxid,'saltiest',1000,32,sha1), iv=b'the iv: 16 bytes')；
剩余部分按4096字节分块做0x66异或(块内偏移自动探测)。
"""
import hashlib
import os
import struct
import sys

from Crypto.Cipher import AES


def decrypt_pc_pkg(infile: str, outfile: str, wxid: str) -> bool:
    """PC加密包解密（算法源自 pc_wxapkg_decrypt）：
    raw[0:6]='V1MMWX'; raw[6:1030] AES-256-CBC; raw[1030:] 逐字节异或 wxid[-2]。
    输出 = aes明文[:1023] + 异或部分。
    """
    with open(infile, "rb") as f:
        data = bytearray(f.read())
    if bytes(data[:6]) != b"V1MMWX":
        print("    [!] 不是PC加密包(无V1MMWX头)，可能已是标准包")
        with open(outfile, "wb") as f:
            f.write(data)
        return data[:1] == b"\xbe"
    key = hashlib.pbkdf2_hmac("sha1", wxid.encode(), b"saltiest", 1000, 32)
    cipher = AES.new(key, AES.MODE_CBC, b"the iv: 16 bytes")
    plain = cipher.decrypt(bytes(data[6:6 + 1024]))[:1023]
    xor_key = ord(wxid[-2]) if len(wxid) >= 2 else 0x66
    tail = bytes(b ^ xor_key for b in data[6 + 1024:])
    buf = plain + tail
    with open(outfile, "wb") as f:
        f.write(buf)
    ok = buf[0] == 0xBE and len(buf) > 14 and buf[13] == 0xED
    print(f"    [{'OK' if ok else '!'}] 解密{'成功' if ok else '后头部校验异常'} (xor_key={xor_key:#x}) -> {outfile}")
    return ok


def unpack_pkg(infile: str, outdir: str) -> int:
    with open(infile, "rb") as f:
        data = f.read()
    if data[0] != 0xBE:
        print(f"    [!] 非标准wxapkg (首字节 {data[0]:#x})")
        return 0
    first_mark, info1, index_len, body_len, last_mark, file_count = struct.unpack(
        ">BIIIBI", data[:18])
    off = 18
    n = 0
    for _ in range(file_count):
        name_len, = struct.unpack(">I", data[off:off + 4])
        off += 4
        name = data[off:off + name_len].decode("utf-8", "ignore")
        off += name_len
        foff, fsize = struct.unpack(">II", data[off:off + 8])
        off += 8
        path = os.path.join(outdir, name.lstrip("/"))
        os.makedirs(os.path.dirname(path) or outdir, exist_ok=True)
        with open(path, "wb") as g:
            g.write(data[foff:foff + fsize])
        n += 1
    print(f"    [OK] 解包 {n} 个文件 -> {outdir}")
    return n


def main():
    cmd = sys.argv[1]
    if cmd == "decrypt":
        decrypt_pc_pkg(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "unpack":
        unpack_pkg(sys.argv[2], sys.argv[3])
    elif cmd == "auto":
        tmp = sys.argv[3] + ".dec.wxapkg"
        if decrypt_pc_pkg(sys.argv[2], tmp, sys.argv[4]):
            unpack_pkg(tmp, sys.argv[3])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
