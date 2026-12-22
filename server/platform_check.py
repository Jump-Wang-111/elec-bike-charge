#!/usr/bin/env python3
"""读出"服务器上当前安装的充电小程序"用的接口地址, 和配置文件比; 地址变了就改配置、重装拦截规则。
续期脚本(renew.py)在没截到令牌时调用: 平台换域名(2026-11-28 出过一次, 见契约文档第二章"续期")是它唯一能自己修好的故障。

小程序包: 微信电脑版把它放在 applet/packages/<小程序编号>/<版本号>/__APP__.wxapkg, 整个包用小程序编号加密。
解法和 research/miniprogram/wxapkg_tool.py 相同:
  开头 6 个字节是 V1MMWX; 接着 1024 字节是 AES-256-CBC 加密的(密钥 = PBKDF2-SHA1(小程序编号, "saltiest", 1000 次, 32 字节),
  初向量 = "the iv: 16 bytes"), 解出来取前 1023 字节; 其余每个字节与小程序编号的倒数第二个字符异或。
  AES 这一步用系统的 openssl 命令做, 这里只要 Python 的标准库。2026-11-30 核对过: 结果与 wxapkg_tool.py 逐字节相同。
解开后, 接口地址在整个包里恰好出现一次, 形如 serverUrl:"https://主机/路径/"(57、58 两个版本各核对过一次)。
出现 0 次或不止一次都算读不出来, 不猜。

命令行: python3 platform_check.py            只检查, 输出一行 JSON, 不改任何东西
        python3 platform_check.py --apply    地址变了才动手: 改配置文件, 重新运行同目录的 iptables.sh
退出码: 0 成功; 1 读不出来, 或者要动手而没有做成(原因在输出里)。
测试时用环境变量 EV_MP_PACKAGES 指定一个代替 /home/wxuser/.xwechat/radium/users 的目录, EV_PLATFORM_CONF 指定配置文件,
EV_IPTABLES 指定一个代替规则脚本的程序。
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                     # python -I 不会自动加上脚本所在的目录
import platform_addr  # noqa: E402

MP_APPID = "wx4585a754e4a51df5"                 # 车充安充电助手
USERS_DIR = "/home/wxuser/.xwechat/radium/users"
IPTABLES = os.environ.get("EV_IPTABLES") or os.path.join(HERE, "iptables.sh")     # EV_IPTABLES 仅供自检
IV = b"the iv: 16 bytes"
PATTERN = rb'serverUrl:"(https://[^"\s]+/)"'
Info = namedtuple("Info", "configured package version path")


class CheckError(Exception):
    """读不出地址, 或者应用不了。内容是原因, 不带任何敏感信息"""


def users_dir():
    return os.environ.get("EV_MP_PACKAGES", USERS_DIR)


def newest_package():
    """(路径, 版本号): 版本号最大的那个 __APP__.wxapkg。找不到时抛 CheckError"""
    pattern = os.path.join(users_dir(), "*", "applet", "packages", MP_APPID, "*", "__APP__.wxapkg")
    cands = []
    for p in glob.glob(pattern):
        n = os.path.basename(os.path.dirname(p))
        if n.isdigit():
            cands.append((int(n), p))
    if not cands:
        raise CheckError("找不到小程序包: %s" % pattern)
    ver, path = max(cands)
    return path, ver


def decrypt(raw, appid=MP_APPID):
    """解开一个加密的小程序包, 返回解开的字节"""
    if len(raw) < 1030 or raw[:6] != b"V1MMWX":
        raise CheckError("小程序包的开头不对(不是 V1MMWX 加密包, 可能是 %d 字节的不完整文件)" % len(raw))
    key = hashlib.pbkdf2_hmac("sha1", appid.encode(), b"saltiest", 1000, 32)
    r = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-K", key.hex(), "-iv", IV.hex(), "-nosalt", "-nopad"],
                       input=raw[6:1030], capture_output=True, timeout=30)
    if r.returncode != 0 or len(r.stdout) != 1024:
        raise CheckError("openssl 解密没有成功: %s" % r.stderr.decode("utf-8", "replace").strip()[:120])
    table = bytes(i ^ ord(appid[-2]) for i in range(256))
    return r.stdout[:1023] + raw[1030:].translate(table)


def package_api_base(path):
    """小程序包里的接口地址。恰好出现一次才返回, 否则抛 CheckError"""
    with open(path, "rb") as f:
        plain = decrypt(f.read())
    found = re.findall(PATTERN, plain)
    if len(found) != 1:
        raise CheckError("小程序包里的接口地址出现了 %d 次(应当恰好 1 次), 不猜" % len(found))
    return found[0].decode("ascii")


def check():
    """比较配置里的地址和小程序包里的地址。不改动任何东西。读不出来时抛 CheckError"""
    configured = platform_addr.api_base()
    path, ver = newest_package()
    return Info(configured, package_api_base(path), ver, path)


def apply(info):
    """改配置文件, 重装拦截规则。返回规则脚本的输出。任何一步失败都抛 CheckError(配置文件只会被完整地替换)"""
    conf = platform_addr.conf_path()
    tmp = conf + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"api_base": info.package,
                   "note": "充电平台小程序的接口地址。由 platform_check.py 于 %s UTC 从小程序包 %d 号版本读出并更新(上一次是 %s)"
                           % (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), info.version, info.configured)},
                  f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, conf)
    r = subprocess.run([IPTABLES], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise CheckError("配置已改, 但重装拦截规则没有成功(退出码 %d): %s" % (r.returncode, (r.stdout + r.stderr).strip()[-300:]))
    return r.stdout.strip()


def main():
    try:
        info = check()
    except (CheckError, RuntimeError) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    out = {"configured": info.configured, "package": info.package, "version": info.version,
           "changed": info.package != info.configured, "path": info.path}
    if "--apply" in sys.argv[1:] and out["changed"]:
        try:
            out["applied"] = apply(info)
        except (CheckError, OSError, subprocess.SubprocessError) as e:
            out["error"] = str(e)
            print(json.dumps(out, ensure_ascii=False))
            return 1
    elif "--apply" in sys.argv[1:]:
        out["applied"] = "地址没有变, 什么都没做"
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
