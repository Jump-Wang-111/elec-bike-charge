#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 增加"App 更新"的两个接口。
需要先打过 patch_token_store.py(/devices 接口)、patch_token_store_gids.py(按编号过滤)、patch_token_store_fixes.py(/fix 与 /fixes)。

  GET  /app/latest?key=...   最新版本的信息 {ok, release}: 版本号、版本名、大小、SHA-256、更新内容、发布时间、签名证书的指纹。
                             还没发布过时 release 为 null
  GET  /app/apk?key=...      最新版本的安装包。支持 Range(断点续传): 回 206 和 Content-Range; 起点超出文件回 416;
                             Range 写得不对时当作没带, 回完整的 200

版本信息在 /opt/evcharge/app/release.json, 安装包在同一个目录, 都由 app_release.py 发布和更换(发布不用重启服务)。
两个接口都要带密钥, 和其它接口一样计入限速。文件分块读着发, 不一次读进内存。

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
四个锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。
只新增行, 不改动也不删除任何原有行。

用法: patch_token_store_app.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

# 1. 存放位置: 加在现场记录的常量后面
A1 = 'FIXES_FILE = "/opt/evcharge/fixes.json"\nFIXES_LOCK = "/opt/evcharge/fixes.lock"\n'
N1 = A1 + '''APP_DIR = "/opt/evcharge/app"                # App 的安装包和版本信息 release.json 都在这里, 由 app_release.py 发布
APP_RELEASE = APP_DIR + "/release.json"
APP_NOTES_MAX = 4000      # 更新内容最多多少个字
'''

# 2. 读版本信息、发安装包: 加在 class H 之前
A2 = '\n\nclass H(BaseHTTPRequestHandler):\n'
N2 = '''

# ---------- App 更新(2026-11-26, patch_token_store_app.py) ----------
# APP_RELEASE(版本信息)由 app_release.py 在发布时写进 APP_DIR: {"versionCode": 版本号, "versionName": "版本名",
#   "file": "evcharge-<版本号>.apk", "size": 字节数, "sha256": "安装包的校验值", "signer": "签名证书的 SHA-256",
#   "notes": "更新内容", "published": "发布时间(UTC)"}。这里每次请求都重新读它, 所以发布新版本不用重启服务。
# 读不出来或内容不对时应答 503, 不猜。


def _app_int(s):
    """把 Range 里的一个数字转成整数; 不是非负整数返回 None"""
    return int(s) if s and s.isascii() and s.isdigit() else None


def _app_release():
    """读版本信息, 返回发给 App 的那一部分(字典)。还没发布过返回 None; 读不出来或内容不对抛异常(调用方应答 503)"""
    try:
        with open(APP_RELEASE, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError("读不了文件：" + str(e))
    except ValueError as e:
        raise ValueError("不是有效的版本信息文件：" + str(e))
    hexdigits = set("0123456789abcdef")
    name = d.get("file") if isinstance(d, dict) else None
    # 文件名只允许字母、数字、点、横线、下划线, 并且以字母或数字开头: 这样就不可能带着路径
    ok = isinstance(name, str) and name.endswith(".apk") and name[0].isascii() and name[0].isalnum() \\
        and all(c.isascii() and (c.isalnum() or c in "._-") for c in name)
    ok = ok and type(d.get("versionCode")) is int and d["versionCode"] > 0
    ok = ok and isinstance(d.get("versionName"), str) and 0 < len(d["versionName"]) <= 40
    ok = ok and type(d.get("size")) is int and d["size"] > 0
    ok = ok and isinstance(d.get("sha256"), str) and len(d["sha256"]) == 64 and set(d["sha256"]) <= hexdigits
    ok = ok and isinstance(d.get("signer"), str) and len(d["signer"]) == 64 and set(d["signer"]) <= hexdigits
    ok = ok and isinstance(d.get("notes"), str) and len(d["notes"]) <= APP_NOTES_MAX
    ok = ok and isinstance(d.get("published"), str) and 0 < len(d["published"]) <= 40
    if not ok:
        raise ValueError("内容不对")
    return {k: d[k] for k in ("versionCode", "versionName", "size", "sha256", "signer", "notes", "published", "file")}


def _app_send_apk(h):
    """把最新版本的安装包发给 h(正在处理的这个请求)。支持 Range 断点续传。出错时由这里直接应答, 不向调用方抛异常"""
    try:
        rel = _app_release()
    except Exception as e:
        h._json(503, {"ok": False, "msg": "版本信息读不出来：" + str(e)})
        return
    if rel is None:
        h._json(404, {"ok": False, "msg": "服务器上还没有发布过安装包"})
        return
    try:
        f = open(os.path.join(APP_DIR, rel["file"]), "rb")
        size = os.fstat(f.fileno()).st_size
    except OSError as e:
        h._json(503, {"ok": False, "msg": "安装包不在服务器上：%s（%s）" % (rel["file"], e)})
        return
    if size != rel["size"]:
        f.close()
        h._json(503, {"ok": False, "msg": "安装包和版本信息对不上：文件是 %d 字节，版本信息里写的是 %d 字节" % (size, rel["size"])})
        return
    start, end, partial = 0, size - 1, False      # 要发送的字节范围, 两端都包含; partial 表示只发其中一段
    rng = h.headers.get("Range")
    if rng:
        unit, _, spec = rng.strip().partition("=")
        a, _, b = spec.strip().partition("-")
        a, b = _app_int(a.strip()), _app_int(b.strip())
        if unit.strip().lower() == "bytes" and "," not in spec:
            if a is not None and a < size:            # "a-b" 或 "a-": 从第 a 个字节开始
                start, partial = a, True
                if b is not None:
                    if b < a:
                        start, partial = 0, False     # 首尾写反了: 当作没带 Range
                    else:
                        end = min(b, end)
            elif a is None and b is not None and b > 0:     # "-n": 最后 n 个字节
                start, partial = max(size - b, 0), True
            elif a is not None:                       # 起点超出了文件
                h.send_response(416)
                h.send_header("Content-Range", "bytes */%d" % size)
                h.send_header("Content-Length", "0")
                h.end_headers()
                f.close()
                return
    try:
        h.send_response(206 if partial else 200)
        h.send_header("Content-Type", "application/vnd.android.package-archive")
        h.send_header("Content-Length", str(end - start + 1))
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("ETag", '"' + rel["sha256"] + '"')
        h.send_header("Cache-Control", "no-cache")
        if partial:
            h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        h.end_headers()
        f.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = f.read(min(65536, left))
            if not chunk:
                break         # 文件在发送途中变短了: 发出去的会比 Content-Length 少, 客户端会判为没有传完
            try:
                h.wfile.write(chunk)
            except OSError:
                return         # 客户端断开了(比如暂停下载)
            left -= len(chunk)
    finally:
        f.close()


class H(BaseHTTPRequestHandler):
'''

# 3. GET /app/latest 与 /app/apk: 加在 do_GET 最后的 404 之前
A3 = '''            self._json(200, {"ok": True, "fixes": fixes})
        else:
            self._json(404, {"ok": False})

    def do_POST(self):
'''
N3 = '''            self._json(200, {"ok": True, "fixes": fixes})
        elif self.path.startswith("/app/latest"):
            # App 更新: 最新版本的信息 {ok, release}。还没发布过时 release 为 null
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                rel = _app_release()
            except Exception as e:
                self._json(503, {"ok": False, "msg": "版本信息读不出来：" + str(e)})
                return
            self._json(200, {"ok": True, "release": rel})
        elif self.path.startswith("/app/apk"):
            # App 更新: 最新版本的安装包, 支持 Range(断点续传)
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                _app_send_apk(self)
            except Exception as e:
                self._json(500, {"ok": False, "msg": "发送安装包时出错：" + str(e)})
        else:
            self._json(404, {"ok": False})

    def do_POST(self):
'''

# 4. 文件头的接口说明
A4 = '  GET  /fixes?key=...   手机App取每台桩的位置(记录最多的一组)、条数和名字（必须带正确密钥）\n'
N4 = A4 + '  GET  /app/latest?key=...   手机App取最新版本的信息(版本号、大小、校验值、更新内容)；还没发布过时 release 为 null\n' \
          '  GET  /app/apk?key=...      手机App取最新版本的安装包，支持 Range 断点续传（必须带正确密钥）\n'


def main():
    s = open(P, encoding="utf-8").read()
    if "APP_DIR" in s:
        print("already patched")
        return 0
    if "FIXES_FILE" not in s:
        print("需要先运行 patch_token_store.py、patch_token_store_gids.py、patch_token_store_fixes.py: 不修改")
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
