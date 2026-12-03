#!/usr/bin/env python3
"""测试用的二维码图片(tests/app/qr_test.py 用), 和平台桩上贴的一样的链接。存在系统临时目录的 evcharge_test_service/qr/ 里, 缺了就生成:
  qr_channel.png          插口码: 第二食堂 2 号插口(真实的码; 模拟平台和真实平台对它都回 FFFF000102048259)
  qr_device.png           设备码: 预置的 4 台之一(信息科学实验楼南侧)
  qr_channel_unknown.png  插口码, 平台不认识
  qr_other.png            一个二维码, 但内容是普通文字
real_socket_photo.jpg 是用户师弟拍的真实照片(暗、码小), 一份副本放在 tests/fixtures/ 里(不入库), 不复制、不生成:
path('real_photo.jpg') 给出它的位置(环境变量 EVCHARGE_REAL_QR_PHOTO 指定了别的文件时用那个); 文件不在时 qr_test.py 如实写"跳过"。"""
import os
import sys
import tempfile

import qrcode

FILES = {'qr_channel.png': 'c=0000000000054473',
         'qr_device.png': 'q=0400000000013703',
         'qr_channel_unknown.png': 'c=0000000000000001',
         'qr_other.png': None}
LINK = 'http://wx.99cda.com/cda-wx/wb.do?w=gh_9221e49e6f4a&'
DIR = os.path.join(tempfile.gettempdir(), 'evcharge_test_service', 'qr')
REAL_DEFAULT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'fixtures', 'real_socket_photo.jpg')   # tests/fixtures/


def path(name):
    """这张图片的本机路径(测试图片缺了就先生成); real_photo.jpg 给出原文件(可能不存在)"""
    if name == 'real_photo.jpg':
        return os.environ.get('EVCHARGE_REAL_QR_PHOTO', REAL_DEFAULT)
    os.makedirs(DIR, exist_ok=True)
    p = os.path.join(DIR, name)
    if not os.path.exists(p):
        text = LINK + FILES[name] if FILES[name] else 'hello, this is not a charging pile QR code'
        qrcode.make(text, box_size=12, border=3).save(p)
    return p


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    for n in list(FILES) + ['real_photo.jpg']:
        p = path(n)
        print('%-26s %s %s' % (n, '%d 字节' % os.path.getsize(p) if os.path.exists(p) else '(不在)', p))
