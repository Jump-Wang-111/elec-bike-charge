#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 修一处日志脱敏的缺陷(2026-12-02)。
原来的打码只处理密钥在第一个参数位置的请求("?key=…"): 密钥不在第一个位置时(例如 /devices?gids=…&key=…), 密钥会原样记进日志。
App 发的请求密钥都在第一个位置, 不受影响; 部署脚本的验证段(proxy、piles、byid 一步)把密钥放在后面, 每次验证都把真实密钥
记进了服务器的 journal(只有 root 能读, 和密钥文件同一级权限, 所以不是新的暴露, 但和"日志脱敏"的本意不符)。

改法: 在原来那一行之后加一行, 把任何位置的 key= 后面的值换成 ***; 文件开头加 import re(原文件没有导入它)。
不改变记什么: 原有接口照旧逐条记时间、来源地址、路径、状态码(用户 2026-12-02 决定保持)。

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
两个锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。只新增行。

用法: patch_token_store_logmask.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

# 1. 文件开头: 导入 re(加在 import os 之后; os 之前还有别的补丁加的 import math)
A1 = '\nimport os\n'
N1 = '\nimport os\nimport re                              # 2026-12-02 日志脱敏要用(log_message 里), 原来没有导入\n'

# 2. log_message 里原来打码的那一行之后
A2 = '        msg = msg.split("?key=")[0] + ("?key=***" if "?key=" in msg else "")\n'
N2 = A2 + r'''        msg = re.sub(r"([?&]key=)[^&\s]*", r"\1***", msg)        # 2026-12-02: 密钥不在第一个参数位置时也打码
'''


def main():
    s = open(P, encoding="utf-8").read()
    if "([?&]key=)" in s:
        print("already patched")
        return 0
    for a in (A1, A2):
        if s.count(a) != 1:
            print(f"anchor count={s.count(a)} for {a[:50]!r}: 不修改")
            return 1
    new = s.replace(A1, N1).replace(A2, N2)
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
