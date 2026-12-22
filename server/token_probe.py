#!/usr/bin/env python3
"""验证一个新令牌能不能用: 用它向平台查充电桩的状态(chargingBike.do)。capture.py(代理程序)截到新令牌时调用, verify_capture.py 核对时也调用。

平台怎么回答(2026-11-23、2026-12-22 两次实测, 见契约文档第二章"续期"):
  平台先查令牌, 再查设备。令牌不对(不带、乱编的、已经被换掉的)时, 查哪一台桩都回 code=02 "用户令牌校验失败";
  令牌有效时, 桩在线回 00, 桩离线回 400 "设备处于离线状态!"。
  没有在平台注册的账号也拿得到令牌, 但查桩回 400 "用户不存在或已注销", 这样的令牌推上去 App 查不出数据(2026-11-23)。
所以 00 证明"令牌有效、账号也注册了"; "设备处于离线状态!"只证明令牌有效。

做法: 依次查 GIDS 里的两台桩(不在同一栋楼), 第一台回"设备处于离线状态!"才查第二台。返回 (code, msg):
  第一台回 00                        ("00", 平台的 msg)
  第一台离线, 第二台回 00             ("00", 平台的 msg)
  两台都回"设备处于离线状态!"          ("00", 写明: 令牌有效, 但账号有没有注册没有验证到)    照常推送, 这句话记在结果里
  别的回答(02、用户不存在或已注销、该设备不支持计量模式…)  (那一台的 code, msg)   不能用, 不再查下一台
  读不到平台的地址、网络异常           ("ERR", 原因)    推送线程 30 秒后重新验证(见 capture.py)
第一台不是 00 也不是离线时不再查第二台: 02 和"用户不存在或已注销"和查哪台桩无关, 第二台也会这么回;
别的回答(2026-12-22 见过"该设备不支持计量模式")说明这台桩已经不适合用来验证, 不猜, 按不能用处理, 让续期发邮件。
"设备处于离线状态!"按原文比。平台改了这句话, 就回到 2026-12-22 之前的行为(不推送、发邮件), 不会把不能用的令牌推出去。
只用标准库。平台的接口地址每次从 platform.json 现读(platform_addr.py), 平台换域名后不用重启代理。
自检: selftest_token_probe.py。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))      # 服务器上是 /opt/evcharge; 其余脚本都在同一个目录里
sys.path.insert(0, HERE)
import platform_addr   # noqa: E402

GIDS = ("FFFF000102078890", "FFFF000102116557")   # 验证用的两台桩: 理工大学信息科学实验楼南侧、北京理工大学5号教学楼1号机(学校名单上的, 不在同一栋楼)
OFFLINE = "设备处于离线状态!"
OPERATOR = "100664"
TIMEOUT = 10


def _ask(url, openid, token, gid):
    """问一台桩。返回 (code, msg)。网络异常、HTTP 出错、回答不是 JSON 对象时抛异常"""
    body = urllib.parse.urlencode({
        "openId": openid, "operatorId": OPERATOR,
        "timestamp": str(int(time.time() * 1000)), "GID": gid}).encode()
    req = urllib.request.Request(url, data=body, headers={"authorization": token})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        o = json.loads(r.read().decode("utf-8", "replace"))
    if not isinstance(o, dict):
        raise ValueError("平台的回答不是 JSON 对象")
    return str(o.get("code")), str(o.get("msg"))


def probe(openid, token):
    """返回 (code, msg), 每一种结果的含义见文件开头"""
    try:
        url = platform_addr.api_base() + "chargingBike.do"
    except RuntimeError as e:
        return "ERR", str(e)
    try:
        code, msg = _ask(url, openid, token, GIDS[0])
    except Exception as e:
        return "ERR", repr(e)[:120]
    if code == "00" or msg.strip() != OFFLINE:
        return code, msg
    try:
        code2, msg2 = _ask(url, openid, token, GIDS[1])
    except Exception as e:
        return "ERR", "第一台(%s)回 code=%s %s; 问第二台(%s)时出错: %s" % (GIDS[0], code, msg, GIDS[1], repr(e)[:100])
    if code2 == "00":
        return code2, msg2
    if msg2.strip() == OFFLINE:
        return "00", ("验证用的两台桩(%s、%s)都回 code=%s %s。平台先查令牌, 令牌不对一律回 02(2026-12-22 实测), 所以令牌有效; 账号有没有注册没有验证到"
                      % (GIDS[0], GIDS[1], code2, msg2))
    return code2, msg2
