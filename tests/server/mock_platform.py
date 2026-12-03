#!/usr/bin/env python3
"""本机的模拟充电桩平台(测试用): 本机测试用的令牌服务(tests/server/test_server.py)的代理接口会来问它。
只实现 App 用到的三个接口, 回答按 App 的学校名单造(每台 10 个插口, 空闲数按编号轮流)。
"附近设备"不返回名单里放在默认位置的桩(同真实的平台), 扫码查设备按类型回答(device 或 channel, 见下面的 QR_C)。
收到的每个请求都记进日志(系统临时目录 evcharge_test_service/mock_platform.log, 一行一个 JSON),
测试脚本用它核对: 令牌服务有没有带上自己的 openId、令牌、timestamp, 有没有带上 App 不该传的字段。

控制文件(系统临时目录 evcharge_test_service/mock_platform.control, JSON; 改了之后下一个请求就生效; 没有这个文件就是一切正常):
  {"code": "02"}          所有接口都回 code 02(令牌校验失败)
  {"close": true}         不回答, 直接断开连接
  {"garbage": true}       回一段不是 JSON 的内容
  {"status": 500}         回这个 HTTP 状态码
  {"delay": 0.5}          每个请求先等这么多秒再回答
  {"token": "a1"}         只认这个令牌(authorization 头), 别的都回 code 02; 不写就什么令牌都认

用法(开一个单独的终端, 在项目根目录): python -I tests/server/mock_platform.py [端口=18736]
"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))     # tests/<子目录> -> 项目根目录
WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service').replace('\\', '/')
CONTROL = WORK + '/mock_platform.control'
LOG = WORK + '/mock_platform.log'
OTHERS = ['AAAA000000000001', 'BBBB000000000002']          # 不在 App 名单里的两台: 服务器应当把它们过滤掉
DEFAULT_POS = (39.96, 116.316)        # 名单里放在学校中心(默认位置)的桩: 真实的平台上它们登记的坐标不在学校里, "附近设备"不返回它们
QR_C = '0000000000054473'             # 真实的插口码(2026-12-02 第二食堂 2 号插口): 真实的平台对它回 FFFF000102048259
QR_C_GID = 'FFFF000102048259'


def not_nearby(p):
    """这台桩在不在"附近设备"的回答里(和真实的平台一样: 放在默认位置的桩不在)"""
    return (p['lat'], p['lng']) == DEFAULT_POS


def piles():
    """全校名单。优先读测试服务运行目录里的那一份(测试换了名单, 这里的回答跟着变); 没有就读仓库里的正本"""
    for path in (WORK + '/server/school_piles.json', os.path.join(ROOT, 'server', 'school_piles.json')):
        if os.path.exists(path):
            return json.load(open(path, encoding='utf-8'))
    return []
log_lock = threading.Lock()


def control():
    """现在的控制设置(没有控制文件就是空的一组)"""
    try:
        return json.load(open(CONTROL, encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def log(line):
    """往日志里追加一行(测试脚本按行数核对请求个数)。几个请求同时来时几条线程一起写: 必须加锁,
    不加锁在 Windows 上两行会互相覆盖丢掉一行(fault_proxy.py 犯过同样的错)。写完就关掉文件, 不占着它"""
    with log_lock:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(line + '\n')


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def reply(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json;charset=UTF-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        form = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode('utf-8', 'replace')).items()}
        auth = self.headers.get('authorization', '')
        api = self.path.rsplit('/', 1)[-1]
        log(json.dumps({'t': round(time.time(), 3), 'api': api, 'form': form, 'authorization': auth}, ensure_ascii=False))
        c = control()
        if c.get('delay'):
            time.sleep(float(c['delay']))
        if c.get('close'):
            self.close_connection = True
            return
        if c.get('status'):
            body = b'{"code":"500","msg":"mock platform: status %s"}' % str(c['status']).encode()
            self.send_response(int(c['status']))
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if c.get('garbage'):
            body = b'<html>not json</html>'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if c.get('code') == '02' or (c.get('token') and auth != c['token']) or not auth:
            self.reply({'code': '02', 'msg': '用户令牌校验失败', 'data': None})
            return
        if api == 'getNearDevice.do':
            # 放在默认位置的桩不在回答里(同真实的平台): 令牌服务的"补查"会按编号来问它们, 这里 chargingBike.do 照常回答
            devices = [{'GID': p['gid'], 'freeChannel': i % 5, 'allChannel': 10, 'deviceStatus': '离线' if i % 7 == 3 else '在线'}
                       for i, p in enumerate(piles()) if not not_nearby(p)]
            devices += [{'GID': g, 'freeChannel': 9, 'allChannel': 10, 'deviceStatus': '在线'} for g in OTHERS]
            self.reply({'code': '00', 'msg': '查询成功', 'data': {'deviceList': devices, 'total': len(devices)}})
        elif api == 'getChargingBikeByQrCode.do':
            # 和真实的平台一样按类型回答: 设备码(q=, 类型 device)和插口码(c=, 类型 channel)是两套号, 类型不对回"设备未注册"
            if form.get('qrCodeType') == 'channel' and form.get('qrCode') == QR_C:
                self.reply({'code': '00', 'msg': '查询成功', 'data': {'GID': QR_C_GID, 'channelNo': '2', 'deviceModel': 'dpc', 'operatorId': '100664'}})
            elif form.get('qrCodeType') == 'device':
                gid = 'FFFF' + format(int(form.get('qrCode', '0')) & 0xFFFFFFFFFFFF, '012X')     # 真实的编号是 FFFF 加 12 位
                self.reply({'code': '00', 'msg': '查询成功', 'data': {'GID': gid, 'deviceModel': 'dpc', 'operatorId': '100664'}})
            else:
                self.reply({'code': '400', 'msg': '设备未注册', 'data': None})
        elif api == 'chargingBike.do':
            gid = form.get('GID', '')
            names = {p['gid']: p['name'] for p in piles()}
            # 学校名单里的桩回名单里的名字; 别的编号是测试造出来的, 回"模拟的桩 加编号末 6 位"
            self.reply({'code': '00', 'msg': '查询成功', 'data': {
                'siteName': names.get(gid, '模拟场地'), 'deviceName': names.get(gid, '模拟的桩 ' + gid[-6:]),
                'channelMap': {str(i + 1): {'channelStatus': ['I', 'C', 'I', 'I', 'O'][i % 5], 'chargedQuantity': 0.0}
                               for i in range(10)}}})
        else:
            self.reply({'code': '400', 'msg': '模拟平台没有这个接口: ' + api, 'data': None})


def main(port=18736):
    """在本机的回环地址上一直运行。test_server.py 在同一个进程里调用它; 单独运行时端口可以由参数给出"""
    os.makedirs(WORK, exist_ok=True)
    srv = ThreadingHTTPServer(('127.0.0.1', port), H)
    print('模拟的平台: http://127.0.0.1:%d/   控制文件 %s   日志 %s   Ctrl+C 停止' % (port, CONTROL, LOG), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 18736)
