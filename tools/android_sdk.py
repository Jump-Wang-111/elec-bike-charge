#!/usr/bin/env python3
"""Android SDK 的位置: 从 android/local.properties(不入库; 模板是 android/local.properties.example)里的 sdk.dir 读。
用到它的: tools/publish_apk.py(aapt、apksigner), tests/ 里的各个脚本(adb)。
用法: sys.path.insert(0, <tools 目录>); import android_sdk;  android_sdk.sdk_dir() / android_sdk.adb() / android_sdk.build_tools()
读不到时抛 SdkError, 消息里写明是哪一项; 不猜、不用默认位置顶替。"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # tools/ -> 项目根目录


class SdkError(Exception):
    pass


def sdk_dir():
    p = os.path.join(ROOT, 'android', 'local.properties')
    if not os.path.exists(p):
        raise SdkError('没有 android/local.properties, 不知道 Android SDK 在哪里'
                       '(照 android/local.properties.example 复制一份, 填上 sdk.dir)')
    m = re.search(r'^sdk\.dir\s*=\s*(.+)$', open(p, encoding='utf-8').read(), re.M)
    if not m:
        raise SdkError('android/local.properties 里没有 sdk.dir')
    # Java 的 properties 文件里冒号和反斜杠前面要再加一个反斜杠
    return m.group(1).strip().replace('\\:', ':').replace('\\\\', '\\')


def adb():
    """adb 可执行文件(platform-tools 里)"""
    return os.path.join(sdk_dir(), 'platform-tools', 'adb.exe' if os.name == 'nt' else 'adb')


def build_tools():
    """build-tools 里版本最高的那一个的目录(里面要有 aapt 和 apksigner)"""
    base = os.path.join(sdk_dir(), 'build-tools')
    best = None
    try:
        names = os.listdir(base)
    except OSError as e:
        raise SdkError('读不了 %s: %s' % (base, e))
    for d in names:
        if os.path.isfile(os.path.join(base, d, 'aapt.exe' if os.name == 'nt' else 'aapt')):
            key = tuple(int(x) for x in re.findall(r'\d+', d))
            if best is None or key > best[0]:
                best = (key, os.path.join(base, d))
    if not best:
        raise SdkError('%s 下面没有带 aapt 的版本' % base)
    return best[1]
