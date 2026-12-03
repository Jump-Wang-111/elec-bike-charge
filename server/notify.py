#!/usr/bin/env python3
"""发通知邮件。续期脚本(renew.py)调用; 也可以手动发一封测试邮件。
账号在一个只有 root 能读的配置文件里: 同目录的 notify.json(服务器上是 /opt/evcharge/notify.json; 模板是 notify.example.json)
    {"smtp_host": "…", "smtp_port": 465, "user": "发件邮箱", "password": "…", "to": ["收件邮箱", ...]}
连接用 SSL(465 端口), 登录只试一次(AUTH PLAIN), 失败就报原因, 不反复试。
错误信息里不带密码; 邮件正文里不放令牌、密钥、账号编号(内容由调用方给)。

用法: python3 notify.py test      发一封测试邮件
退出码: 0 发出去了; 1 没发出去(原因在输出里)。测试时用环境变量 EV_NOTIFY_CONF 换掉配置文件。
"""
import base64
import json
import os
import smtplib
import sys
import time
from email.message import EmailMessage

CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notify.json")


def load(path=None):
    p = path or os.environ.get("EV_NOTIFY_CONF", CONF)
    try:
        with open(p, encoding="utf-8") as f:
            o = json.load(f)
    except FileNotFoundError:
        raise RuntimeError("没有发信配置 %s" % p)
    except (OSError, ValueError) as e:
        raise RuntimeError("读不了 %s: %r" % (p, e))
    for k in ("smtp_host", "smtp_port", "user", "password", "to"):
        if not o.get(k):
            raise RuntimeError("%s 里缺少 %s" % (p, k))
    return o


def send(subject, body, conf=None):
    """发一封纯文本邮件。成功返回收件人个数; 失败抛 RuntimeError(原因里不带密码)"""
    o = conf or load()
    msg = EmailMessage()
    msg["From"] = o["user"]
    msg["To"] = ", ".join(o["to"])
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        s = smtplib.SMTP_SSL(o["smtp_host"], int(o["smtp_port"]), timeout=20)
    except OSError as e:
        raise RuntimeError("连不上邮件服务器 %s:%s: %s: %s" % (o["smtp_host"], o["smtp_port"], type(e).__name__, e))
    try:
        code, lines = s.ehlo()
        # smtplib 返回的每一行已经去掉了状态码和分隔符, 例如 b"AUTH PLAIN LOGIN"、b"AUTH=PLAIN LOGIN"
        # (2026-11-30 核对过学校邮件服务器的真实应答。之前按带"250-"前缀去匹配, 永远匹配不上)
        mechs = set()
        for l in lines.splitlines():
            t = l.upper().split()
            if t and t[0].startswith(b"AUTH"):
                if b"=" in t[0]:
                    mechs.add(t[0].split(b"=", 1)[1])
                mechs.update(t[1:])
        if code != 250 or b"PLAIN" not in mechs:
            raise RuntimeError("邮件服务器不支持 AUTH PLAIN 登录(它支持的是: %s)" % b" ".join(sorted(mechs)).decode("ascii", "replace"))
        token = base64.b64encode(("\0%s\0%s" % (o["user"], o["password"])).encode()).decode()
        code, resp = s.docmd("AUTH", "PLAIN " + token)
        if code != 235:
            raise RuntimeError("邮件服务器拒绝了登录: %d %s" % (code, resp.decode("utf-8", "replace")[:120]))
        s.send_message(msg)            # 有被拒收的收件人时抛错; 正常发出时什么都不返回
        return len(o["to"])
    except smtplib.SMTPException as e:
        raise RuntimeError("邮件服务器那一步出错: %s: %s" % (type(e).__name__, str(e)[:160]))
    finally:
        try:
            s.quit()
        except Exception:
            pass


def main(argv):
    """命令行入口: notify.py test 发一封测试邮件。返回退出码"""
    if argv != ["test"]:
        print(__doc__)
        return 1
    try:
        n = send("充电桩令牌服务：通知渠道测试",
                 "这是 notify.py 发出的测试邮件（%s UTC）。\n\n收到它说明：服务器能用这个邮箱给自己发信。\n"
                 "以后\"连续 3 次换令牌失败\"\"平台换了地址，已自动跟上\"\"已恢复\"三种通知都发到这里。\n"
                 % time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()))
    except Exception as e:
        print("没有发出去: %s" % e)
        return 1
    print("已发出，收件人 %d 个" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
