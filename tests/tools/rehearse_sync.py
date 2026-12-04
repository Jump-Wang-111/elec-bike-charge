#!/usr/bin/env python3
"""演练 tools/sync_server.py 生成的服务器脚本。在 WSL 里以 root 运行, 不连服务器、不联网:
把同步脚本指向一个临时目录, systemctl、curl、ss、journalctl、iptables 换成假的(fake_cmds.py: 放在 PATH 最前面,
只打印脚本想看到的回答)。检查的情境:
  1. 只核对: 内容不同、没有、多出来的文件、单元目录里没有单元文件, 都报告对了
  2. 同步成功: 文件换入(内容、属主 root:root、脚本 755 其余 644), 被替换的留了备份, 服务器上才有的文件原样不动, 暂存目录清掉
  3. 事后回滚(运行 backup/<名字>/rollback.sh): 恢复成同步之前的样子, 新加的文件删掉
  4. 令牌服务重启后不健康: 自动回滚, 文件恢复, 结果是 ROLLED_BACK
  5. 代理服务重启后监听地址不对 / 日志里有 Traceback: 同上
  6. 上传的文件和清单对不上: 停在换入之前, 线上的文件没有动
  7. 只改属主权限的文件(内容一样): 权限改对了, 回滚后改回去
  8. 不在安全窗口(刚换过令牌, 或者续期服务正在运行): 一直在等, 线上的文件没有动
用法(在 Windows 的 Git Bash 里, 项目根目录):
  git ls-files server > <临时文件>
  MSYS_NO_PATHCONV=1 wsl -u root python3 /mnt/<盘>/.../tests/tools/rehearse_sync.py /mnt/<盘>/.../<项目根目录> <临时文件在 WSL 里的路径>
要以 root 运行: 换入的文件属主要设成 root, 不是 root 设不了。
"""
import atexit
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import time

sys.stdout.reconfigure(encoding='utf-8')
ROOT, LIST = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import sync_server as s  # noqa: E402
import fake_cmds  # noqa: E402

if os.geteuid() != 0:
    print('要以 root 运行(文件属主是 root 的检查只有 root 能通过)')
    sys.exit(2)
NAME = 'sync-REHEARSAL'
KEY = 'rehearsal-key-0123456789'
OLD = b'# old token_store.py\n'
W = tempfile.mkdtemp(prefix='evsync_rehearsal_')
atexit.register(shutil.rmtree, W, True)      # 中途抛异常而退出时也删掉临时目录(2026-12-04: WSL 的 /tmp 里清出过两个这样的)
R, ETC, STUBS = W + '/evcharge', W + '/etc-systemd', W + '/bin'
MANIFEST = W + '/manifest.tsv'
ENV = fake_cmds.install(STUBS, W, R)
LOG = W + '/calls.log'
n = bad = 0


def ok(cond, name, out=None):
    """out: 脚本的输出; 没通过时把它打印出来"""
    global n, bad
    n += 1
    bad += not cond
    print(('ok %2d %s' if cond else 'FAIL %d %s') % (n, name))
    if not cond and out:
        print(out.rstrip()[-1500:])
    return bool(cond)


def write(path, data, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    os.chmod(path, mode)


ok(all(os.path.exists(os.path.join(STUBS, f)) for f in fake_cmds.STUBS), '假的 %s 已就位' % '、'.join(fake_cmds.STUBS))

# ---------- 清单(和同步工具的 manifest() 同样的算法) ----------
entries = []
for rel in open(LIST, encoding='utf-8').read().split('\n'):
    if not rel:
        continue
    rel = rel[len('server/'):]
    with open(os.path.join(ROOT, 'server', rel), 'rb') as f:
        data = f.read()
    entries.append((rel, hashlib.sha256(data).hexdigest(), s.mode_of(rel)))
SHA = {rel: sha for rel, sha, _ in entries}


def reset(age=300, in_window=True, healthy=True):
    """摆一个"迁移之后的服务器目录": 令牌服务是旧文件, 服务器上才有的东西都在, 其余入库的文件还没有。
    healthy: 假的令牌服务重启之后健不健康(假的 curl 按这个回答)"""
    shutil.rmtree(R, ignore_errors=True)
    os.makedirs(ETC, exist_ok=True)
    for f in ('healthy', 'bad_listen', 'traceback', 'renew_running'):
        if os.path.exists(os.path.join(W, f)):
            os.remove(os.path.join(W, f))
    if healthy:
        open(os.path.join(W, 'healthy'), 'w').close()
    if not in_window:
        open(os.path.join(W, 'renew_running'), 'w').close()
    os.makedirs(R + '/data')
    write(R + '/token_store.py', OLD)
    write(R + '/secrets.json', json.dumps({'token_key': KEY}).encode(), 0o640)
    write(R + '/notify.json', b'{}', 0o600)
    write(R + '/data/last_token.json', json.dumps({'ts': int((time.time() - age) * 1000), 'openId': 'x', 'authorization': 'y'}).encode())
    write(R + '/app/release.json', b'{}')
    write(R + '/token_store.py.bak-20261123-000000', b'# older')
    write(R + '/stray.txt', b'stray')


def stage(rels, corrupt=None):
    """相当于 upload(): 把要换入的文件放进暂存目录"""
    for rel in rels:
        write(os.path.join(R, '_sync', NAME, 'files', rel), open(os.path.join(ROOT, 'server', rel), 'rb').read())
    if corrupt:
        write(os.path.join(R, '_sync', NAME, 'files', corrupt), b'corrupted')


def run(script, timeout=120):
    return fake_cmds.run(script, ENV, W + '/script.sh', timeout)


def content(rel):
    with open(os.path.join(R, rel), 'rb') as f:
        return f.read()


def meta(rel):
    st = os.lstat(os.path.join(R, rel))
    return '%o %d:%d' % (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid)


B = R + '/backup/' + NAME

# ---------- 1. 只核对 ----------
reset()
rc, out = run(s.report_script(entries, remote=R, etc=ETC, manifest_file=MANIFEST))
rows = s.parse_report(out)
ok(rc == 0, '只核对: 脚本正常结束')
ok([r for r, _ in rows.get('DIFF', [])] == ['token_store.py'], '只核对: token_store.py 报告为内容不同')
ok(len(rows.get('MISSING', [])) == len(entries) - 1, '只核对: 其余 %d 个报告为没有' % (len(entries) - 1))
ok([r for r, _ in rows.get('EXTRA', [])] == ['stray.txt'], '只核对: 多出来的文件只有 stray.txt(服务器上才有的不算)')
ok(len(rows.get('UNITLINK', [])) == 11 and all(n == '单元目录里没有' for _, n in rows['UNITLINK']), '只核对: 11 个单元文件报告为"单元目录里没有"')
ok('上次换令牌 300' in out and 'token_store ' in out, '只核对: 输出里有上次换令牌的秒数和各服务的状态')
ok(not os.path.exists(MANIFEST), '只核对: 临时清单文件已删掉')
ok('systemctl restart' not in open(LOG).read(), '只核对: 没有调用 systemctl restart')

# ---------- 2. 同步成功 ----------
changed = [rel for rel, _, _ in entries]
stage(changed)
services = s.restart_for(changed)
rc, out = run(s.run_script(NAME, entries, {rel: 'U' for rel in changed}, services, True, remote=R, manifest_file=MANIFEST))
print('   ' + [l for l in out.splitlines() if l.startswith('换入')][0])
ok(rc == 0 and 'RESULT=OK' in out, '同步: RESULT=OK', out)
ok(services == ['token_store', 'evcharge-mitm', 'evcharge-redirect'], '同步: 三个服务都要重启')
ok(all(content(rel) == open(os.path.join(ROOT, 'server', rel), 'rb').read() for rel, _, _ in entries), '同步: 每个入库文件的内容和仓库里的一样')
ok(all(meta(rel) == ('755 0:0' if rel.endswith('.sh') else '644 0:0') for rel, _, _ in entries), '同步: 属主都是 root:root, 脚本 755 其余 644')
ok(content('notify.json') == b'{}' and meta('notify.json') == '600 0:0' and os.path.exists(R + '/stray.txt')
   and os.path.exists(R + '/token_store.py.bak-20261123-000000'), '同步: 服务器上才有的文件和它们原来的权限都没有动')
ok(not os.path.exists(R + '/_sync'), '同步: 暂存目录已清掉')
ok(content('backup/%s/files/token_store.py' % NAME) == OLD, '同步: 被替换的旧文件备份在 backup/%s/files/' % NAME)
ok(open(os.path.join(B, 'added')).read().count('\n') == len(entries) - 1 and open(os.path.join(B, 'replaced')).read() == 'token_store.py\n',
   '同步: 记下了 1 个替换、%d 个新增' % (len(entries) - 1))
ok(meta('backup/%s/rollback.sh' % NAME) == '700 0:0', '同步: 回滚脚本已写好, 权限 700')
calls = open(LOG).read()
ok(calls.count('systemctl daemon-reload') == 1 and all('systemctl restart %s' % x in calls for x in services), '同步: 调用了 daemon-reload 和三个 restart')
ok(not os.path.exists(MANIFEST), '同步: 临时清单文件已删掉')

# ---------- 3. 事后回滚 ----------
rc, out = run(open(os.path.join(B, 'rollback.sh'), encoding='utf-8').read())
ok(rc == 0 and '已回滚' in out, '回滚: 脚本正常结束', out)
ok(content('token_store.py') == OLD, '回滚: 被替换的文件恢复成旧内容')
ok(not any(os.path.exists(os.path.join(R, rel)) for rel, _, _ in entries if rel != 'token_store.py'), '回滚: 新加的文件都删掉了')
ok(os.path.exists(R + '/stray.txt') and os.path.exists(R + '/notify.json') and os.path.exists(R + '/app/release.json'), '回滚: 服务器上才有的文件原样不动')
ok(not any(os.listdir(os.path.join(R, 'systemd'))) if os.path.isdir(os.path.join(R, 'systemd')) else True, '回滚: systemd/ 子目录里没有文件剩下')

# ---------- 4. 令牌服务重启后不健康 ----------
reset(healthy=False)
stage(changed)
rc, out = run(s.run_script(NAME, entries, {rel: 'U' for rel in changed}, services, True, remote=R, manifest_file=MANIFEST))
ok(rc != 0 and 'RESULT=ROLLED_BACK (令牌服务重启之后不健康' in out, '不健康: RESULT=ROLLED_BACK, 原因是令牌服务不健康', out)
ok(content('token_store.py') == OLD and not os.path.exists(os.path.join(R, 'access_key.py')), '不健康: 文件已经恢复成同步之前的样子')

# ---------- 5. 代理服务的检查不过 ----------
for flag, why in (('bad_listen', '8080 的监听不对'), ('traceback', '代理服务的日志里有 Traceback')):
    reset()
    open(os.path.join(W, flag), 'w').close()
    stage(changed)
    rc, out = run(s.run_script(NAME, entries, {rel: 'U' for rel in changed}, services, True, remote=R, manifest_file=MANIFEST))
    ok(rc != 0, '不健康(%s): 退出码不是 0' % why, out)
    ok(('RESULT=ROLLED_BACK (' + why) in out, '不健康(%s): 结果是 ROLLED_BACK, 原因写对了' % why, out)     # 原因后面还有括号里的说明
    ok(content('token_store.py') == OLD and not os.path.exists(os.path.join(R, 'access_key.py')), '不健康(%s): 文件已经恢复成同步之前的样子' % why)

# ---------- 6. 上传的文件和清单对不上 ----------
reset()
stage(changed, corrupt='capture.py')
rc, out = run(s.run_script(NAME, entries, {rel: 'U' for rel in changed}, services, True, remote=R, manifest_file=MANIFEST))
ok(rc != 0 and 'STOP: 上传的文件和清单对不上: capture.py' in out, '清单不符: 停下来并说明是哪个文件', out)
ok(content('token_store.py') == OLD and not os.path.exists(os.path.join(B, 'replaced')), '清单不符: 线上的文件没有动, 没有写备份记录')

# ---------- 7. 只改属主或权限 ----------
reset()
sh = 'iptables.sh'
write(os.path.join(R, sh), open(os.path.join(ROOT, 'server', sh), 'rb').read(), 0o644)
os.chown(os.path.join(R, sh), 4321, 4321)            # 一个没有对应用户名的编号: 报告里直接写编号
rc, out = run(s.report_script(entries, remote=R, etc=ETC, manifest_file=MANIFEST))
rows = s.parse_report(out)
ok((sh, '属主 4321:4321, 应当 root:root; 权限 644, 应当 755') in rows.get('SAME', []), '只改属主权限: 报告为内容一样、属主和权限不对')
rc, out = run(s.run_script(NAME, [(sh, SHA[sh], 0o755)], {sh: 'M'}, s.restart_for([sh]), False, remote=R, manifest_file=MANIFEST))
ok(rc == 0 and 'RESULT=OK' in out and meta(sh) == '755 0:0', '只改属主权限: 改成 root:root 755', out)
rc, out = run(open(os.path.join(B, 'rollback.sh'), encoding='utf-8').read())
ok(meta(sh) == '644 4321:4321', '只改属主权限: 回滚后改回 644 4321:4321')

# ---------- 8. 不在安全窗口 ----------
for title, kw in (('刚换过令牌', dict(age=10)), ('续期服务正在运行', dict(in_window=False))):
    reset(**kw)
    stage(changed)
    rc, out = run(s.run_script(NAME, entries, {rel: 'U' for rel in changed}, services, True, remote=R, manifest_file=MANIFEST), timeout=25)
    ok(rc == 124 and '等安全窗口' in out and '等 15 秒' in out and content('token_store.py') == OLD and not os.path.exists(os.path.join(B, 'replaced')),
       '安全窗口: %s -> 一直在等, 线上的文件没有动' % title, out)

shutil.rmtree(W, ignore_errors=True)
print('\n共 %d 项, 没通过 %d 项' % (n, bad))
sys.exit(1 if bad else 0)
