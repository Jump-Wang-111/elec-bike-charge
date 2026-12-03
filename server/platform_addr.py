#!/usr/bin/env python3
"""平台的接口地址: 从同目录的配置文件 platform.json 读 api_base(形如 https://cdamini.99cda.com/cda-mini-program/)。
服务器上所有要访问平台的地方都用它, 每次用时现读, 所以改了配置文件不用重启任何服务。

配置文件由谁改: 部署时放进初始值; 之后续期脚本发现小程序换了地址时自动改(见 platform_check.py); 人也可以直接改。
它是服务器上的状态文件, 不入库; 仓库里留的是模板 platform.example.json。

命令行: python3 platform_addr.py host       只输出主机名(给 iptables.sh 用)
        python3 platform_addr.py api_base   输出完整的接口地址
退出码: 0 成功; 1 读不到或格式不对(原因写在输出里)
测试时可以用环境变量 EV_PLATFORM_CONF 指定另一个配置文件。
"""
import json
import os
import sys
from urllib.parse import urlsplit

DEFAULT_CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "platform.json")


def conf_path():
    return os.environ.get("EV_PLATFORM_CONF", DEFAULT_CONF)


def api_base(path=None):
    """返回接口地址, 末尾带斜杠。读不到或格式不对时抛 RuntimeError, 原因在消息里"""
    p = path or conf_path()
    try:
        with open(p, encoding="utf-8") as f:
            o = json.load(f)
    except FileNotFoundError:
        raise RuntimeError("没有配置文件 %s" % p)
    except (OSError, ValueError) as e:
        raise RuntimeError("读不了 %s: %r" % (p, e))
    u = o.get("api_base")
    if not isinstance(u, str):
        raise RuntimeError("%s 里没有 api_base" % p)
    s = urlsplit(u)
    # 必须是 https。唯一的例外是本机回环地址上的 http: 只给自检里的模拟平台用
    scheme_ok = s.scheme == "https" or (s.scheme == "http" and s.hostname in ("127.0.0.1", "localhost", "::1"))
    if (not scheme_ok or not s.hostname or s.query or s.fragment or not s.path.endswith("/")
            or any(ch in u for ch in " \t\r\n")):
        raise RuntimeError("%s 里的 api_base 不是 https://主机/路径/ 的形式: %r" % (p, u))
    return u


def host(path=None):
    return urlsplit(api_base(path)).hostname


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        fn = {"host": host, "api_base": api_base}.get(cmd)
        if fn is None:
            print(__doc__)
            return 1
        print(fn())
        return 0
    except RuntimeError as e:
        print("读不到平台的接口地址: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
