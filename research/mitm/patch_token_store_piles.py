#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 增加"全校充电桩的名单"接口(2026-12-02)。
名单改为在服务器上维护: 加桩、删桩只改服务器上的文件, 不用发新的安装包。
需要先打过 patch_token_store_fixes.py(GET /fixes 的路由)和 patch_token_store_proxy.py(这里用它的 PROXY_DIR 找辅助文件)。

  GET /piles?key=...     手机App取全校充电桩的名单: {ok, version, count, piles: [{gid, name, lat, lng, address}]}。
                         version 是名单文件内容的 SHA-256
  GET /piles?key=...     同上, 但请求带 If-None-Match: "<version>" 而 App 手里那份的版本和服务器上的一样时, 回 304(没有正文)

名单文件 /opt/evcharge/school_piles.json 用 research/mitm/publish_piles.py 发布(替换文件, 不用重启服务)。
每次请求按文件的大小和修改时间判断文件换没换, 换了就重新读; 读进来时用 /opt/mitm/piles_rules.py 核对
(和发布工具、自检是同一份规则)。文件不存在、读不出来或核对不过时回 503 并写明原因, 不拿旧名单顶替。
密钥不对 403; 计入原有的限速(每个来源地址每分钟 60 个); 不逐条记日志(同代理接口)。

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
四个锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。
只新增行, 不改动也不删除任何原有行。

用法: patch_token_store_piles.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

# 1. 不逐条记日志: 加在代理接口那段 log_request 里(它已经为 /platform/ 跳过了记录)
A1 = '        # 写坏的请求在给 self.path 赋值之前就会被要求记日志, 所以这里要容错地读\n'
N1 = A1 + ('        # 全校名单接口(GET /piles)也不逐条记日志: 每次 App 启动都会来问一次, 和代理接口一样只关心次数、不记来源\n'
           '        if getattr(self, "path", "").startswith("/piles"):\n'
           '            return\n')

# 2. 读名单文件: 加在 class H 之前
A2 = '\n\nclass H(BaseHTTPRequestHandler):\n'
N2 = '''

# ---------- 全校充电桩的名单(2026-12-02, patch_token_store_piles.py) ----------
# 名单在服务器上维护: /opt/evcharge/school_piles.json, 用 publish_piles.py 发布(替换文件, 不用重启)。
# 每次请求按文件的大小和修改时间判断文件换没换, 换了就重新读并用 piles_rules.py 核对(和发布工具、自检是同一份规则)。
# 文件不存在、读不出来、核对不过: 接口回 503 并写明原因, 不拿旧名单顶替
PILES_FILE = "/opt/evcharge/school_piles.json"
_piles_cache = {"stat": None, "version": None, "piles": None, "error": None}
_piles_lock = threading.Lock()


def _piles_load():
    """返回 (版本, 名单); 文件读不出来或核对不过时抛 RuntimeError, 消息就是原因"""
    try:
        st = os.stat(PILES_FILE)
    except OSError as e:
        raise RuntimeError("名单文件 %s 读不出来: %s" % (PILES_FILE, e.strerror or e))
    key = (st.st_mtime_ns, st.st_size, st.st_ino)     # 内容没变只是重写了一遍: 版本不变(版本只看内容), 只是重新读一次
    with _piles_lock:
        if _piles_cache["stat"] == key:
            if _piles_cache["error"]:
                raise RuntimeError(_piles_cache["error"])
            return _piles_cache["version"], _piles_cache["piles"]
    error = None
    try:
        import sys
        sys.path.insert(0, PROXY_DIR)          # piles_rules.py 和 platform_addr.py 放在一起
        import piles_rules
        version, piles = piles_rules.check(open(PILES_FILE, "rb").read())
    except Exception as e:                     # 文件在这期间被换了、规则文件缺失、核对不过
        version = piles = None
        error = "全校名单读不出来或不合格: %s: %s" % (type(e).__name__, e)
    with _piles_lock:
        _piles_cache.update(stat=key, version=version, piles=piles, error=error)
    if error:
        raise RuntimeError(error)
    return version, piles


class H(BaseHTTPRequestHandler):
'''

# 3. GET /piles: 加在 do_GET 的 /fixes 之前
A3 = '        elif self.path.startswith("/fixes"):\n'
N3 = '''        elif self.path.startswith("/piles"):
            # 全校充电桩的名单。App 带上 If-None-Match(它手里那份的版本)而版本没有变: 回 304, 不发正文
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                version, piles = _piles_load()
            except Exception as e:
                self._json(503, {"ok": False, "msg": str(e)})
                return
            if self.headers.get("If-None-Match", "").strip() == '"%s"' % version:
                self.send_response(304)
                self.send_header("ETag", '"%s"' % version)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                return
            # 和 _json 一样的应答, 多带一个 ETag(版本), App 下一次带着它来问
            data = json.dumps({"ok": True, "version": version, "count": len(piles), "piles": piles}, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("ETag", '"%s"' % version)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/fixes"):
'''

# 4. 文件头的接口说明
A4 = '  GET  /app/apk?key=...      手机App取最新版本的安装包，支持 Range 断点续传（必须带正确密钥）\n'
N4 = A4 + '  GET  /piles?key=...   手机App取全校充电桩的名单（在服务器上维护：/opt/evcharge/school_piles.json，用 publish_piles.py 发布；' \
          '请求带 If-None-Match 而名单没有变时回 304）\n'


def main():
    s = open(P, encoding="utf-8").read()
    if "PILES_FILE" in s:
        print("already patched")
        return 0
    for need in ("FIXES_FILE", "PROXY_DIR"):
        if need not in s:
            print("需要先运行 patch_token_store_fixes.py 和 patch_token_store_proxy.py(文件里没有 %s): 不修改" % need)
            return 1
    for a in (A1, A2, A3, A4):
        if s.count(a) != 1:
            print(f"anchor count={s.count(a)} for {a[:50]!r}: 不修改")
            return 1
    new = s.replace(A1, N1).replace(A2, N2).replace(A3, N3).replace(A4, N4)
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
