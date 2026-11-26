#!/usr/bin/env python3
"""测试用: 夹在模拟器和本机测试用令牌服务之间的一个转发器, 用来故意制造断线。
用法(在项目根目录):
  python -I research/_upd/cut_proxy.py [--listen 18735] [--target 18734] [--cut 字节数 ...] [--fail-first 次数] [--fail-file 文件]
模拟器里的 App 把服务器地址设成 http://10.0.2.2:18735/?key=selftest-key-0123456789, 它的请求就经过这里再到 18734。
  --cut 字节数       对下载安装包的请求(/app/apk): 往 App 发完这么多个字节的正文后, 把两边的连接都断掉。
                     可以写几个, 依次对第 1、2、…次下载请求生效
  --fail-first 次数  最开始的这么多个连接一建立就断开(不转发)
  --fail-file 文件   这个文件存在期间, 所有连接一建立就断开(模拟机房网关整体不通); 把文件删掉就恢复
  --rate 字节/秒     下载安装包的请求按这个速度往 App 发(默认不限速)。用来让下载慢到能在中途做别的事
别的请求原样转发。每断开一次、每个下载请求的状态行各打印一行。Ctrl+C 停止。
"""
import os
import socket
import sys
import threading
import time

args = sys.argv[1:]


def opt(name, default=None, n=1):
    if name in args:
        i = args.index(name)
        return args[i + 1] if n == 1 else args[i + 1:i + 1 + n]
    return default


LISTEN = int(opt('--listen', '18735'))
TARGET_PORT = int(opt('--target', '18734'))
FAIL_FILE = opt('--fail-file')
RATE = int(opt('--rate', '0'))          # 下载安装包时的速度(字节/秒), 0 = 不限速
lock = threading.Lock()
state = {'cuts': [], 'fail_left': 0}
if '--cut' in args:
    i = args.index('--cut') + 1
    while i < len(args) and not args[i].startswith('--'):
        state['cuts'].append(int(args[i]))
        i += 1
state['fail_left'] = int(opt('--fail-first', '0'))
seq = [0]


def log(n, msg):
    print('[连接 %d] %s' % (n, msg), flush=True)


def handle(client, n):
    try:
        with lock:
            fail = bool(FAIL_FILE and os.path.exists(FAIL_FILE)) or state['fail_left'] > 0
            if fail and state['fail_left'] > 0:
                state['fail_left'] -= 1
        if fail:
            log(n, '按设置直接断开')
            return
        client.settimeout(120)
        head = b''
        while b'\r\n\r\n' not in head:
            chunk = client.recv(65536)
            if not chunk:
                return
            head += chunk
        first = head.split(b'\r\n', 1)[0].decode('latin-1')
        is_apk = '/app/apk' in first
        cut_at = None
        if is_apk:
            with lock:
                if state['cuts']:
                    cut_at = state['cuts'].pop(0)
        target = socket.create_connection(('127.0.0.1', TARGET_PORT), timeout=30)
        try:
            target.settimeout(120)
            target.sendall(head)

            def up():
                try:
                    while True:
                        d = client.recv(65536)
                        if not d:
                            break
                        target.sendall(d)
                except OSError:
                    pass
                try:
                    target.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

            threading.Thread(target=up, daemon=True).start()
            # 服务器 -> App。先把响应头分出来, 之后的都算正文
            data = target.recv(65536)
            while b'\r\n\r\n' not in data:
                data += target.recv(65536)
            i = data.index(b'\r\n\r\n') + 4
            client.sendall(data[:i])
            rest, body = data[i:], len(data) - i
            if rest:
                client.sendall(rest)
            status = data.split(b'\r\n', 1)[0]
            code = status.split(b' ')[1] if b' ' in status else b''
            if is_apk:
                log(n, '%s  %s' % (first.split(' ')[1].split('?')[0], status.decode('latin-1')))
            t0, sent = time.time(), body

            def pace():
                """按 --rate 的速度发: 发够了这个时刻该发的量就等一等"""
                if RATE:
                    wait = sent / RATE - (time.time() - t0)
                    if wait > 0:
                        time.sleep(wait)

            pace()
            if cut_at is not None and code in (b'200', b'206'):
                while body < cut_at:
                    d = target.recv(min(65536, cut_at - body))
                    if not d:
                        break
                    client.sendall(d)
                    body += len(d)
                    sent = body
                    pace()
                log(n, '下载请求发完 %d 个字节的正文后按设置掐断' % body)
                return          # 两边的连接都关掉(with 和 finally)
            while True:
                d = target.recv(65536)
                if not d:
                    break
                client.sendall(d)
                sent += len(d)
                pace()
        finally:
            target.close()
    except OSError as e:
        log(n, '出错: %s' % e)
    finally:
        try:
            client.close()
        except OSError:
            pass


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(('127.0.0.1', LISTEN))
    srv.listen(16)
    print('转发 127.0.0.1:%d -> 127.0.0.1:%d  (下载请求掐断点: %s; 一开始拒绝的连接: %d; 拒绝到这个文件删除为止: %s; 下载限速: %d 字节/秒)' % (
        LISTEN, TARGET_PORT, state['cuts'], state['fail_left'], FAIL_FILE, RATE), flush=True)
    while True:
        c, _ = srv.accept()
        with lock:
            seq[0] += 1
            n = seq[0]
        threading.Thread(target=handle, args=(c, n), daemon=True).start()


main()
