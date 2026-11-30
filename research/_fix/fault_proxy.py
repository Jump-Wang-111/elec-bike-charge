#!/usr/bin/env python3
"""测试用: 夹在模拟器和本机测试用令牌服务之间的一个转发器, 按控制文件故意让请求失败, 用来验证 App 的重试规则。
用法(在项目根目录, 开一个单独的终端): python -I research/_fix/fault_proxy.py [--listen 18735] [--target 18734]
模拟器里的 App 把服务器地址设成 http://10.0.2.2:18735/?key=selftest-key-0123456789, 请求就经过这里再到 18734。
控制文件(系统临时目录 evcharge_test_service/, 改了之后下一个请求就生效):
  fault_queue.txt     一行一个动作。每来一个请求用掉最上面的一行对它有效的; 文件没有了或空了就正常转发。
                      一行写成"接口名:动作"(例如 getNearDevice.do:503)时, 只对路径里带这个接口名的请求生效
  fault_mode.txt      这个文件存在期间, 每个请求(或每条新连接)都按文件里写的动作处理, 不会用掉
动作:
  ok          原样转发(默认)
  close       读完请求就把连接断掉, 不回任何东西(App 那边是"应答没传完"或"连接中途出了问题")
  hang        读完请求后不回也不断, 一直挂着(App 那边等到 15 秒的读超时)
  truncate    转发, 但只把应答的前一半发给 App, 然后断开(应答没传完)
  502/503/504/429/500/403   不转发, 直接回这个状态码, 正文是 {"ok": false, "msg": "测试: 故意回 <码>"}
  refuse      只能写在 fault_mode.txt 里: 新连接一建立就断掉; 已有的连接上来请求时也直接断掉(相当于连不上)
每来一个请求打印一行: 第几条连接、第几个请求、方法、路径(不含密钥)、动作、结果、用时。Ctrl+C 停止。
"""
import json
import os
import re
import socket
import socketserver
import sys
import tempfile
import threading
import time

args = sys.argv[1:]


def opt(name, default):
    return args[args.index(name) + 1] if name in args else default


LISTEN = int(opt('--listen', '18735'))
TARGET = int(opt('--target', '18734'))
WORK = os.path.join(tempfile.gettempdir(), 'evcharge_test_service').replace('\\', '/')
QUEUE = WORK + '/fault_queue.txt'
MODE = WORK + '/fault_mode.txt'
CODES = (502, 503, 504, 429, 500, 403)
lock = threading.Lock()
seq = [0]


def pop_action(path):
    """队列里下一个对这个请求有效的动作。一行可以写成"接口名:动作"(只对路径里带这个接口名的请求生效, 别的请求不动它),
    也可以只写动作(对任何请求生效)。没有队列文件、或者没有对它有效的动作, 返回 None"""
    with lock:
        try:
            lines = [l.strip() for l in open(QUEUE, encoding='utf-8').read().splitlines() if l.strip()]
        except OSError:
            return None
        for i, l in enumerate(lines):
            api, sep, action = l.rpartition(':')
            if not sep or api in path:
                rest = lines[:i] + lines[i + 1:]
                open(QUEUE, 'w', encoding='utf-8', newline='\n').write(''.join(x + '\n' for x in rest))
                return action
        return None


def mode():
    try:
        return open(MODE, encoding='utf-8').read().strip() or None
    except OSError:
        return None


def read_head(sock, buf):
    """读到头的末尾。返回 (头的字节, 头之后已经读到的字节); 对方关了连接返回 None"""
    while b'\r\n\r\n' not in buf:
        chunk = sock.recv(65536)
        if not chunk:
            return None
        buf += chunk
    head, rest = buf.split(b'\r\n\r\n', 1)
    return head, rest


def read_message(sock, buf):
    """读一个完整的请求或应答: (头, 正文, 正文之后已经读到的字节)。对方关了连接返回 None"""
    r = read_head(sock, buf)
    if r is None:
        return None
    head, rest = r
    m = re.search(rb'(?im)^content-length:\s*(\d+)', head)
    n = int(m.group(1)) if m else 0
    if n == 0 and re.search(rb'(?im)^transfer-encoding:', head):
        return head, b'', b''            # 分块传输的请求: 测试里用不到, 当作没有正文
    while len(rest) < n:
        chunk = sock.recv(65536)
        if not chunk:
            return None
        rest += chunk
    return head, rest[:n], rest[n:]


def fault_response(code, msg=None):
    body = json.dumps({'ok': False, 'msg': msg or '测试: 故意回 %d' % code}, ensure_ascii=False).encode('utf-8')
    return b'HTTP/1.1 %d Fault\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % (code, len(body)) + body


class Upstream:
    """到测试服务的一条连接, 这条客户端连接上的请求都从它走"""

    def __init__(self):
        self.sock = socket.create_connection(('127.0.0.1', TARGET), timeout=60)

    def exchange(self, head, body):
        self.sock.sendall(head + b'\r\n\r\n' + body)
        r = read_message(self.sock, b'')
        if r is None:
            raise OSError('测试服务没有回应答就断开了')
        return r[0], r[1]


log_lock = threading.Lock()


def log(msg):
    """打印一行, 同时追加到日志文件(测试脚本核对每个请求用的是它)。
    多条连接会同时写: 必须加锁。2026-11-30 实测不加锁时在 Windows 上两行同时写会互相覆盖, 丢过一行, 害得测试误判。
    每次写完就关掉文件(不一直占着它): 测试服务 --fresh 启动时要删掉这个日志, 文件被占着删不了"""
    print(msg, flush=True)
    with log_lock:
        with open(WORK + '/fault_proxy.log', 'a', encoding='utf-8') as f:
            f.write(time.strftime('%H:%M:%S ') + msg + '\n')


def handle(client, n):
    k = 0
    up = None
    leftover = b''
    client.settimeout(120)
    try:
        while True:
            r = read_message(client, leftover)
            if r is None:
                return
            head, body, leftover = r
            k += 1
            line = head.split(b'\r\n', 1)[0].decode('utf-8', 'replace').split()
            method, path = (line + ['?', '?'])[:2]
            shown = '%s %s' % (method, path.split('?')[0])          # 路径不带查询串(查询串里有密钥)
            action = pop_action(path) or mode() or 'ok'
            t0 = time.time()
            if action == 'refuse':
                # "拒绝连接"对已有的连接也要成立: App 手里可能还有别的保持着的连接, 不断掉它们, 重试就会从那些连接上正常走掉
                log('[连接 %d] 请求 %d: %s -> refuse: 断开连接(之后的重试要新建连接, 新连接一建立就会被断开)' % (n, k, shown))
                return
            if action == 'close':
                log('[连接 %d] 请求 %d: %s -> close: 断开连接' % (n, k, shown))
                return
            if action == 'hang':
                log('[连接 %d] 请求 %d: %s -> hang: 挂着不回' % (n, k, shown))
                while client.recv(4096):
                    pass                                      # 等 App 自己断开(取消或超时)
                log('[连接 %d] 请求 %d: App 在 %.1f 秒后断开' % (n, k, time.time() - t0))
                return
            if action in [str(c) for c in CODES]:
                client.sendall(fault_response(int(action)))
                log('[连接 %d] 请求 %d: %s -> %s: 已回  %d 毫秒' % (n, k, shown, action, (time.time() - t0) * 1000))
                continue
            if action not in ('ok', 'truncate'):
                log('[连接 %d] 请求 %d: %s -> 不认识的动作 %r, 当作 ok' % (n, k, shown, action))
                action = 'ok'
            # 到测试服务的连接是按客户端连接复用的。它可能已经被测试服务关掉了(空闲超过 65 秒): 转发不成时就换一条新连接再转发一次,
            # 不然故障代理自己也会制造"失败", 和它要制造的故障混在一起
            err = None
            for _ in range(2):
                try:
                    if up is None:
                        up = Upstream()
                    resp_head, resp_body = up.exchange(head, body)
                    err = None
                    break
                except OSError as e:
                    err = e
                    up = None
            if err is not None:
                client.sendall(fault_response(502, '测试: 转发到测试服务没有成功: %r' % err))
                log('[连接 %d] 请求 %d: %s -> ok: 转发失败(%r), 回了 502  %d 毫秒' % (n, k, shown, err, (time.time() - t0) * 1000))
                continue
            data = resp_head + b'\r\n\r\n' + resp_body
            status = resp_head.split(b' ', 2)[1].decode()
            if action == 'truncate':
                client.sendall(data[:len(data) // 2])
                log('[连接 %d] 请求 %d: %s -> truncate: 应答 %d 字节只发了 %d 个就断开' % (
                    n, k, shown, len(data), len(data) // 2))
                return
            client.sendall(data)
            log('[连接 %d] 请求 %d: %s -> ok: %s, 应答 %d 字节, %d 毫秒' % (
                n, k, shown, status, len(resp_body), (time.time() - t0) * 1000))
    except (OSError, ValueError) as e:
        log('[连接 %d] 结束(%d 个请求): %r' % (n, k, e))
    finally:
        if up is not None:
            try:
                up.sock.close()
            except OSError:
                pass
        client.close()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    os.makedirs(WORK, exist_ok=True)
    srv = Server(('127.0.0.1', LISTEN), None)
    print('故障代理: 127.0.0.1:%d -> 127.0.0.1:%d   队列 %s   模式 %s   日志 %s   Ctrl+C 停止' % (LISTEN, TARGET, QUEUE, MODE, WORK + '/fault_proxy.log'), flush=True)
    while True:
        client, addr = srv.get_request()
        with lock:
            seq[0] += 1
            n = seq[0]
        if mode() == 'refuse':
            client.close()
            log('[连接 %d] refuse: 新连接一建立就断开' % n)
            continue
        threading.Thread(target=handle, args=(client, n), daemon=True).start()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
