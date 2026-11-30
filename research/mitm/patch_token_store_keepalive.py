#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 打开"保持连接"(HTTP/1.1 持久连接)。

原先是 HTTP/1.0: 每个请求应答完就关闭连接, App 每发一个请求都要重新建一次 TCP 连接、再过一次公网网关——
网络不稳时最容易失败的正是这一步。改成 HTTP/1.1 之后, App 一次"全部刷新"的几个请求可以走同一条连接。

保持连接带来一条必须处理的规则: 一个请求如果没把请求体读完就应答了(例如没带密钥直接回 403), 剩下的请求体
会留在连接里, 被服务器当成下一个请求的开头。HTTP/1.0 时每个请求后连接就关了, 看不出这个问题。
所以这个补丁让每个请求记下"请求体还有多少字节没读", 下一个请求开始前先把剩下的读完丢掉(H._drain)。
服务所有的应答都带 Content-Length(HTTP/1.1 保持连接的前提), 自检里逐个接口核对过。
空闲的连接 timeout 秒后由服务器关掉(每条保持连接占一个线程, 不能无限留着)。

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
锚点必须恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。只新增行。

用法: patch_token_store_keepalive.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

A1 = '''class H(BaseHTTPRequestHandler):
    def _json(self, code, obj):
'''
N1 = '''class _LeftReader:
    """包在连接的读文件外面: 请求体每读走一段, 就从"还没读的字节数"里扣掉(保持连接要用, 见 H._drain)"""
    def __init__(self, f, h):
        self._f, self._h = f, h

    def read(self, n=-1):
        b = self._f.read(n)
        self._h._left = 0 if n is None or n < 0 else max(0, self._h._left - len(b))
        return b

    def readline(self, *a):
        return self._f.readline(*a)

    def __getattr__(self, name):
        return getattr(self._f, name)     # close、closed 等都交给里层的文件(连接结束时标准库会调 rfile.close())


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # 2026-11-30, patch_token_store_keepalive.py: 保持连接(原先是 HTTP/1.0, 每个请求后关闭连接)
    timeout = 65                    # 连接空闲超过这么多秒就由服务器关掉(每条保持连接占一个线程)

    def parse_request(self):
        ok = super().parse_request()
        if ok:
            # 记下这个请求的请求体有多少字节没读, 并让读请求体的操作记账
            try:
                self._left = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._left = 0
            if self.headers.get("Transfer-Encoding"):
                self.close_connection = True      # 分块传输的请求体这里读不了长度: 应答后关掉连接
            raw = getattr(self, "_raw_rfile", None)
            if raw is None:
                raw = self._raw_rfile = self.rfile
            self.rfile = _LeftReader(raw, self)
        return ok

    def _drain(self):
        """上一个请求如果没把请求体读完(比如没带密钥就直接回了 403), 先读完丢掉, 不然它会留在连接里被当成下一个请求。
        剩下的超过 1 MB 就不读了, 直接关掉这条连接"""
        left = getattr(self, "_left", 0)
        if left <= 0:
            return
        if left > 1048576:
            self.close_connection = True
            return
        while left > 0:
            b = self._raw_rfile.read(min(left, 65536))
            if not b:
                break
            left -= len(b)
        self._left = 0

    def handle_one_request(self):
        self._drain()
        super().handle_one_request()

    def log_error(self, fmt, *args):
        if fmt.startswith("Request timed out"):
            return                 # 空闲的保持连接到了 timeout 被关掉, 是正常现象, 不记日志
        super().log_error(fmt, *args)

    def _json(self, code, obj):
'''


def main():
    s = open(P, encoding="utf-8").read()
    if 'protocol_version = "HTTP/1.1"' in s:
        print("already patched")
        return 0
    if s.count(A1) != 1:
        print(f"anchor count={s.count(A1)}: 不修改")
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
