#!/usr/bin/env python3
"""核对文档里的链接和反引号里的仓库路径都指向存在的东西。改了文档、挪动了文件或改了文件名之后跑一遍。
背景: 文档里的路径是手写的, 文件挪了位置、改了名字之后文字不会跟着变。这种错误拿旧名字去 grep 搜不全
(2026-12-05 文档重构之后, 服务器代码的注释里还有 12 处按旧节号引用契约文档, 到 2026-12-22 按规则搜才找干净)。

做法: 逐篇看入库的 .md(或者命令行给的那几篇)里的两种写法:
    Markdown 链接 [文字](目标)     按这篇文档所在的目录解析(以 / 开头的按项目根目录); http、https、mailto 和只有 # 的不算
    反引号里的仓库路径             从仓库顶层的一个目录或文件写起, 含 /, 没有空格和 < * |, 以 .md .py .json … 结尾, 或者是目录(以 / 结尾);
                                  可以带 ":行号"。不是从顶层写起的(例如 server/README.md 里相对于 server/ 的 data/)、
                                  服务器上的绝对路径、Windows 的路径、网址都不核对; 写在整条命令里的(带空格)、中间用省略号省掉的
                                  (android/…/Updater.kt)也不核对。指到仓库外面的链接核对不了, 跳过
一个目标不存在时分三种:
    被 .gitignore 的规则挡着的(密钥、构建产物、服务器上才有的数据): 入库的内容里本来就没有它, 在只含入库内容的克隆里核对不了,
        单独列出来, 不算问题
    只出现在原文照录的历史文档里(HISTORICAL): 路径是当时的写法, 单独列出来, 不算问题
    别的: 算问题(路径写错了, 或者这个文件该入库却没有入库)
用法(在项目根目录): python -I tools/doc_links.py [<文档在仓库里的相对路径>...]      不给参数: 入库的全部 .md
退出码: 0 没有问题; 1 有问题; 2 用法不对
"""
import os
import posixpath
import re
import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                 # tools/ -> 项目根目录
EXT = ('.md', '.py', '.json', '.yml', '.yaml', '.sh', '.txt', '.example', '.service', '.timer')
HISTORICAL = {'docs/事故经过摘录.md'}   # 原文照录的历史: 里面的路径是当时的写法
LINK = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')
TICK = re.compile(r'`([^`\n]+)`')


def tracked():
    """入库的全部 .md 在仓库里的相对路径"""
    r = subprocess.run(['git', '-c', 'core.quotepath=false', 'ls-files', '--', '*.md'], cwd=ROOT, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError('git ls-files 失败(退出码 %d)' % r.returncode)
    return [x for x in r.stdout.decode('utf-8').split('\n') if x]


def ignored(path):
    """这个仓库路径是不是被 .gitignore 的规则挡着的"""
    g = subprocess.run(['git', '-c', 'core.excludesFile=' + os.devnull, 'check-ignore', '-q', '--', path], cwd=ROOT, capture_output=True)
    if g.returncode not in (0, 1):
        raise RuntimeError('git check-ignore %s 失败(退出码 %d)' % (path, g.returncode))
    return g.returncode == 0


def targets(doc, text):
    """这篇文档里的 (种类, 文档里的写法, 仓库里的路径)。仓库路径按 posix 的写法, 不带行号"""
    top = set(os.listdir(ROOT))
    out = []
    for m in LINK.finditer(text):
        t = m.group(1)
        if t.startswith(('http://', 'https://', 'mailto:', '#')):
            continue
        t = t.split('#')[0]
        if not t:
            continue
        full = posixpath.normpath(t.lstrip('/') if t.startswith('/') else posixpath.join(posixpath.dirname(doc), t))
        if full != '..' and not full.startswith('../'):       # 指到仓库外面的核对不了
            out.append(('链接', t, full))
    for m in TICK.finditer(text):
        s = m.group(1)
        if '/' not in s or re.search(r'[\s<*|]', s) or '://' in s or '...' in s or '…' in s:
            continue                                             # 省略写法的路径(android/…/Updater.kt)也不核对
        if s.startswith('/') or '\\' in s or re.match(r'^[A-Za-z]:', s) or s.split('/')[0] not in top:
            continue
        s = re.sub(r':\d+(-\d+)?$', '', s)
        out.append(('路径', s, s))
    return out


def main(argv):
    docs = argv or tracked()
    problems, gone, old = [], [], []
    total = 0
    for doc in docs:
        if os.path.isabs(doc) or not os.path.exists(os.path.join(ROOT, doc)):
            print('用法不对: %s 不是仓库里的文档(要写它在仓库里的相对路径)' % doc)
            return 2
        with open(os.path.join(ROOT, doc), encoding='utf-8') as f:
            text = f.read()
        for kind, shown, full in targets(doc, text):
            total += 1
            if os.path.exists(os.path.join(ROOT, full)):
                continue
            item = '%s 里的%s %s' % (doc, kind, shown)
            if doc in HISTORICAL:
                old.append(item)
            elif ignored(full):              # 目录的写法带着结尾的 / (本机没有这个目录时, git 只在带 / 时才认得出它是被忽略的目录)
                gone.append(item)
            else:
                problems.append(item)
    for item in problems:
        print('!! 不存在: ' + item)
    for item in gone:
        print('-- 不入库, 这里核对不了: ' + item)
    for item in old:
        print('-- 历史文档里的路径(当时的写法): ' + item)
    print('核对了 %d 篇文档里的 %d 个链接和路径; 问题 %d 处; 不入库、在这里核对不了的 %d 处; 历史文档里的 %d 处'
          % (len(docs), total, len(problems), len(gone), len(old)))
    return 1 if problems else 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except RuntimeError as e:
        print('STOP: %s' % e)
        sys.exit(2)
