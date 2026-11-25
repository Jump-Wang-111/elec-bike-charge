#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 的 GET /devices 增加"按设备编号过滤"(gids 参数)。
需要先打过 patch_token_store.py(它增加 /devices 接口本身)。

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
三个锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。
只新增行, 不改动也不删除任何原有行。

用法: patch_token_store_gids.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

# 1. 解析查询参数的方法(原有代码在 _key_ok 里内联解析, 不去动它)
A1 = '''        return hmac.compare_digest(got, ACCESS_KEY)

    # ---------- 路由 ----------
'''
N1 = '''        return hmac.compare_digest(got, ACCESS_KEY)

    def _query(self):
        from urllib.parse import parse_qs, urlparse
        return parse_qs(urlparse(self.path).query)

    # ---------- 路由 ----------
'''

# 2. /devices: 读完文件后, 带了 gids 就只保留这些设备
A2 = '''                self._json(503, {"ok": False, "msg": "设备位置表尚未生成"})
                return
            self.send_response(200)
'''
N2 = '''                self._json(503, {"ok": False, "msg": "设备位置表尚未生成"})
                return
            gids = self._query().get("gids", [""])[0]
            if gids:
                # 只返回指定的设备: App 传自己列表里的几台, 响应约 1KB(整张表 388KB)。其余字段原样保留
                try:
                    table = json.loads(data)
                except ValueError:
                    self._json(503, {"ok": False, "msg": "设备位置表格式异常"})
                    return
                if not isinstance(table, dict) or not isinstance(table.get("devices"), dict):
                    self._json(503, {"ok": False, "msg": "设备位置表格式异常"})
                    return
                wanted = dict.fromkeys(g for g in gids.split(",") if g)
                found = {g: table["devices"][g] for g in wanted if g in table["devices"]}
                data = json.dumps(dict(table, count=len(found), devices=found),
                                  ensure_ascii=False, separators=(",", ":")).encode()
            self.send_response(200)
'''

# 3. 文件头的接口说明
A3 = '  GET  /devices?key=...  手机App取设备位置表（GID→经纬度/地址，必须带正确密钥）\n'
N3 = A3 + '  GET  /devices?key=...&gids=G1,G2  同上，但只返回这些设备（响应约1KB）；不带gids返回整张表（388KB）\n'


def main():
    s = open(P, encoding="utf-8").read()
    if "def _query" in s:
        print("already patched")
        return 0
    if "DEVICES_FILE" not in s:
        print("需要先运行 patch_token_store.py(增加 /devices 接口): 不修改")
        return 1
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
