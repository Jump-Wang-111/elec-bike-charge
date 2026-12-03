#!/usr/bin/env python3
"""全校充电桩名单(school_piles.json)的规则。三处都用这一份, 对"什么算合格"的理解不会走样:
  - 令牌服务的 GET /piles(token_store.py 里的 _piles_load): 每次读名单文件时核对
  - 发布工具 tools/publish_piles.py: 发布之前在本机核对一遍, 上传之后让服务器再核对一遍
  - 自检 selftest_token_store.py: 用不合格的样例核对上面两处都会拒绝
这个文件和令牌服务在同一个目录里(服务器上是 /opt/evcharge/piles_rules.py), 仓库里的 server/ 目录和服务器的这个目录一一对应。

名单文件: UTF-8 编码的 JSON 数组, 按名称排序, 每项不多不少是五个字段:
  gid      设备编号, 16 位大写的十六进制, 不重复
  name     名称, 非空、没有首尾空格、最多 MAX_NAME 个字
  lat, lng 坐标(GCJ-02), 必须在校园范围 AREA 之内。平台上登记错了的坐标(有的偏出十公里)不能原样放进来;
           平台上没有可用坐标的桩先用默认位置 DEFAULT_POS(学校中心), 等有人在 App 里"记录位置"之后自动换成记录的位置
  address  地址, 可以是空的, 最多 MAX_ADDRESS 个字
"""
import hashlib
import json
import math
import re

AREA = (39.9535, 39.9668, 116.3080, 116.3240)   # 坐标允许的范围: 纬度下限、纬度上限、经度下限、经度上限
MAX_PILES = 300        # 最多多少台(全校页概况接口一次最多带 300 个编号)
MAX_NAME = 60          # 名称最多几个字
MAX_ADDRESS = 200      # 地址最多几个字
DEFAULT_POS = (39.960, 116.316)   # 学校中心(纬度, 经度): 平台上没有可用坐标的桩先放在这里
FIELDS = ("gid", "name", "lat", "lng", "address")


class PilesError(ValueError):
    """名单不合格; 消息就是原因"""


def check(raw):
    """核对名单文件的内容(字节)。合格返回 (版本, 名单): 版本是文件内容的 SHA-256(十六进制), 名单是 [{gid, name, lat, lng, address}];
    不合格抛 PilesError, 消息写明第几项、哪里不对"""
    try:
        a = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise PilesError("不是 UTF-8 编码")
    except ValueError as e:
        raise PilesError("不是合法的 JSON: %s" % e)
    if not isinstance(a, list):
        raise PilesError("内容必须是一个数组")
    if not a:
        raise PilesError("数组是空的: 名单里至少要有一台")
    if len(a) > MAX_PILES:
        raise PilesError("有 %d 台, 超过了 %d 台的上限" % (len(a), MAX_PILES))
    seen, out = set(), []
    for i, o in enumerate(a):
        where = "第 %d 项" % (i + 1)
        if not isinstance(o, dict):
            raise PilesError(where + "不是一个对象")
        if sorted(o) != sorted(FIELDS):
            raise PilesError(where + "的字段应当恰好是 %s, 实际是 %s" % (", ".join(FIELDS), ", ".join(sorted(o))))
        gid, name = o["gid"], o["name"]
        address = o["address"]
        if not isinstance(gid, str) or not re.fullmatch(r"[0-9A-F]{16}", gid):
            raise PilesError(where + "的 gid 不是 16 位大写的十六进制: %r" % (gid,))
        if gid in seen:
            raise PilesError(where + "的 gid 和前面某一项重复: %s" % gid)
        seen.add(gid)
        if not isinstance(name, str) or not name or len(name) > MAX_NAME or name != name.strip():
            raise PilesError(where + "(%s)的名称不合格: 要非空、没有首尾空格、最多 %d 个字" % (gid, MAX_NAME))
        for k in ("lat", "lng"):
            v = o[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise PilesError(where + "(%s)的 %s 不是数字: %r" % (name, k, v))
        lat, lng = o["lat"], o["lng"]
        if not (AREA[0] <= lat <= AREA[1] and AREA[2] <= lng <= AREA[3]):
            raise PilesError(where + "(%s)的坐标不在校园范围内: 纬度 %s, 经度 %s" % (name, lat, lng))
        if not isinstance(address, str) or len(address) > MAX_ADDRESS:
            raise PilesError(where + "(%s)的地址不合格: 最多 %d 个字" % (name, MAX_ADDRESS))
        out.append({"gid": gid, "name": name, "lat": float(lat), "lng": float(lng), "address": address})
    names = [p["name"] for p in out]
    if names != sorted(names):
        i = next(i for i in range(1, len(names)) if names[i] < names[i - 1])
        raise PilesError("没有按名称排序: 第 %d 项 %r 排在 %r 后面" % (i + 1, names[i], names[i - 1]))
    return hashlib.sha256(raw).hexdigest(), out
