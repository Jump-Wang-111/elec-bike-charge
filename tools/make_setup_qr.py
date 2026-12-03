#!/usr/bin/env python3
"""生成"给朋友配置 App 用的二维码"图片。二维码里是一行 App 的服务器地址(含密钥)。
朋友装好 App 后: 设置 -> "从二维码图片填写" -> 选这张图 -> 地址填进去了 -> 点"保存"。

- 地址和密钥从本机不入库的 config/secrets.json 里读(tools/local_config.py), 这里不重复保存, 也不显示
- 图片在本机生成, 不经过任何网站
- 图片里含密钥: 不要入库(默认的输出位置 config/ 已列入 .gitignore), 不要发到群里, 只私下发给信得过的人。
  拿到这个地址的人可以经由服务器查询充电桩、上传现场记录、下载安装包(README 里"配置服务器地址"一节)

需要 qrcode 和 pillow:  pip install qrcode pillow
用法(在项目根目录): python -I tools/make_setup_qr.py [输出图片]
     默认输出到 config/朋友配置二维码.png
退出码: 0 成功; 2 读不到配置或者缺少库
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import local_config                          # noqa: E402


def main():
    try:
        import qrcode
    except ImportError:
        print('缺少 qrcode 库: 请先执行  pip install qrcode pillow')
        return 2
    try:
        cfg = local_config.load()
    except local_config.ConfigError as e:
        print(e)
        return 2
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(local_config.ROOT, 'config', '朋友配置二维码.png')
    os.makedirs(os.path.dirname(out) or '.', exist_ok=True)
    img = qrcode.make(local_config.app_server_url(cfg), box_size=10, border=2)
    img.save(out)
    print('已生成', out, '%d×%d 像素' % img.size)
    print('二维码里的地址: %s/?key=〈%d 位, 不显示〉' % (local_config.relay_base(cfg), len(cfg['token_key'])))
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
