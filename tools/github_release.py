#!/usr/bin/env python3
"""在 GitHub 上给一个标签建 Release、上传文件, 并确认仓库打开了"私下报告漏洞"。本机没有 gh, 所以用 GitHub 的接口。
不带 --run 时只核对, 不做任何修改:
  本机:   标签存在, 并且和远程上是同一个提交; 说明文件、要上传的文件都在; 某个上传文件旁边有它的 .sha256 时, 两者对得上
  GitHub: 登录凭据能用; 远程 main 最新的那一次 CI 已经跑完并且通过; 这个标签还没有 Release; "私下报告漏洞"开没开
--run 才执行, 按顺序:
  1. "私下报告漏洞"没开就打开
  2. 先建一个草稿 Release(不公开), 上传文件; 每传一个, 核对 GitHub 记下的字节数和它给的 SHA-256
  3. 以上都通过才把草稿发布; 发布之后把每个 .apk 从公开的地址下载回来, 再核对一遍 SHA-256
     (发出去的必须就是测过的那一个文件)
中途任何一步不对就停下: 草稿留在 GitHub 上(不公开), 打印回滚命令。
用法(在项目根目录):
  python -I tools/github_release.py <标签> --notes <说明的 Markdown 文件> --asset <文件> [--asset <文件> ...]
  python -I tools/github_release.py <标签> ... --run                       执行
  python -I tools/github_release.py --delete <标签> --run                   回滚: 删掉这个标签的 Release(标签本身不动)
退出码: 0 核对通过(或执行成功); 1 GitHub 上有不符合的, 或者执行失败; 2 用法、本机的条件不满足
凭据: git 在这台机器上存的那一份(就是 git push 用的那个, 由 credential helper 给出)。这个脚本只在内存里用它, 不显示、不存盘。
不做的事: 不打标签, 不推送, 不改仓库的其他设置。
没有自检(要连 GitHub); 2026-12-22 用 v1.3.4、v1.3.5、v1.3.6 各实际发布过一次。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                 # tools/ -> 项目根目录
API = 'https://api.github.com'
HEADERS = {'Accept': 'application/vnd.github+json', 'User-Agent': 'evcharge-release', 'X-GitHub-Api-Version': '2022-11-28'}


class Stop(Exception):
    """做不下去了: 消息就是原因"""


def git(*args):
    r = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never'))
    if r.returncode != 0:
        raise Stop('git %s 失败(退出码 %d): %s' % (args[0], r.returncode, r.stderr.decode('utf-8', 'replace').strip()[-200:]))
    return r.stdout.decode('utf-8', 'replace').strip()


def repo_of_remote():
    m = re.search(r'github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$', git('remote', 'get-url', 'origin'))
    if not m:
        raise Stop('origin 不是 GitHub 上的仓库')
    return m.group(1) + '/' + m.group(2)


def token():
    """git 存着的 GitHub 登录凭据。只返回给调用它的函数, 不打印"""
    r = subprocess.run(['git', 'credential', 'fill'], cwd=ROOT, input=b'protocol=https\nhost=github.com\n\n', capture_output=True,
                       env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never'))
    if r.returncode != 0:
        raise Stop('取不到 GitHub 的登录凭据(退出码 %d)' % r.returncode)
    d = dict(l.split('=', 1) for l in r.stdout.decode('utf-8', 'replace').splitlines() if '=' in l)
    if not d.get('password'):
        raise Stop('git 没有存 GitHub 的登录凭据')
    return d['password']


def api(method, url, tok, body=None, ctype='application/json'):
    """调一次接口。返回 (状态码, 解析后的 JSON 或者一句话的错误说明)"""
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode('utf-8')
    h = dict(HEADERS, Authorization='Bearer ' + tok)
    if data is not None:
        h['Content-Type'] = ctype
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=180) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw[:1] in (b'{', b'[') else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            msg = json.loads(raw).get('message')
        except (ValueError, AttributeError):
            msg = None
        return e.code, (msg or raw[:200].decode('utf-8', 'replace') or e.reason)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def local_check(tag, notes, assets):
    """本机的条件。返回要上传的 (名字, 路径, 字节数, SHA-256)"""
    commit = git('rev-parse', '--verify', tag + '^{commit}')
    remote = dict(l.split()[::-1] for l in git('ls-remote', '--tags', 'origin', 'refs/tags/' + tag + '*').splitlines())
    if remote.get('refs/tags/' + tag + '^{}') != commit and remote.get('refs/tags/' + tag) != commit:
        raise Stop('远程上没有标签 %s, 或者它指的提交和本机的不一样。先推送标签' % tag)
    if not os.path.isfile(notes) or not os.path.getsize(notes):
        raise Stop('说明文件 %s 不存在或者是空的' % notes)
    out = []
    for a in assets:
        if not os.path.isfile(a):
            raise Stop('要上传的文件 %s 不存在' % a)
        out.append((os.path.basename(a), a, os.path.getsize(a), sha256_of(a)))
    names = [o[0] for o in out]
    if len(set(names)) != len(names):
        raise Stop('要上传的文件里有重名的')
    for name, path, size, digest in out:
        if name.endswith('.sha256'):
            target = [o for o in out if o[0] == name[:-7]]
            if target and open(path, encoding='utf-8').read().split()[0] != target[0][3]:
                raise Stop('%s 里写的校验值和 %s 对不上' % (name, target[0][0]))
    print('== 本机: 标签 %s 指向提交 %s, 远程上一样; 说明 %s; 要上传 %d 个文件' % (tag, commit[:10], os.path.basename(notes), len(out)))
    for name, path, size, digest in out:
        print('   %-34s %9d 字节  SHA-256 %s…' % (name, size, digest[:16]))
    return out


def remote_check(repo, tok, tag):
    """GitHub 上的条件。返回 (问题列表, 私下报告漏洞开没开, CI 那次运行的说法)"""
    problems = []
    code, me = api('GET', API + '/repos/' + repo, tok)
    if code != 200:
        return ['凭据不能用, 或者读不到仓库 %s: HTTP %s %s' % (repo, code, me)], None, ''
    head = dict(l.split()[::-1] for l in git('ls-remote', 'origin', 'refs/heads/main').splitlines()).get('refs/heads/main')
    code, runs = api('GET', API + '/repos/%s/actions/runs?head_sha=%s&event=push&per_page=10' % (repo, head), tok)
    ci = ''
    if code != 200 or not runs.get('workflow_runs'):
        problems.append('远程 main 的最新提交(%s)还没有 CI 的记录' % head[:10])
    else:
        r = runs['workflow_runs'][0]
        ci = '%s %s' % (r['status'], r.get('conclusion'))
        if r['status'] != 'completed':
            problems.append('远程 main 的最新提交(%s)的 CI 还没跑完(%s)' % (head[:10], r['status']))
        elif r.get('conclusion') != 'success':
            problems.append('远程 main 的最新提交(%s)的 CI 没有通过(%s)' % (head[:10], r.get('conclusion')))
    code, rel = api('GET', API + '/repos/%s/releases?per_page=50' % repo, tok)
    if code != 200:
        problems.append('读不到 Release 列表: HTTP %s %s' % (code, rel))
    elif any(x.get('tag_name') == tag for x in rel):
        problems.append('%s 已经有 Release 了' % tag)
    code, vr = api('GET', API + '/repos/%s/private-vulnerability-reporting' % repo, tok)
    enabled = vr.get('enabled') if code == 200 and isinstance(vr, dict) else None
    if enabled is None:
        problems.append('读不到"私下报告漏洞"的状态: HTTP %s %s(这个接口要仓库管理员的凭据)' % (code, vr))
    print('== GitHub: %s; 远程 main %s 的 CI: %s; "私下报告漏洞": %s' % (repo, head[:10], ci or '没有记录', {True: '开着', False: '没开'}.get(enabled, '读不到')))
    return problems, enabled, ci


def create(repo, tok, tag, notes, files, enabled):
    print('== 1. 私下报告漏洞')
    if enabled:
        print('   已经开着')
    else:
        code, out = api('PUT', API + '/repos/%s/private-vulnerability-reporting' % repo, tok, body=b'')
        if code != 204:
            raise Stop('打开失败: HTTP %s %s' % (code, out))
        print('   已打开')
    print('== 2. 建草稿并上传')
    with open(notes, encoding='utf-8') as f:
        body = f.read()
    version = tag[1:] if tag.startswith('v') else tag
    code, rel = api('POST', API + '/repos/%s/releases' % repo, tok,
                    {'tag_name': tag, 'name': '充电桩速查 ' + version, 'body': body, 'draft': True, 'prerelease': False})
    if code != 201 or not isinstance(rel, dict):
        raise Stop('建草稿失败: HTTP %s %s' % (code, rel))
    rid, upload = rel['id'], rel['upload_url'].split('{')[0]
    print('   草稿 %s 建好了(编号 %d)' % (rel['name'], rid))
    try:
        for name, path, size, digest in files:
            with open(path, 'rb') as f:
                code, a = api('POST', upload + '?name=' + urllib.parse.quote(name), tok, body=f.read(), ctype='application/octet-stream')
            if code != 201 or not isinstance(a, dict):
                raise Stop('上传 %s 失败: HTTP %s %s' % (name, code, a))
            if a.get('size') != size:
                raise Stop('上传 %s 之后 GitHub 记的字节数(%s)和本机的(%d)不一样' % (name, a.get('size'), size))
            if a.get('digest') and a['digest'] != 'sha256:' + digest:
                raise Stop('上传 %s 之后 GitHub 记的 SHA-256(%s)和本机的不一样' % (name, a['digest']))
            print('   已上传 %-34s %9d 字节  %s' % (name, a.get('size'), a.get('digest') or 'GitHub 没有给校验值'))
        print('== 3. 发布')
        code, rel = api('PATCH', API + '/repos/%s/releases/%d' % (repo, rid), tok, {'draft': False, 'make_latest': 'true'})
        if code != 200 or not isinstance(rel, dict) or rel.get('draft'):
            raise Stop('发布失败: HTTP %s %s' % (code, rel))
    except Stop as e:
        print('STOP: %s\n草稿留在 GitHub 上(不公开)。回滚: python -I tools/github_release.py --delete %s --run' % (e, tag))
        return 1
    print('   已发布: %s' % rel['html_url'])
    print('== 4. 把安装包从公开的地址下载回来核对')
    ok = True
    for name, path, size, digest in files:
        if not name.endswith('.apk'):
            continue
        url = 'https://github.com/%s/releases/download/%s/%s' % (repo, tag, urllib.parse.quote(name))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'evcharge-release'}), timeout=300) as r:
                data = r.read()
        except (urllib.error.URLError, OSError) as e:
            print('   FAIL 下载不回来 %s: %s' % (name, e))
            ok = False
            continue
        good = len(data) == size and hashlib.sha256(data).hexdigest() == digest
        print('   %s %s: 下载到 %d 字节, SHA-256 %s' % ('ok  ' if good else 'FAIL', name, len(data), '和本机的一样' if good else '和本机的不一样'))
        ok = ok and good
    print('== 完成' if ok else '== 发布了, 但下载回来的核对没通过: 回滚: python -I tools/github_release.py --delete %s --run' % tag)
    return 0 if ok else 1


def delete(repo, tok, tag):
    code, rel = api('GET', API + '/repos/%s/releases?per_page=100' % repo, tok)
    hits = [x for x in (rel if code == 200 and isinstance(rel, list) else []) if x.get('tag_name') == tag]
    if not hits:
        print('%s 没有 Release(草稿也算在内), 没有做任何事' % tag)
        return 0
    for x in hits:
        code, out = api('DELETE', API + '/repos/%s/releases/%d' % (repo, x['id']), tok)
        if code != 204:
            print('删除 %s(编号 %d)失败: HTTP %s %s' % (tag, x['id'], code, out))
            return 1
        print('已删除 %s 的%s Release(编号 %d); 标签本身没有动' % (tag, '草稿' if x.get('draft') else '', x['id']))
    return 0


def main(argv):
    delete_mode = len(argv) >= 2 and argv[0] == '--delete'
    run = '--run' in argv
    argv = [a for a in argv if a != '--run']
    tag = argv[1] if delete_mode else (argv[0] if argv and not argv[0].startswith('--') else None)
    notes, assets, i = None, [], (1 if tag else 0)
    while not delete_mode and i < len(argv):
        if argv[i] == '--notes' and i + 1 < len(argv):
            notes = argv[i + 1]
        elif argv[i] == '--asset' and i + 1 < len(argv):
            assets.append(argv[i + 1])
        else:
            print(__doc__)
            return 2
        i += 2
    if not tag or delete_mode and len(argv) != 2 or not delete_mode and not (notes and assets):
        print(__doc__)
        return 2
    try:
        files = None if delete_mode else local_check(tag, notes, assets)
        repo = repo_of_remote()
        tok = token()
        if delete_mode:
            if not run:
                print('只核对: --delete %s 会删掉它的 Release(标签不动)。加 --run 才执行' % tag)
                return 0
            return delete(repo, tok, tag)
        problems, enabled, ci = remote_check(repo, tok, tag)
        for p in problems:
            print('   不符合: ' + p)
        if not run:
            print('结论: %s。只核对了, 没有改动; 加 --run 才执行' % ('可以执行' if not problems else '现在不能执行'))
            return 0 if not problems else 1
        if problems:
            print('STOP: 有不符合的地方(见上), 没有做任何改动')
            return 1
        return create(repo, tok, tag, notes, files, enabled)
    except Stop as e:
        print('STOP: %s' % e)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
