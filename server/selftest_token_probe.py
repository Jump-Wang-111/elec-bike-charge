#!/usr/bin/env python3
"""本地回归(不连服务器、不连平台): token_probe.py 验证令牌的规则, 用一个模拟的平台接口把每一种回答走一遍。

模拟接口按桩的编号给出事先写好的回答, 并记下每个请求(路径、帐号、运营商、时间戳、桩的编号、令牌)。
回答抄真实平台的(2026-11-23、2026-12-22 实测): 00 查询成功 / 02 用户令牌校验失败 / 400 设备处于离线状态! /
400 用户不存在或已注销 / 400 该设备不支持计量模式。平台先查令牌再查设备这一条, 模拟接口是照着写的: 令牌不对时哪一台桩都回 02。
覆盖的情形(名字见下面各组): 第一台回 00; 第一台离线、第二台回 00; 两台都离线; 第一台回 02、回"用户不存在或已注销"、回别的 400;
第一台离线而第二台回"用户不存在或已注销"、回 02、回别的 400; 网络错误(第一台、第二台); 读不到平台的接口地址;
平台改了"设备处于离线状态!"这句话; HTTP 出错、回答不是 JSON; 离线那句带首尾空白; 常量和学校名单对得上; 临时目录删干净。
用法: python -I server/selftest_token_probe.py      退出码: 0 全部通过; 1 有没通过的
"""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import token_probe   # noqa: E402

TMP = tempfile.mkdtemp(prefix='evcharge_selftest_probe_')
CONF = os.path.join(TMP, 'platform.json')
os.environ['EV_PLATFORM_CONF'] = CONF
P1, P2 = token_probe.GIDS
OID, TOK = 'o' + 'x' * 27, 'T' * 22 + '=='
OFF, OK = '设备处于离线状态!', '查询成功'
NOUSER, NOMODE = '400 用户不存在或已注销'.split(' ', 1)[1], '该设备不支持计量模式'
bad, total = 0, 0


def check(cond, name, detail=''):
    global bad, total
    total += 1
    bad += not cond
    print('%s %s%s' % ('ok  ' if cond else 'FAIL', name, ('  -> ' + str(detail)[:220]) if not cond else ''))


class Platform:
    """模拟的 chargingBike.do。answers: {桩的编号 或 '*': (code, msg)}, 或者 ('CLOSE',) 不回答直接断开、('GARBAGE',) 不是 JSON、('HTTP', 状态码)"""

    def __init__(self):
        self.answers, self.requests = {}, []
        self.lock = threading.Lock()

    def handler(self):
        st = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get('Content-Length', 0))
                form = urllib.parse.parse_qs(self.rfile.read(n).decode())
                gid = form.get('GID', [None])[0]
                with st.lock:
                    st.requests.append({'path': self.path, 'openId': form.get('openId', [None])[0], 'operatorId': form.get('operatorId', [None])[0],
                                        'timestamp': form.get('timestamp', [None])[0], 'GID': gid, 'authorization': self.headers.get('authorization'),
                                        'type': self.headers.get('Content-Type')})
                    a = st.answers.get(gid) or st.answers.get('*') or ('02', '用户令牌校验失败')
                if a[0] == 'CLOSE':
                    self.close_connection = True
                    return
                if a[0] == 'HTTP':
                    self.send_response(a[1])
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                body = b'<html>not json</html>' if a[0] == 'GARBAGE' else json.dumps({'code': a[0], 'msg': a[1], 'data': None}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        return H


plat = Platform()
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), plat.handler())
threading.Thread(target=srv.serve_forever, daemon=True).start()


def run(answers, conf=True):
    """给定每一台桩的回答, 调一次 probe。返回 (结果, 这一次的请求)"""
    plat.answers = dict(answers)
    plat.requests = []
    if conf:
        with open(CONF, 'w', encoding='utf-8') as f:
            json.dump({'api_base': 'http://127.0.0.1:%d/' % srv.server_address[1]}, f)
    else:
        if os.path.exists(CONF):
            os.remove(CONF)
    r = token_probe.probe(OID, TOK)
    reqs = list(plat.requests)
    if not conf:
        with open(CONF, 'w', encoding='utf-8') as f:
            json.dump({'api_base': 'http://127.0.0.1:%d/' % srv.server_address[1]}, f)
    return r, reqs


def gids(reqs):
    return [q['GID'] for q in reqs]


try:
    r, q = run({P1: ('00', OK), P2: ('00', OK)}, conf=False)
    check(r[0] == 'ERR' and '没有配置文件' in r[1] and q == [], '读不到平台的接口地址: ERR, 一个请求都不发', (r, len(q)))

    r, q = run({P1: ('00', OK)})
    check(r == ('00', OK), '1 第一台回 00: 可用, msg 是平台的原文', r)
    check(gids(q) == [P1], '1 只问了第一台(第二台没有回答可给, 也没有问)', gids(q))
    x = q[0]
    check(x['path'] == '/chargingBike.do' and x['type'] == 'application/x-www-form-urlencoded', '1 请求的路径和类型', (x['path'], x['type']))
    check(x['openId'] == OID and x['operatorId'] == '100664' and x['authorization'] == TOK, '1 带上了帐号、运营商和令牌',
          (x['openId'] == OID, x['operatorId'], x['authorization'] == TOK))
    check(x['timestamp'].isdigit() and len(x['timestamp']) == 13 and abs(int(x['timestamp']) - time.time() * 1000) < 60000, '1 时间戳是毫秒', x['timestamp'])

    r, q = run({P1: ('400', OFF), P2: ('00', OK)})
    check(r == ('00', OK), '2 第一台离线、第二台回 00: 可用', r)
    check(gids(q) == [P1, P2], '2 先问第一台, 再问第二台', gids(q))

    r, q = run({P1: ('400', OFF), P2: ('400', OFF)})
    check(r[0] == '00', '3 两台都离线: 算可用(平台先查令牌, 令牌不对一律回 02)', r)
    check(P1 in r[1] and P2 in r[1] and '没有验证到' in r[1] and r[1] != OFF, "3 msg 写明两台桩的编号和'账号有没有注册没有验证到', 不是平台的原话", r[1])
    check(gids(q) == [P1, P2], '3 问了两台', gids(q))

    for name, code, msg in (('02', '02', '用户令牌校验失败'), ('用户不存在或已注销', '400', NOUSER), ('该设备不支持计量模式', '400', NOMODE)):
        r, q = run({P1: (code, msg), P2: ('00', OK)})
        check(r == (code, msg), '4 第一台回%s: 不能用, 原样返回' % name, r)
        check(gids(q) == [P1], '4 第一台回%s: 不再问第二台(第二台本来会回 00)' % name, gids(q))

    for name, code, msg in (('用户不存在或已注销', '400', NOUSER), ('02', '02', '用户令牌校验失败'), ('该设备不支持计量模式', '400', NOMODE)):
        r, q = run({P1: ('400', OFF), P2: (code, msg)})
        check(r == (code, msg), '5 第一台离线、第二台回%s: 不能用' % name, r)
        check(gids(q) == [P1, P2], '5 第一台离线、第二台回%s: 问了两台' % name, gids(q))

    r, q = run({P1: ('CLOSE',), P2: ('00', OK)})
    check(r[0] == 'ERR' and len(r[1]) > 10, '6 第一台没有回答(连接被断开): ERR', r)
    check(gids(q) == [P1], '6 没有再问第二台', gids(q))

    r, q = run({P1: ('400', OFF), P2: ('CLOSE',)})
    check(r[0] == 'ERR' and '第一台' in r[1] and P1 in r[1] and 'code=400' in r[1] and P2 in r[1], '7 第一台离线、第二台没有回答: ERR, 原因里带着两台的情况', r)

    r, q = run({P1: ('HTTP', 500)})
    check(r[0] == 'ERR', '8 HTTP 500: ERR', r)
    r, q = run({P1: ('GARBAGE',)})
    check(r[0] == 'ERR', '9 回答不是 JSON: ERR', r)

    r, q = run({'*': ('400', '设备离线')})
    check(r == ('400', '设备离线') and gids(q) == [P1], '10 平台把离线那句话改了: 不当成离线, 不能用, 只问一台(不会把不能用的令牌当成可用)', (r, gids(q)))

    r, q = run({P1: ('400', ' ' + OFF + ' '), P2: ('00', OK)})
    check(r == ('00', OK) and gids(q) == [P1, P2], '11 离线那句带首尾空白: 照样认出来', (r, gids(q)))

    r, q = run({P1: ('00', ' 查询成功 ')})
    check(r == ('00', ' 查询成功 '), '12 回 00 时 msg 原样返回(不去空白)', r)

    check(token_probe.OFFLINE == '设备处于离线状态!', "13 离线那句话和平台上的一字不差(2026-11-24、12-20、12-22 都是这个写法)", token_probe.OFFLINE)
    with open(os.path.join(HERE, 'school_piles.json'), encoding='utf-8') as f:
        listed = {p['gid'] for p in json.load(f)}
    check(len(token_probe.GIDS) == 2 and len(set(token_probe.GIDS)) == 2 and all(g in listed for g in token_probe.GIDS),
          '14 验证用的是学校名单上的两台不同的桩', token_probe.GIDS)
    check(token_probe.GIDS[0] == 'FFFF000102078890', '15 第一台还是原来那一台(平常的情形只问它, 行为和 2026-12-22 之前一样)', token_probe.GIDS[0])
finally:
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(TMP, ignore_errors=True)
check(not os.path.exists(TMP), '16 临时目录删掉了', TMP)
print('自检 %d 项, 没通过 %d 项' % (total, bad))
sys.exit(1 if bad else 0)
