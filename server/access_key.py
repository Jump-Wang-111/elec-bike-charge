#!/usr/bin/env python3
"""令牌服务的访问密钥: 从本目录的 secrets.json 读 {"token_key": "..."}(不入库; 模板是同目录的 secrets.example.json)。
用到它的: 令牌服务 token_store.py(拿它核对 App 和推送方发来的 key)、推送令牌的 push_token.py、核对抓取结果的 verify_capture.py。
服务器上这个文件归 root:mitm、权限 0640: 令牌服务以 root 运行, 推送以 mitm 用户运行, 两边都读得到, 别的用户读不到。

文件不在, 或者里面没有 token_key、是空的: 返回空串 —— 令牌服务按"没有设密钥"处理(只允许本机访问, 启动时在日志里写明),
推送时报"读不到密钥"。文件在但不是合法的 JSON、或者 token_key 不是文字: 抛 ValueError, 不猜。"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "secrets.json")


def load():
    if not os.path.exists(FILE):
        return ""
    with open(FILE, encoding="utf-8") as f:
        try:
            d = json.load(f)
        except ValueError as e:
            raise ValueError("%s 不是合法的 JSON: %s" % (FILE, e))
    v = d.get("token_key") if isinstance(d, dict) else None
    if v is None or v == "":
        return ""
    if not isinstance(v, str):
        raise ValueError("%s 里的 token_key 应当是文字" % FILE)
    return v
