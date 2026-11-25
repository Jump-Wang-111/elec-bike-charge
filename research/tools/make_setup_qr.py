#!/usr/bin/env python3
"""生成"给朋友配置 App 用的二维码"图片。二维码里是一行令牌服务地址(含密钥)。
朋友装好 App 后: 设置 -> "从二维码图片填写" -> 选这张图 -> 地址填进去了 -> 点"保存"。

- 密钥和地址从不上库的凭据文件里读(research/mitm/_server_token_store.py、research/token_pusher.py), 这里不重复保存, 也不显示
- 图片在本机生成, 不经过任何网站
- 图片里含密钥: 不要入库(输出的文件名已列入 .gitignore), 不要发到群里, 只私下发给信得过的人。
  拿到这个地址的人可以取到服务器上的平台令牌(见契约文档第十五节、第十八节的风险部分)

需要 qrcode 和 pillow:  pip install qrcode pillow
用法(在项目根目录): python -I research/tools/make_setup_qr.py [输出图片]
     默认输出到项目根目录的 朋友配置二维码.png
退出码: 0 成功; 2 读不到凭据或者缺少库
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def main():
    try:
        import qrcode
    except ImportError:
        print('缺少 qrcode 库: 请先执行  pip install qrcode pillow')
        return 2
    store = open(os.path.join(ROOT, 'research', 'mitm', '_server_token_store.py'), encoding='utf-8').read()
    pusher = open(os.path.join(ROOT, 'research', 'token_pusher.py'), encoding='utf-8').read()
    key = re.search(r'^ACCESS_KEY\s*=\s*"([^"]+)"', store, re.M)
    server = re.search(r'^SERVER\s*=\s*"(https?://[^"]+)"', pusher, re.M)
    if not key or not server:
        print('读不到密钥或服务器地址: 检查 research/mitm/_server_token_store.py 里的 ACCESS_KEY 和 research/token_pusher.py 里的 SERVER')
        return 2
    url = '%s/?key=%s' % (server.group(1).rstrip('/'), key.group(1))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, '朋友配置二维码.png')
    img = qrcode.make(url, box_size=10, border=2)
    img.save(out)
    print('已生成', out, '%d×%d 像素' % img.size)
    print('二维码里的地址: %s/?key=〈%d 位, 不显示〉' % (server.group(1).rstrip('/'), len(key.group(1))))
    return 0


sys.exit(main())
