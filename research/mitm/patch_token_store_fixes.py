#!/usr/bin/env python3
"""给服务器上的 /opt/evcharge/token_store.py 增加"现场记录的桩位置"的两个接口。
需要先打过 patch_token_store.py(/devices 接口)和 patch_token_store_gids.py(按编号过滤)。

  POST /fix?key=...     手机App上传一条记录 {gid, lat, lng, acc, name}(桩编号、纬度、经度、精度米、名字可以不填)
  GET  /fixes?key=...   手机App取每台桩的位置: 记录最多的一组的平均位置、这一组的条数和名字、其余几条

分组规则(只和记录本身有关, 与上传先后无关): 对每条记录数一数与它相距不超过 30 米的记录有几条(含自己);
数得最多的那条是核心, 它和 30 米内的记录组成一组; 两组一样多时取先记录的那一组(时间也相同才比谁更紧凑);
剩下的照此再分组。位置 = 第一组的平均位置。
存储 /opt/evcharge/fixes.json。上传时加锁、读文件、追加、写临时文件并落盘后替换, 成功才应答; 写盘失败应答 500。

就地打补丁而不是整文件覆盖: 服务器上的版本含访问密钥。
五个锚点必须各自恰好出现一次, 否则不做任何修改。新内容通过语法检查后才替换原文件, 原文件留备份。幂等。
只新增行, 不改动也不删除任何原有行。

用法: patch_token_store_fixes.py [目标文件]     目标文件参数仅供本地演练, 默认是服务器上的路径
"""
import os
import py_compile
import shutil
import sys
import time

P = sys.argv[1] if len(sys.argv) > 1 else "/opt/evcharge/token_store.py"

# 1. 引入要用到的模块。fcntl 在 Windows 上没有, 所以放在后面的 try 里
A1 = 'import hmac\nimport json\nimport os\nimport time\n'
N1 = 'import hmac\nimport json\nimport math\nimport os\nimport threading\nimport time\n'

# 2. 存储与分组: 加在 class H 之前
A2 = '\n\nclass H(BaseHTTPRequestHandler):\n'
N2 = '''

# ---------- 现场记录的桩位置(2026-11-25, patch_token_store_fixes.py) ----------
# 文件: {"version": 1, "records": {桩编号: [[收到的时间ms, 纬度, 经度, 精度米, 名字], ...]}}
# 每次上传: 加锁 -> 读文件 -> 追加 -> 写临时文件、落盘、替换 -> 成功后才应答。写盘失败应答 500, 这条记录不保留
try:
    import fcntl
except ImportError:      # Windows 上没有 fcntl: 只影响本地演练(这时只在进程内加锁), 服务器是 Linux
    fcntl = None

FIXES_FILE = "/opt/evcharge/fixes.json"
FIXES_LOCK = "/opt/evcharge/fixes.lock"
FIX_AREA = (39.950, 39.970, 116.300, 116.332)   # 允许的范围: 纬度下限、纬度上限、经度下限、经度上限(GCJ-02)
FIX_MAX_ACC = 50.0        # 精度(米)超过它的记录不收
FIX_NEAR_M = 30.0         # 相距不超过这么多米的记录算一组
FIX_MAX_NAME = 12         # 名字最多几个字
FIX_MAX_BODY = 4096       # 请求体最多多少字节
FIX_MAX_RECORDS = 100     # 每台桩最多留几条, 超出丢掉最旧的
_fix_mutex = threading.Lock()


class _FixLock:
    """改位置记录文件时的互斥: 进程内一把锁, 再加上文件锁(维护工具 fixes_tool.py 是另一个进程)"""
    def __enter__(self):
        _fix_mutex.acquire()
        try:
            self.f = open(FIXES_LOCK, "a")
            if fcntl is not None:
                fcntl.flock(self.f, fcntl.LOCK_EX)
        except Exception:
            if getattr(self, "f", None) is not None:
                self.f.close()
            _fix_mutex.release()
            raise
        return self

    def __exit__(self, *exc):
        if fcntl is not None:
            fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()
        _fix_mutex.release()


def _fix_dist(lat1, lng1, lat2, lng2):
    """两点间的米数(与 App 里 Geo.distanceMeters 是同一个公式)"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def _fix_name(v):
    """整理名字: 去掉不可打印的字符(含换行)和首尾空格。没填返回 ""; 太长或不是文字返回 None"""
    if v is None:
        return ""
    if not isinstance(v, str):
        return None
    v = "".join(c for c in v if c.isprintable()).strip()
    return v if len(v) <= FIX_MAX_NAME else None


def _fix_check(gid, lat, lng, acc):
    """检查一条记录的编号、位置、精度。合格返回 "", 否则返回原因"""
    if not (isinstance(gid, str) and len(gid) == 16 and all(c in "0123456789ABCDEF" for c in gid)):
        return "桩的编号格式不对"
    for k, v in (("lat", lat), ("lng", lng), ("acc", acc)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            return k + " 不是数字"
    if not (FIX_AREA[0] <= lat <= FIX_AREA[1] and FIX_AREA[2] <= lng <= FIX_AREA[3]):
        return "位置不在学校范围内"
    if not (0 < acc <= FIX_MAX_ACC):
        return "定位精度不够（%.0f 米，需要不超过 %.0f 米）" % (acc, FIX_MAX_ACC)
    return ""


def _fix_groups(recs):
    """分组: 返回 [[记录在 recs 里的下标, ...], ...], 记录最多的一组在最前, 组内按时间先后。
    两组一样多时取先记录的那一组(以组内最早一条的时间为准); 时间也相同时取更紧凑的, 再相同取下标小的"""
    left = list(range(len(recs)))
    groups = []
    while left:
        best = None       # (排序用的比较键, 这一组的下标)
        for i in left:
            members = [j for j in left if _fix_dist(recs[i][1], recs[i][2], recs[j][1], recs[j][2]) <= FIX_NEAR_M]
            tight = sum(_fix_dist(recs[i][1], recs[i][2], recs[j][1], recs[j][2]) for j in members)
            key = (-len(members), min(recs[j][0] for j in members), tight, i)
            if best is None or key < best[0]:
                best = (key, members)
        groups.append(sorted(best[1], key=lambda j: recs[j][0]))
        left = [j for j in left if j not in best[1]]
    return groups


def _fix_summary(recs):
    """一台桩的记录 -> 给 App 的结果(不含桩编号)"""
    groups = _fix_groups(recs)
    top = groups[0]
    lat = sum(recs[j][1] for j in top) / len(top)
    lng = sum(recs[j][2] for j in top) / len(top)
    names = []
    for j in top:
        if recs[j][4] and recs[j][4] not in names:
            names.append(recs[j][4])
    rest = [j for g in groups[1:] for j in g]
    return {"n": len(top), "lat": round(lat, 6), "lng": round(lng, 6), "names": names,
            "second": len(groups[1]) if len(groups) > 1 else 0,
            "others": len(rest),
            "farM": round(max([_fix_dist(lat, lng, recs[j][1], recs[j][2]) for j in rest] or [0.0]), 1),
            "updated": max(recs[j][0] for j in range(len(recs)))}


def _fix_load():
    """读记录文件。文件不存在算作还没有记录; 读不出来或格式不对抛异常(调用方应答 503)"""
    if not os.path.exists(FIXES_FILE):
        return {"version": 1, "records": {}}
    with open(FIXES_FILE, encoding="utf-8") as f:
        d = json.load(f)
    ok = isinstance(d, dict) and d.get("version") == 1 and isinstance(d.get("records"), dict)
    if ok:
        for recs in d["records"].values():
            ok = ok and isinstance(recs, list)
            if ok:
                for r in recs:
                    ok = ok and (isinstance(r, list) and len(r) == 5 and isinstance(r[0], int)
                                 and isinstance(r[1], (int, float)) and isinstance(r[2], (int, float))
                                 and isinstance(r[3], (int, float)) and isinstance(r[4], str))
    if not ok:
        raise ValueError("格式不对")
    return d


def _fix_save(d):
    """先写临时文件并落盘, 再替换原文件。任何一步失败都抛异常"""
    os.makedirs(os.path.dirname(FIXES_FILE), exist_ok=True)
    tmp = FIXES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, FIXES_FILE)


class H(BaseHTTPRequestHandler):
'''

# 3. GET /fixes: 加在 do_GET 最后的 404 之前
A3 = '''            self.wfile.write(data)
        else:
            self._json(404, {"ok": False})

    def do_POST(self):
'''
N3 = '''            self.wfile.write(data)
        elif self.path.startswith("/fixes"):
            # 现场记录的桩位置: {"ok": true, "fixes": {桩编号: {n, lat, lng, names, second, others, farM, updated}}}
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                d = _fix_load()
                fixes = {g: _fix_summary(v) for g, v in d["records"].items() if v}
            except Exception as e:
                self._json(503, {"ok": False, "msg": "位置记录文件读不出来：" + str(e)})
                return
            self._json(200, {"ok": True, "fixes": fixes})
        else:
            self._json(404, {"ok": False})

    def do_POST(self):
'''

# 4. POST /fix: 加在 do_POST 最后的 404 之前
A4 = '''                self._json(400, {"ok": False, "msg": str(e)})
        else:
            self._json(404, {"ok": False})
'''
N4 = '''                self._json(400, {"ok": False, "msg": str(e)})
        elif self.path.startswith("/fix"):
            # 收一条现场记录 {gid, lat, lng, acc, name}。检查合格、并且写盘成功之后才应答
            if not self._key_ok():
                self._json(403, {"ok": False, "msg": "密钥错误或未配置"})
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
            except ValueError:
                n = FIX_MAX_BODY + 1
            if n > FIX_MAX_BODY:
                self._json(413, {"ok": False, "msg": "请求内容过大"})
                return
            try:
                o = json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception as e:
                self._json(400, {"ok": False, "msg": "请求内容不是正确的 JSON：" + str(e)})
                return
            if not isinstance(o, dict):
                self._json(400, {"ok": False, "msg": "请求内容不是 JSON 对象"})
                return
            gid, lat, lng, acc = o.get("gid"), o.get("lat"), o.get("lng"), o.get("acc")
            name = _fix_name(o.get("name"))
            if name is None:
                self._json(400, {"ok": False, "msg": "名字太长或不是文字（最多 %d 个字）" % FIX_MAX_NAME})
                return
            msg = _fix_check(gid, lat, lng, acc)
            if msg:
                self._json(400, {"ok": False, "msg": msg})
                return
            lock = _FixLock()
            try:
                lock.__enter__()
            except Exception as e:
                self._json(500, {"ok": False, "msg": "位置记录文件加不上锁：" + str(e)})
                return
            try:
                try:
                    d = _fix_load()
                except Exception as e:
                    self._json(503, {"ok": False, "msg": "位置记录文件读不出来：" + str(e)})
                    return
                recs = d["records"].setdefault(gid, [])
                recs.append([int(time.time() * 1000), lat, lng, acc, name])
                del recs[:-FIX_MAX_RECORDS]
                # 先算好要应答的结果, 再写盘: 这一步出错时还没有写盘, 不会出现"存进去了却回答失败"
                summary = _fix_summary(recs)
                try:
                    _fix_save(d)
                except Exception as e:
                    self._json(500, {"ok": False, "msg": "位置记录没有写进磁盘：" + str(e)})
                    return
            except Exception as e:
                self._json(500, {"ok": False, "msg": "保存位置记录时出错：" + str(e)})
                return
            finally:
                lock.__exit__(None, None, None)
            self._json(200, dict(ok=True, gid=gid, **summary))
        else:
            self._json(404, {"ok": False})
'''

# 5. 文件头的接口说明
A5 = '  GET  /devices?key=...&gids=G1,G2  同上，但只返回这些设备（响应约1KB）；不带gids返回整张表（388KB）\n'
N5 = A5 + '  POST /fix?key=...     手机App上传一条现场记录的桩位置 {gid, lat, lng, acc, name}（必须带正确密钥）\n' \
          '  GET  /fixes?key=...   手机App取每台桩的位置(记录最多的一组)、条数和名字（必须带正确密钥）\n'


def main():
    s = open(P, encoding="utf-8").read()
    if "FIXES_FILE" in s:
        print("already patched")
        return 0
    if "def _query" not in s:
        print("需要先运行 patch_token_store.py 和 patch_token_store_gids.py: 不修改")
        return 1
    for a in (A1, A2, A3, A4, A5):
        if s.count(a) != 1:
            print(f"anchor count={s.count(a)} for {a[:50]!r}: 不修改")
            return 1
    new = s.replace(A1, N1).replace(A2, N2).replace(A3, N3).replace(A4, N4).replace(A5, N5)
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
