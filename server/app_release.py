#!/usr/bin/env python3
"""App 安装包的发布工具。在服务器上运行(和令牌服务在同一个目录, 服务器上是 /opt/evcharge), 平时由本机的 publish_apk.py 调用;
自检在临时目录里也用它。目录(默认同目录下的 app/):
  release.json           当前版本的信息(令牌服务每次请求都读它)
  release.prev.json      上一版本的信息(回退用)
  evcharge-<版本号>.apk  安装包, 只留当前版和上一版
  incoming/              publish_apk.py 把文件上传到这里

用法:
  python3 app_release.py show
  python3 app_release.py publish --file <incoming 里的文件名> --version-code N --version-name X --size <字节数>
                                  --sha256 <64 位小写十六进制> --signer <签名证书的 SHA-256> [--notes-file <更新内容的文本文件>]
  python3 app_release.py rollback
  python3 app_release.py clear
  以上都可以加 --dir <目录> 换一个目录(自检用)

规则:
- publish 先核对: incoming 里那个文件的大小、SHA-256 必须和参数一致(上传没有传完就不会被启用); 版本号必须比当前发布的大;
  签名证书的指纹必须和当前发布的一样(不一样的话已经装了的人不能覆盖安装)。任何一项不对都不发布, 文件留在 incoming 里。
- 核对通过后: 文件改名为 evcharge-<版本号>.apk 放进目录, 再写版本信息(先写临时文件、落盘、再替换), 旧的版本信息存成
  release.prev.json; 不再是当前版和上一版的安装包删掉。
- rollback 把上一版换回当前版(之后就没有上一版了)。
- clear 删掉版本信息和所有安装包: 撤掉发布, 或者部署后清掉验证用的假包。
- 同一个时刻只允许一个 publish/rollback/clear 在跑(目录里 .lock 的文件锁; Windows 上没有文件锁, 只影响本地自检)。
退出码: 0 做成了; 1 没有做成, 原因见输出
"""
import argparse
import hashlib
import json
import os
import sys
import time

try:
    import fcntl
except ImportError:      # Windows 上没有 fcntl
    fcntl = None

DEFAULT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app")     # 和令牌服务看的是同一个目录(APP_DIR)
NOTES_MAX = 4000
FIELDS = ("versionCode", "versionName", "file", "size", "sha256", "signer", "notes", "published")
HEXDIGITS = set("0123456789abcdef")
CUR, PREV = "release.json", "release.prev.json"


class ReleaseError(Exception):
    """没有做成; 消息就是原因"""


def valid_release(d):
    """版本信息的内容是否合格(与令牌服务读它时的检查相同)"""
    name = d.get("file") if isinstance(d, dict) else None
    ok = isinstance(name, str) and name.endswith(".apk") and name[0].isascii() and name[0].isalnum() \
        and all(c.isascii() and (c.isalnum() or c in "._-") for c in name)
    ok = ok and type(d.get("versionCode")) is int and d["versionCode"] > 0
    ok = ok and isinstance(d.get("versionName"), str) and 0 < len(d["versionName"]) <= 40
    ok = ok and type(d.get("size")) is int and d["size"] > 0
    for k in ("sha256", "signer"):
        ok = ok and isinstance(d.get(k), str) and len(d[k]) == 64 and set(d[k]) <= HEXDIGITS
    ok = ok and isinstance(d.get("notes"), str) and len(d["notes"]) <= NOTES_MAX
    ok = ok and isinstance(d.get("published"), str) and 0 < len(d["published"]) <= 40
    return ok


def read_release(path):
    """读一个版本信息文件。不存在返回 None; 读不出来或内容不对抛 ReleaseError"""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        raise ReleaseError("%s 读不出来：%s" % (os.path.basename(path), e))
    if not valid_release(d):
        raise ReleaseError("%s 的内容不对" % os.path.basename(path))
    return {k: d[k] for k in FIELDS}


def write_json(path, obj):
    """先写临时文件并落盘, 再替换原文件。任何一步失败都抛异常"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def apk_names(d):
    """目录里的安装包文件名"""
    return sorted(n for n in os.listdir(d) if n.startswith("evcharge-") and n.endswith(".apk")
                  and os.path.isfile(os.path.join(d, n)))


class DirLock:
    """改这个目录时的互斥"""

    def __init__(self, d):
        self.d, self.f = d, None

    def __enter__(self):
        os.makedirs(self.d, exist_ok=True)
        self.f = open(os.path.join(self.d, ".lock"), "a")
        try:
            if fcntl is not None:
                fcntl.flock(self.f, fcntl.LOCK_EX)
        except Exception:
            self.f.close()
            raise
        return self

    def __exit__(self, *exc):
        if fcntl is not None:
            fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def publish(d, name, version_code, version_name, size, sha256, signer, notes):
    """核对并发布。返回 (新的版本信息, 被删掉的旧安装包文件名列表)"""
    os.makedirs(os.path.join(d, "incoming"), exist_ok=True)
    if not name or name in (".", "..") or os.path.basename(name) != name:
        raise ReleaseError("文件名不对: %r" % name)
    if type(version_code) is int and version_code > 0 and 0 < len(version_name) <= 40 and type(size) is int and size > 0 \
            and len(sha256) == 64 and set(sha256) <= HEXDIGITS and len(signer) == 64 and set(signer) <= HEXDIGITS \
            and len(notes) <= NOTES_MAX:
        pass
    else:
        raise ReleaseError("参数不合格(版本号、版本名、大小、校验值、签名指纹或更新内容的长短不对)")
    cur = read_release(os.path.join(d, CUR))
    if cur:
        if version_code <= cur["versionCode"]:
            raise ReleaseError("版本号 %d 不比当前发布的 %d 大: 不发布(已经装了新版的人装不回旧版)" % (version_code, cur["versionCode"]))
        if signer != cur["signer"]:
            raise ReleaseError("签名证书的指纹和当前发布的不一样: 装了当前版本的人不能覆盖安装, 不发布")
    src = os.path.join(d, "incoming", name)
    if not os.path.isfile(src):
        raise ReleaseError("incoming 里没有这个文件: " + name)
    real_size = os.path.getsize(src)
    if real_size != size:
        raise ReleaseError("文件是 %d 字节, 参数里说的是 %d 字节(上传没有传完?): 不发布" % (real_size, size))
    real_sha = sha256_of(src)
    if real_sha != sha256:
        raise ReleaseError("文件的 SHA-256 是 %s, 参数里说的是 %s: 不发布" % (real_sha, sha256))
    rel = {"versionCode": version_code, "versionName": version_name, "file": "evcharge-%d.apk" % version_code,
           "size": size, "sha256": sha256, "signer": signer, "notes": notes,
           "published": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    # 先把当前的版本信息存成上一版, 再换文件、写新的版本信息。中途失败时旧的发布仍然完整
    if cur:
        write_json(os.path.join(d, PREV), cur)
    os.replace(src, os.path.join(d, rel["file"]))
    write_json(os.path.join(d, CUR), rel)
    keep = {rel["file"]} | ({cur["file"]} if cur else set())
    removed = []
    for n in apk_names(d):
        if n not in keep:
            os.remove(os.path.join(d, n))
            removed.append(n)
    return rel, removed


def rollback(d):
    """把上一版换回当前版。返回 (换下来的, 换上去的)"""
    cur, prev = read_release(os.path.join(d, CUR)), read_release(os.path.join(d, PREV))
    if not prev:
        raise ReleaseError("没有上一版本的信息(%s): 不能回退" % PREV)
    if cur and cur["versionCode"] == prev["versionCode"]:
        raise ReleaseError("上一版和当前是同一个版本(%d): 没有可回退的" % cur["versionCode"])
    if not os.path.isfile(os.path.join(d, prev["file"])):
        raise ReleaseError("上一版的安装包(%s)不在了: 不能回退" % prev["file"])
    write_json(os.path.join(d, CUR), prev)
    os.remove(os.path.join(d, PREV))
    return cur, prev


def clear(d):
    """删掉版本信息和所有安装包。返回被删掉的文件名"""
    if not os.path.isdir(d):
        return []
    removed = []
    for n in (CUR, PREV, CUR + ".tmp", PREV + ".tmp"):
        p = os.path.join(d, n)
        if os.path.exists(p):
            os.remove(p)
            removed.append(n)
    for n in apk_names(d):
        os.remove(os.path.join(d, n))
        removed.append(n)
    return removed


def describe(tag, rel):
    print("%s: %s (版本号 %d), %d 字节, 发布于 %s" % (tag, rel["versionName"], rel["versionCode"], rel["size"], rel["published"]))
    print("   文件 %s" % rel["file"])
    print("   SHA-256 %s" % rel["sha256"])
    print("   签名证书 %s" % rel["signer"])
    if rel["notes"]:
        print("   更新内容: " + rel["notes"].replace("\n", "\n   "))


def show(d):
    if not os.path.isdir(d):
        print("目录还不存在: %s" % d)
        return
    cur, prev = read_release(os.path.join(d, CUR)), read_release(os.path.join(d, PREV))
    if not cur:
        print("当前发布: 还没有发布过")
    if cur:
        describe("当前", cur)
    if prev:
        describe("上一版", prev)
    print("目录里的安装包: " + (", ".join(apk_names(d)) or "无"))
    inc = os.path.join(d, "incoming")
    files = sorted(os.listdir(inc)) if os.path.isdir(inc) else []
    print("incoming 里: " + (", ".join(files) or "无"))


def main():
    ap = argparse.ArgumentParser(description="App 安装包的发布工具", formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=DEFAULT_DIR)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--file", required=True)
    p.add_argument("--version-code", required=True)
    p.add_argument("--version-name", required=True)
    p.add_argument("--size", required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--signer", required=True)
    p.add_argument("--notes-file")
    sub.add_parser("rollback")
    sub.add_parser("clear")
    sub.add_parser("show")
    a = ap.parse_args()
    try:
        if a.cmd == "show":
            show(a.dir)
            return 0
        with DirLock(a.dir):
            if a.cmd == "publish":
                notes = ""
                if a.notes_file:
                    with open(a.notes_file, encoding="utf-8") as f:
                        notes = f.read().strip()
                rel, removed = publish(a.dir, a.file, int(a.version_code), a.version_name.strip(), int(a.size),
                                       a.sha256.strip().lower(), a.signer.strip().lower(), notes)
                describe("已发布", rel)
                if removed:
                    print("删掉的旧安装包: " + ", ".join(removed))
            elif a.cmd == "rollback":
                out, in_ = rollback(a.dir)
                print("已回退: 当前发布从 %s 换成 %s (版本号 %d)" % (
                    "没有发布" if not out else "%s (版本号 %d)" % (out["versionName"], out["versionCode"]),
                    in_["versionName"], in_["versionCode"]))
            else:
                print("已删除: " + (", ".join(clear(a.dir)) or "(目录里没有版本信息和安装包)"))
        return 0
    except ReleaseError as e:
        print("没有做成:", e)
        return 1
    except (OSError, ValueError) as e:
        print("没有做成: %s: %s" % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
