#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 增加 GET /devices (设备位置表)。
就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
三个锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。

用法: patch_token_store.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

A1 = 'STATE = "/opt/evcharge/token.json"\n'
N1 = A1 + 'DEVICES_FILE = "/opt/mitm/data/devices.json"  # 设备位置表, 由 evcharge-devices.timer 生成\n'

A2 = '''                self._json(503, {"ok": False, "msg": "尚无令牌，等待PC推送"})
        else:
            self._json(404, {"ok": False})
'''
N2 = '''                self._json(503, {"ok": False, "msg": "尚无令牌，等待PC推送"})
        elif self.path.startswith("/devices"):
            # 设备位置表 {fetchedAt, count, devices:{GID:{lat,lng,address,name}}}
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                with open(DEVICES_FILE, "rb") as f:
                    data = f.read()
            except OSError:
                self._json(503, {"ok": False, "msg": "设备位置表尚未生成"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self._json(404, {"ok": False})
'''

A3 = '  GET  /token?key=...    手机App取最新令牌（必须带正确密钥）\n'
N3 = A3 + '  GET  /devices?key=...  手机App取设备位置表（GID→经纬度/地址，必须带正确密钥）\n'


def main():
    s = open(P, encoding="utf-8").read()
    if "DEVICES_FILE" in s:
        print("already patched")
        return 0
    for a in (A1, A2, A3):
        if s.count(a) != 1:
            print(f"anchor count={s.count(a)} for {a[:50]!r}: 不修改")
            return 1
    new = s.replace(A1, N1).replace(A2, N2).replace(A3, N3)
    tmp, pyc = P + ".new", P + ".new.pyc"
    open(tmp, "w", encoding="utf-8").write(new)
    try:
        py_compile.compile(tmp, cfile=pyc, doraise=True)
    except Exception as e:
        print("patched file does not compile:", e)
        return 1
    finally:
        os.remove(tmp)
        if os.path.exists(pyc):
            os.remove(pyc)
    bak = P + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(P, bak)
    open(P, "w", encoding="utf-8").write(new)
    print("patched; backup at", bak)
    return 0


sys.exit(main())
