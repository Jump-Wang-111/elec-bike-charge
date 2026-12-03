#!/usr/bin/env python3
"""核对仓库里所有 Python 脚本中"按自己所在位置算出来的路径"是不是都指向存在的东西, 以及有没有"用了模块却没有 import"。
背景: 2026-12-03 目录结构大改(文件从两层目录搬到三层目录)之后, "从我所在的位置往上数几层是项目根目录"的写法有 23 处算错了
(第一轮 13 处是撞上的和用路径核对找出来的; 回归测试又撞上 expect_fix.py, 加上"ROOT 必须是项目根目录"的规则之后一次找出 9 个文件),
grep 搜旧路径搜不到这种错误。改了目录结构、或者挪动了脚本之后跑一遍。

做法: 逐行看 tests/、tools/、research/、server/ 下每个入库的 .py 里的两种语句:
    NAME = <由 os.path.join/dirname/abspath、括号、逗号、加号、字符串、__file__ 和前面算过的名字组成的表达式>
    sys.path.insert(0, <同样的表达式>)
表达式里有别的成分(变量、函数调用)就不求值、跳过。求出来的路径用 os.path.exists 核对; sys.path.insert 的目录另外核对:
文件里 import 的模块凡是在仓库里有的(不是标准库、第三方包), 必须能在那个目录里找到。
另外三条规则:
    名字叫 ROOT 的变量, 值必须就是项目根目录(2026-12-03 有 9 个文件的 ROOT 少算或多算了一层, 其中 publish_apk.py 会在下次发布时出错)
    以读的方式 open() 的文件, 路径是"已知名字和字符串拼出来的"那些, 必须存在
    用到了常用标准库模块的名字(os、sys、re、subprocess……), 就必须有对应的 import
运行时才生成的目录、本机才有的测试样本、服务器上才有的数据列在 ALLOW_MISSING 里, 不算错。
用法(在项目根目录): python -I tools/check_paths.py       CI 每次推送也跑
退出码: 0 全部对; 1 有不对的
"""
import ast
import io
import os
import re
import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIRS = ('tests', 'tools', 'research', 'server')
# 这些路径入库的文件里没有, 所以允许不存在: 运行时才建的目录; 本机才有的测试样本(被忽略名单挡在仓库之外); 服务器上才有的数据
ALLOW_MISSING = {'android/app/build/test_apks', 'tests/emulator/shots', 'tests/fixtures', 'tests/fixtures/real_socket_photo.jpg',
                 'server/data', 'server/data/last_token.json', 'server/app', 'server/app/release.json'}
ASSIGN = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.+?)\s*(?:#.*)?$")
INSERT = re.compile(r"^\s*sys\.path\.insert\(\s*0\s*,\s*(.+?)\s*\)\s*(?:#.*)?$")
IMPORT = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)
STDLIB = {'os', 'sys', 're', 'json', 'subprocess', 'time', 'tempfile', 'shutil', 'hashlib', 'struct', 'zipfile', 'glob', 'io', 'math',
          'random', 'threading', 'stat', 'collections', 'importlib', 'base64', 'socket', 'http', 'urllib', 'signal', 'fcntl', 'pwd', 'grp'}


def repo_modules():
    """仓库里有的模块名(入库的 .py 文件的名字去掉后缀)"""
    out = subprocess.run(['git', 'ls-files', '-z'], capture_output=True, cwd=ROOT, check=True).stdout
    return {os.path.basename(f)[:-3] for f in out.decode('utf-8').split('\0') if f.endswith('.py')}


MODULES = repo_modules()


def safe(expr, names):
    """表达式只由这些成分组成: os.path 的三个函数、__file__、字符串、已知名字、括号逗号加号"""
    toks = re.findall(r"os\.path\.(?:join|dirname|abspath)|__file__|'[A-Za-z0-9_./\-]*'|[A-Z][A-Z0-9_]*|[\s(),+]", expr)
    return ''.join(toks) == expr and all(t in names or not re.fullmatch(r'[A-Z][A-Z0-9_]*', t) for t in toks)


def rel(val):
    val = val.replace('\\', '/')
    return os.path.relpath(val, ROOT).replace(os.sep, '/') if os.path.isabs(val) and val.lower().startswith(ROOT.replace('\\', '/').lower()) else val


def missing_imports(src):
    """用到了 STDLIB 里的模块名、却没有 import 也没有在别处绑定它的"""
    bound = set()
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return ['(语法错误: %s)' % e]
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            bound.update(a.asname or a.name.split('.')[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            bound.update(a.asname or a.name for a in n.names)
        elif isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            bound.add(n.name)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            bound.add(n.id)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
    return sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in STDLIB} - bound)


def check(path):
    """返回这个文件里的问题列表"""
    relpath = os.path.relpath(path, ROOT).replace(os.sep, '/')
    src = io.open(path, encoding='utf-8').read()
    ns = {'__file__': path}
    need = [m for m in dict.fromkeys(IMPORT.findall(src)) if m in MODULES]
    out = ['%s: 用了 %s 却没有 import' % (relpath, m) for m in missing_imports(src)]
    for line in src.splitlines():
        m = INSERT.match(line)
        if m and safe(m.group(1), ns):
            try:
                val = eval(m.group(1), {'os': os}, dict(ns))      # noqa: S307  表达式已限定成只有路径函数和字符串
            except SyntaxError:
                continue                                         # 写在好几行里的表达式: 这里只看单行, 不核对
            except Exception as e:
                out.append('%s: sys.path.insert(0, %s) 求不出值: %r' % (relpath, m.group(1)[:70], e))
                continue
            if need and (not os.path.isdir(val) or not any(os.path.exists(os.path.join(val, x + '.py')) for x in need)):
                out.append('%s: sys.path.insert 指向 %s, 但那里没有它要 import 的 %s' % (relpath, rel(val), ', '.join(need)))
            continue
        m = ASSIGN.match(line)
        if m and 'os.path' in m.group(2) and safe(m.group(2), ns):
            try:
                val = eval(m.group(2), {'os': os}, dict(ns))
            except SyntaxError:
                continue                                         # 写在好几行里的表达式: 这里只看单行, 不核对
            except Exception as e:
                out.append('%s: %s = %s 求不出值: %r' % (relpath, m.group(1), m.group(2)[:70], e))
                continue
            ns[m.group(1)] = val
            if m.group(1) == 'ROOT' and isinstance(val, str) and os.path.normcase(os.path.normpath(val)) != os.path.normcase(ROOT):
                out.append('%s: %s = %s  ->  %s 不是项目根目录(2026-12-03 搬家后 expect_fix.py 就是这样错的)' % (
                    relpath, m.group(1), m.group(2).replace('os.path.', '')[:70], rel(val)))
            if 'join' in m.group(2) and isinstance(val, str) and not os.path.exists(val) and rel(val) not in ALLOW_MISSING:
                out.append('%s: %s = %s  ->  %s 不存在' % (relpath, m.group(1), m.group(2).replace('os.path.', '')[:70], rel(val)))
    out += read_opens(src, ns, relpath)
    return out


def read_opens(src, ns, relpath):
    """以读的方式 open() 的文件里, 路径是"已知名字和字符串用 os.path.join 拼出来的"那些: 文件必须存在
    (写成什么模式看不出来的一律当读; 路径里有本文件里别的变量、函数调用的不核对)"""
    out = []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return out
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'open' and n.args):
            continue
        mode = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else next(
            (k.value.value for k in n.keywords if k.arg == 'mode' and isinstance(k.value, ast.Constant)), None)
        if isinstance(mode, str) and any(c in mode for c in 'wax+'):
            continue
        expr = ast.unparse(n.args[0])
        if 'join' not in expr or not safe(expr, ns):
            continue
        try:
            val = eval(expr, {'os': os}, dict(ns))                  # noqa: S307  表达式已限定成只有路径函数和字符串
        except Exception:
            continue
        if isinstance(val, str) and not os.path.exists(val) and rel(val) not in ALLOW_MISSING:
            out.append('%s: 第 %d 行读 %s, 但它不存在' % (relpath, n.lineno, rel(val)))
    return out


def main():
    # 只核对入库的文件(和 CI 里的情况一样; 本机不入库的脚本不在检查范围里)
    out = subprocess.run(['git', 'ls-files', '-z', '--', *DIRS], capture_output=True, cwd=ROOT, check=True).stdout
    files = [f for f in out.decode('utf-8').split('\0') if f.endswith('.py')]
    problems = []
    for f in sorted(files):
        problems += check(os.path.join(ROOT, f))
    for p in problems:
        print('!! ' + p)
    print('核对了 %s 下入库的 %d 个脚本; 问题 %d 处' % ('、'.join(DIRS), len(files), len(problems)))
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
