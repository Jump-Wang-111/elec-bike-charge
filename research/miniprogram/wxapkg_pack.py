"""wxapkg 打包+加密工具：把改过的文件树重新打成PC加密包。
用法:
  python wxapkg_pack.py roundtrip <原加密包> <wxid>           # 往返测试(解密->重打包->重加密->比对)
  python wxapkg_pack.py pack <解包目录> <输出包> <wxid>       # 打包+加密
"""
import hashlib
import os
import struct
import sys

from Crypto.Cipher import AES


def build_wxapkg(indir: str) -> bytes:
    """文件树 -> 标准wxapkg字节流。"""
    files = []
    for root, _, names in os.walk(indir):
        for n in names:
            p = os.path.join(root, n)
            rel = "/" + os.path.relpath(p, indir).replace("\\", "/")
            with open(p, "rb") as f:
                files.append((rel, f.read()))
    files.sort()
    index = bytearray()
    header_len = 18
    index_len = sum(4 + len(n.encode()) + 8 for n, _ in files)
    cur = header_len + index_len
    for name, data in files:
        # 条目 = nameLen(4B) + name + offset(4B) + size(4B)
        index += struct.pack(">I", len(name.encode())) + name.encode()
        index += struct.pack(">II", cur, len(data))
        cur += len(data)
    body = b"".join(d for _, d in files)
    header = struct.pack(">BIIIBI", 0xBE, 0, index_len, len(body), 0xED, len(files))
    return bytes(header) + bytes(index) + body


def encrypt_pc_pkg(plain: bytes, wxid: str) -> bytes:
    """标准wxapkg -> V1MMWX加密包（token_server解密算法的逆运算）。"""
    key = hashlib.pbkdf2_hmac("sha1", wxid.encode(), b"saltiest", 1000, 32)
    cipher = AES.new(key, AES.MODE_CBC, b"the iv: 16 bytes")
    # 前1023字节AES加密, 补位字节任意(解密端会丢弃第1024字节)
    head_plain = plain[:1023] + b"\x01"
    head_enc = cipher.encrypt(head_plain)
    xor_key = ord(wxid[-2])
    tail = bytes(b ^ xor_key for b in plain[1023:])
    return b"V1MMWX" + head_enc + tail


def roundtrip(orig_path: str, wxid: str) -> bool:
    """解密原包->重打包->重加密->逐字节比对(前1030字节因补位差异允许最后一字节不同)。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from wxapkg_tool import decrypt_pc_pkg, unpack_pkg
    tmp_dec = orig_path + ".rt.dec"
    tmp_dir = orig_path + ".rt.dir"
    os.path.isdir(tmp_dir) and __import__("shutil").rmtree(tmp_dir)
    decrypt_pc_pkg(orig_path, tmp_dec, wxid)
    unpack_pkg(tmp_dec, tmp_dir)
    rebuilt = encrypt_pc_pkg(build_wxapkg(tmp_dir), wxid)
    orig = open(orig_path, "rb").read()
    same_head = orig[:1029] == rebuilt[:1029]
    same_tail = orig[1030:] == rebuilt[1030:]
    print(f"  原包 {len(orig)}B / 重建 {len(rebuilt)}B")
    print(f"  头部(前1029B)一致: {same_head}")
    print(f"  尾部一致: {same_tail}")
    ok = len(orig) == len(rebuilt) and same_head and same_tail
    # 清理
    __import__("shutil").rmtree(tmp_dir, ignore_errors=True)
    os.remove(tmp_dec)
    return ok


if __name__ == "__main__":
    if sys.argv[1] == "roundtrip":
        ok = roundtrip(sys.argv[2], sys.argv[3])
        print("往返测试:", "✓ 完全一致" if ok else "✗ 有差异")
    elif sys.argv[1] == "pack":
        plain = build_wxapkg(sys.argv[2])
        blob = encrypt_pc_pkg(plain, sys.argv[3])
        with open(sys.argv[4], "wb") as f:
            f.write(blob)
        print(f"已输出: {sys.argv[4]} ({len(blob)}B)")
