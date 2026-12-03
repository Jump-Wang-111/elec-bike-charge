#!/usr/bin/env python3
"""本机工具用的凭据和地址: 项目根目录下 config/secrets.json(不入库)。字段说明见模板 config/secrets.example.json。
用法: sys.path.insert(本目录) 之后  import local_config;  cfg = local_config.load()
文件不在、不是合法的 JSON、缺项: 抛 ConfigError, 消息里写明是哪一项。不猜、不用默认值顶替。"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # tools/ -> 项目根目录
FILE = os.path.join(ROOT, 'config', 'secrets.json')
EXAMPLE = os.path.join(ROOT, 'config', 'secrets.example.json')
REQUIRED = {'ssh.host': str, 'ssh.port': int, 'ssh.user': str, 'ssh.password': str, 'ssh.host_key': str,
            'token_key': str, 'relay_url': str}


class ConfigError(Exception):
    pass


def _get(d, path):
    for k in path.split('.'):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def load(path=FILE):
    """读配置并核对必填的项。返回字典; 有问题时抛 ConfigError"""
    if not os.path.exists(path):
        raise ConfigError('没有 %s: 照 %s 复制一份, 填上实际的值(这个文件不入库)' % (os.path.relpath(path, ROOT), os.path.relpath(EXAMPLE, ROOT)))
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
    except ValueError as e:
        raise ConfigError('%s 不是合法的 JSON: %s' % (os.path.relpath(path, ROOT), e))
    for key, kind in REQUIRED.items():
        v = _get(d, key)
        if v is None or v == '' or (kind is int and not isinstance(v, int)) or (kind is str and not isinstance(v, str)):
            raise ConfigError('%s 里缺 %s(应当是%s)' % (os.path.relpath(path, ROOT), key, '整数' if kind is int else '文字'))
    return d


def relay_base(cfg):
    """公网中转的地址, 末尾不带斜杠"""
    return cfg['relay_url'].rstrip('/')


def app_server_url(cfg):
    """填进 App 的"服务器地址"那一行(含密钥, 不要显示、不要入库)"""
    return '%s/?key=%s' % (relay_base(cfg), cfg['token_key'])
