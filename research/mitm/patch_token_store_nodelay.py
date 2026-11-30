#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 关掉 Nagle 算法(连接上打开 TCP_NODELAY)。只新增一行。

为什么: 2026-11-30 保持连接(patch_token_store_keepalive.py)上线后从外面实测, 同一条连接上每个请求要 105 毫秒左右,
而应答的头 29 毫秒就到了, 正文要等到 105 毫秒才到。原因是服务的应答分两次写(头一次, 正文一次), Nagle 算法规定:
前一段还没被对方确认时, 小的数据段不能发。新连接一开始对方会立刻确认, 所以 HTTP/1.0 时代(每个请求一条新连接)看不出问题;
连接保持久了对方改成延迟确认, 正文就要干等到对方确认为止(实测 75 毫秒左右)。
关掉 Nagle 之后正文立刻发出。应答都很短, 关掉它不会带来问题。

依赖: 保持连接补丁已经打上(锚点是它加的那一行 timeout)。没有打上就不修改。
锚点必须恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。只新增行。

用法: patch_token_store_nodelay.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

A1 = '    timeout = 65                    # 连接空闲超过这么多秒就由服务器关掉(每条保持连接占一个线程)\n'
N1 = A1 + ('    disable_nagle_algorithm = True  # 2026-11-30, patch_token_store_nodelay.py: 应答分"头"和"正文"两次写, '
           '不关 Nagle 时正文要等对方确认了头才发得出(公网实测每个请求多等 75 毫秒)\n')


def main():
    s = open(P, encoding="utf-8").read()
    if "disable_nagle_algorithm = True" in s:
        print("already patched")
        return 0
    if s.count(A1) != 1:
        print(f"anchor count={s.count(A1)}: 不修改(要先打保持连接补丁)")
        return 1
    new = s.replace(A1, N1)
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
