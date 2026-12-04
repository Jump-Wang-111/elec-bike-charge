#!/usr/bin/env python3
"""演练 tools/migrate_layout.py 的切换、回滚、归档三段。在 WSL 里以 root 运行, 不连服务器、不联网:
把脚本指向临时目录里的"旧目录 /opt/mitm""新目录 /opt/evcharge""单元目录", systemctl 等命令换成假的(fake_cmds.py)。
检查的情境:
  1. 切换成功: secrets.json(内容对、640)、data/ conf/ 原样复制、入库文件换入、单元文件换成链接、备份和回滚脚本都在、
     暂存目录清掉; 旧的 /opt/mitm 和新建的 venv 原样留着
  2. 事后回滚(backup/migrate-*/rollback.sh): 单元文件恢复成普通文件、入库的文件恢复成迁移之前、新加的删掉
  3. 重启后令牌服务不健康: 自动回滚
  4. 条件不满足(/opt/evcharge/secrets.json 已经有了): RESULT=FAILED, 什么都没有改
  5. 切换之后的续期没有成功: RESULT=SWITCHED_RENEW_FAILED, 退出码 2, 没有回滚(单元文件仍是链接)
  6. 归档并删掉旧的(--finalize): 条件满足时归档(0600、条目数对)之后删掉 /opt/mitm、/usr/local/sbin 的副本、各处的 .bak-*;
     新目录里的东西(数据、密钥、venv、单元文件的链接)原样不动
  7. 归档的条件不满足: 迁移之后定时器还没有触发过续期 / 上一次触发的续期没有成功 —— RESULT=FAILED, 什么都没有删
  8. 暂存目录里续期服务的单元文件写错了(启动命令还是旧目录): 切换时发现(systemd 读到的启动命令里没有新目录), 自动回滚
  9. 归档的条件不满足: systemd 读到的续期服务启动命令里没有新目录 / 留下来的脚本里还有写着旧目录的 —— RESULT=FAILED, 什么都没有删
     (8、9 两项是 2026-12-04 加的: 靠定时器拉起的三个服务平时不运行, 没法靠"重启之后是不是健康"看出来它们用的是不是新路径)
不演练的: 重建虚拟环境、在服务器上跑四个自检 —— 这两段要联网装包, 演练用假的 venv、假的 mitmdump 顶替; 它们由
python -I tools/migrate_layout.py --prepare 在服务器上单独执行一遍(不影响服务; 失败时脚本自己清理)。
2026-12-04 第一次迁移就停在了这两段里的一处笔误上(当时它们没有在任何地方真的执行过), 所以有了 --prepare。
verify_capture.py 在演练里是一个只打印一行字的替身(真的那个会去查平台)。
用法(在 Windows 的 Git Bash 里, 项目根目录):
  git ls-files server > <临时文件>
  MSYS_NO_PATHCONV=1 wsl -u root python3 /mnt/<盘>/.../tests/tools/rehearse_migrate.py /mnt/<盘>/.../<项目根目录> <临时文件在 WSL 里的路径>
要以 root 运行: 文件的属主、组要设成 root 和指定的组。
"""
import atexit
import hashlib
import json
import os
import shutil
import stat
import sys
import tarfile
import tempfile
import time

sys.stdout.reconfigure(encoding='utf-8')
ROOT, LIST = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import sync_server as s  # noqa: E402
import migrate_layout as m  # noqa: E402
import fake_cmds  # noqa: E402

if os.geteuid() != 0:
    print('要以 root 运行(文件属主、组的检查只有 root 能通过)')
    sys.exit(2)
NAME = 'migrate-REHEARSAL'
KEY = '0123456789abcdef0123456789abcdef'            # 32 位十六进制的假密钥, 不是真的
OLD_TOKEN = ('# 旧的令牌服务(演练用)\nACCESS_KEY = "%s"   # 写死在文件里\n' % KEY).encode()
W = tempfile.mkdtemp(prefix='evmigrate_rehearsal_')
atexit.register(shutil.rmtree, W, True)      # 中途抛异常而退出时也删掉临时目录(同 rehearse_sync.py)
OLD, R, ETC, SBIN, STUBS = W + '/opt/mitm', W + '/opt/evcharge', W + '/etc/systemd/system', W + '/usr/local/sbin', W + '/bin'
MANIFEST = W + '/manifest.tsv'
n = bad = 0


def ok(cond, name, out=None):
    """out: 脚本的输出; 没通过时把它打印出来"""
    global n, bad
    n += 1
    bad += not cond
    print(('ok %2d %s' if cond else 'FAIL %d %s') % (n, name))
    if not cond and out:
        print(out.rstrip()[-2500:])
    return bool(cond)


def write(path, data, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    os.chmod(path, mode)


def content(path):
    with open(path, 'rb') as f:
        return f.read()


def mode(path):
    return '%o' % stat.S_IMODE(os.lstat(path).st_mode)


# ---------- 清单: 仓库 server/ 的入库文件; 演练里有两处和线上不同 ----------
# verify_capture.py 换成只打印一行字的替身(真的那个会去查平台); 单元文件里的 /opt/evcharge 换成演练用的目录
STAGED = {}
units = []
for rel in open(LIST, encoding='utf-8').read().split('\n'):
    if not rel:
        continue
    rel = rel[len('server/'):]
    if rel == 'verify_capture.py':
        STAGED[rel] = 'print("   (演练: 这里不查平台)")\n'.encode('utf-8')
    elif rel.startswith('systemd/'):
        STAGED[rel] = content(os.path.join(ROOT, 'server', rel)).replace(b'/opt/evcharge', R.encode())
    else:
        STAGED[rel] = content(os.path.join(ROOT, 'server', rel))
    if rel.startswith('systemd/'):
        units.append(rel[len('systemd/'):])
entries = [(rel, hashlib.sha256(data).hexdigest(), s.mode_of(rel)) for rel, data in sorted(STAGED.items())]
OLD_UNIT = lambda u: ('[Service]\nExecStart=/usr/bin/python3 %s/%s\n' % (OLD, u)).encode()   # noqa: E731


def prepare(age=300, healthy=True, renew_fail=False, staged=None):
    """摆成迁移之前(第 1 步已经做完)的服务器。staged: 暂存目录里的文件(默认是 STAGED; 造错误情境时换一份)"""
    staged = STAGED if staged is None else staged
    for d in (W + '/opt', ETC, SBIN):
        shutil.rmtree(d, ignore_errors=True)
    for f in ('healthy', 'bad_listen', 'traceback', 'renew_running', 'renew_fail', 'last_trigger'):
        if os.path.exists(os.path.join(W, f)):
            os.remove(os.path.join(W, f))
    if healthy:
        open(os.path.join(W, 'healthy'), 'w').close()
    if renew_fail:
        open(os.path.join(W, 'renew_fail'), 'w').close()
    # 旧目录: 抓令牌的脚本、数据、证书、虚拟环境、旧脚本
    write(OLD + '/data/last_token.json', json.dumps({'ts': int((time.time() - age) * 1000), 'openId': 'o', 'authorization': 'a'}).encode())
    write(OLD + '/data/devices.json', b'{"devices": []}')
    write(OLD + '/data/last_token.lock', b'')
    write(OLD + '/conf/mitmproxy-ca.pem', b'FAKE CA')
    write(OLD + '/capture.py', b'# old capture\n')
    write(OLD + '/patch_token_store.py', b'# old patch\n')
    write(OLD + '/venv/bin/mitmdump', b'#!/bin/bash\necho FAKE old mitmdump\n', 0o755)
    # 新目录现在的样子: 令牌服务(密钥写死在文件里)、名单、配置、安装包、旧的备份
    write(R + '/token_store.py', OLD_TOKEN)
    write(R + '/school_piles.json', STAGED['school_piles.json'])
    write(R + '/notify.json', b'{}', 0o600)
    write(R + '/platform.json', b'{}')
    write(R + '/fixes.json', b'{}')
    write(R + '/token_store.py.bak-20261123-000000', b'# older token_store')
    write(R + '/app/release.json', b'{}')
    write(R + '/piles/incoming/.keep', b'')
    # 第 1 步建好的虚拟环境和上传的暂存文件
    write(R + '/venv/bin/mitmdump', b'#!/bin/bash\necho FAKE new mitmdump\n', 0o755)
    for rel, data in staged.items():
        write(R + '/_migrate/files/' + rel, data)
    # 单元文件: 普通文件; 外加两个副本和两个旧备份
    for u in units:
        write(ETC + '/' + u, OLD_UNIT(u))
    write(ETC + '/evcharge-mitm.service.bak-20261125-065856', b'[Service]\nExecStart=/opt/mitm/venv/bin/mitmdump\n')
    write(SBIN + '/evcharge-iptables.sh', b'#!/bin/bash\n:', 0o755)
    write(SBIN + '/evcharge-wechat-keepalive.sh', b'#!/bin/bash\n:', 0o755)
    open(os.path.join(W, 'calls.log'), 'w').close()


ENV = fake_cmds.install(STUBS, W, R, ETC)
B = R + '/backup/' + NAME


def run(script, timeout=120):
    return fake_cmds.run(script, ENV, W + '/script.sh', timeout)


def switch(staged=None, **kw):
    """摆成迁移之前的样子, 再运行切换脚本。staged 见 prepare"""
    prepare(staged=staged, **kw)
    ents = entries if staged is None else [(rel, hashlib.sha256(data).hexdigest(), s.mode_of(rel)) for rel, data in sorted(staged.items())]
    return run(m.switch_script(NAME, ents, units, old=OLD, etc=ETC, group='root', remote=R, manifest_file=MANIFEST))


def switch_text():
    return m.switch_script(NAME, entries, units, old=OLD, etc=ETC, group='root', remote=R, manifest_file=MANIFEST)


def units_linked():
    return all(os.path.islink(ETC + '/' + u) and os.path.realpath(ETC + '/' + u) == R + '/systemd/' + u for u in units)


def units_plain():
    return all(not os.path.islink(ETC + '/' + u) and content(ETC + '/' + u) == OLD_UNIT(u) for u in units)


# ---------- 1. 切换成功 ----------
rc, out = switch()
ok(rc == 0 and 'RESULT=OK' in out, '切换: RESULT=OK', out)
ok(json.loads(content(R + '/secrets.json')) == {'token_key': KEY} and mode(R + '/secrets.json') == '640', '切换: secrets.json 的内容对, 权限 640')
ok(KEY not in out, '切换: 输出里没有密钥')
ok(content(R + '/data/last_token.json') == content(OLD + '/data/last_token.json') and content(R + '/conf/mitmproxy-ca.pem') == b'FAKE CA'
   and os.path.exists(R + '/data/last_token.lock'), '切换: data/、conf/ 原样复制过来了')
ok(all(content(R + '/' + rel) == data for rel, data in STAGED.items()), '切换: 入库的文件都换入了, 内容和清单一致')
ok(all(mode(R + '/' + rel) == ('755' if rel.endswith('.sh') else '644') for rel in STAGED), '切换: 脚本 755, 其余 644')
ok(units_linked(), '切换: 11 个单元文件都是指向新目录 systemd/ 的链接')
ok(content(B + '/files/token_store.py') == OLD_TOKEN and content(B + '/etc-systemd/evcharge-mitm.service') == OLD_UNIT('evcharge-mitm.service'),
   '切换: 旧的令牌服务和单元文件都备份了')
ok(mode(B + '/rollback.sh') == '700' and os.path.exists(B + '/switched_at'), '切换: 回滚脚本(700)和切换时间都在')
ok(not os.path.exists(R + '/_migrate') and os.path.exists(OLD + '/capture.py') and os.path.exists(R + '/venv/bin/mitmdump')
   and content(R + '/notify.json') == b'{}' and mode(R + '/notify.json') == '600' and os.path.exists(R + '/app/release.json'),
   '切换: 暂存目录清掉; 旧的 /opt/mitm、新建的 venv、服务器上才有的文件原样不动')
ok(not os.path.exists(MANIFEST), '切换: 临时清单文件已删掉')

# ---------- 2. 事后回滚 ----------
rc, out = run(content(B + '/rollback.sh').decode('utf-8'))
ok(rc == 0 and '已回滚' in out, '回滚: 脚本正常结束', out)
ok(units_plain(), '回滚: 单元文件恢复成迁移之前的普通文件')
ok(content(R + '/token_store.py') == OLD_TOKEN and not os.path.exists(R + '/access_key.py'), '回滚: 入库的文件恢复成迁移之前, 新加的删掉')
ok(os.path.exists(R + '/secrets.json') and os.path.exists(R + '/data/last_token.json') and os.path.exists(R + '/venv/bin/mitmdump')
   and os.path.exists(OLD + '/capture.py'), '回滚: secrets.json、data、venv 的副本和 /opt/mitm 都留着(说明里写了)')

# ---------- 3. 重启后不健康: 自动回滚 ----------
rc, out = switch(healthy=False)
ok(rc != 0 and 'RESULT=ROLLED_BACK (令牌服务重启之后不健康' in out, '不健康: RESULT=ROLLED_BACK', out)
ok(units_plain() and content(R + '/token_store.py') == OLD_TOKEN and not os.path.exists(R + '/access_key.py'), '不健康: 单元文件和入库的文件都回到了迁移之前')

# ---------- 4. 条件不满足 ----------
prepare()
write(R + '/secrets.json', b'{"token_key": "left-over"}')          # 上一次没有做完留下的
rc, out = run(switch_text())
ok(rc != 0 and 'RESULT=FAILED' in out and 'secrets.json 已经有了' in out, '条件不满足: RESULT=FAILED, 说明是 secrets.json 已经有了', out)
ok(units_plain() and content(R + '/token_store.py') == OLD_TOKEN and content(R + '/secrets.json') == b'{"token_key": "left-over"}'
   and not os.path.exists(R + '/data'), '条件不满足: 什么都没有改')

# ---------- 5. 切换之后的续期没有成功 ----------
rc, out = switch(renew_fail=True)
ok(rc == 2 and 'RESULT=SWITCHED_RENEW_FAILED' in out, '续期失败: RESULT=SWITCHED_RENEW_FAILED, 退出码 2', out)
ok(units_linked() and content(R + '/token_store.py') == STAGED['token_store.py'], '续期失败: 没有回滚, 还是新的布局')

# ---------- 6. 归档并删掉旧的 ----------
rc, out = switch()
ok(rc == 0 and 'RESULT=OK' in out, '归档前再切换一次: RESULT=OK', out)
now = int(time.time())
write(B + '/switched_at', ('%d\n' % (now - 3600)).encode())
open(os.path.join(W, 'last_trigger'), 'w').write(str(now - 1800))
before = sum(len(fs) for _, _, fs in os.walk(OLD)) + 2 + 1 + 1          # 旧目录里的文件数 + sbin 的两个 + 单元备份一个 + 新目录里的旧备份一个
rc, out = run(m.finalize_script(units, old=OLD, etc=ETC, sbin=SBIN, remote=R))
ok(rc == 0 and 'RESULT=OK' in out, '归档: RESULT=OK', out)
archives = [x for x in os.listdir(R + '/backup') if x.startswith('before-migrate-') and x.endswith('.tar.gz')]
ok(len(archives) == 1 and mode(R + '/backup/' + archives[0]) == '600', '归档: 生成了一个归档, 权限 600')
with tarfile.open(R + '/backup/' + archives[0]) as t:
    names = t.getnames()
    n_files = sum(1 for x in t.getmembers() if x.isfile())
ok(n_files == before, '归档: 里面的文件数 %d 和磁盘上原来的 %d 一样' % (n_files, before))
ok(all(any(nm.endswith('/opt/mitm/' + tail) for nm in names) for tail in ('capture.py', 'data/last_token.json', 'conf/mitmproxy-ca.pem'))
   and any(nm.endswith('/evcharge-iptables.sh') for nm in names), '归档: 旧目录里的文件和 sbin 的副本都在里面')
ok(not os.path.exists(OLD) and not os.path.exists(SBIN + '/evcharge-iptables.sh') and not os.path.exists(SBIN + '/evcharge-wechat-keepalive.sh')
   and not os.path.exists(ETC + '/evcharge-mitm.service.bak-20261125-065856') and not os.path.exists(R + '/token_store.py.bak-20261123-000000'),
   '归档: /opt/mitm、sbin 的副本、各处的 .bak-* 都删掉了')
ok(os.path.isdir(SBIN) and os.path.isdir(ETC) and os.path.exists(R + '/secrets.json') and os.path.exists(R + '/data/devices.json')
   and os.path.exists(R + '/venv/bin/mitmdump') and units_linked() and os.path.exists(B + '/rollback.sh'),
   '归档: 新目录里的东西(密钥、数据、venv)、单元文件的链接、迁移的备份目录都原样不动')

# ---------- 7. 归档的条件不满足 ----------
for title, trigger_age, fail in (('定时器还没有触发过续期', 7200, False), ('那一轮续期没有换到令牌', 1800, True)):
    rc, out = switch(renew_fail=fail)
    write(B + '/switched_at', ('%d\n' % (now - 3600)).encode())
    open(os.path.join(W, 'last_trigger'), 'w').write(str(now - trigger_age))
    rc, out = run(m.finalize_script(units, old=OLD, etc=ETC, sbin=SBIN, remote=R))
    ok(rc != 0 and 'RESULT=FAILED' in out and title in out, '归档的条件不满足(%s): RESULT=FAILED, 原因写对了' % title, out)
    ok(os.path.exists(OLD + '/capture.py') and not [x for x in os.listdir(R + '/backup') if x.endswith('.tar.gz')], '归档的条件不满足(%s): 什么都没有删, 没有归档' % title)

# ---------- 8. 暂存目录里续期服务的单元文件写错了(启动命令还是旧目录): 切换时发现, 自动回滚 ----------
BAD = dict(STAGED)
BAD['systemd/evcharge-renew.service'] = STAGED['systemd/evcharge-renew.service'].replace(R.encode(), OLD.encode())
assert BAD['systemd/evcharge-renew.service'] != STAGED['systemd/evcharge-renew.service']
rc, out = switch(BAD)
ok(rc != 0 and 'RESULT=ROLLED_BACK (systemd 读到的 evcharge-renew 的启动命令里没有' in out,
   '续期服务的单元文件写错: 切换时发现(systemd 读到的启动命令里没有新目录), RESULT=ROLLED_BACK', out)
ok(units_plain() and content(R + '/token_store.py') == OLD_TOKEN and not os.path.exists(R + '/access_key.py'),
   '续期服务的单元文件写错: 已回滚到迁移之前')


def switched_and_renewed():
    """切换成功, 再把时间摆成"迁移之后定时器已经触发过一次成功的续期"(归档的条件都满足)"""
    rc, out = switch()
    now = int(time.time())
    write(B + '/switched_at', ('%d\n' % (now - 3600)).encode())
    open(os.path.join(W, 'last_trigger'), 'w').write(str(now - 1800))
    return rc, out


# ---------- 9. 归档的条件不满足: systemd 读到的启动命令还是旧目录 / 留下来的脚本里写着旧目录 ----------
switched_and_renewed()
write(R + '/systemd/evcharge-renew.service', OLD_UNIT('evcharge-renew.py'))       # 链接指向的文件被换成了写着旧目录的
rc, out = run(m.finalize_script(units, old=OLD, etc=ETC, sbin=SBIN, remote=R))
ok(rc != 0 and 'RESULT=FAILED systemd 读到的 evcharge-renew 的启动命令里没有' in out, '归档的条件不满足(续期服务的启动命令还是旧目录): RESULT=FAILED', out)
ok(os.path.exists(OLD + '/capture.py') and not [x for x in os.listdir(R + '/backup') if x.endswith('.tar.gz')],
   '归档的条件不满足(续期服务的启动命令还是旧目录): 什么都没有删, 没有归档')

switched_and_renewed()
write(R + '/leftover.sh', ('#!/bin/bash\n# 还引用旧目录: %s/renew.py\n' % OLD).encode())          # 自检以外的、留下来的脚本
write(R + '/selftest_x.py', ('# 自检里可以提到旧目录: %s\n' % OLD).encode())                     # 自检不拦(有一项检查专门断言源码里没有它)
write(R + '/README.md', ('# 说明里可以提到旧目录: %s\n' % OLD).encode())
rc, out = run(m.finalize_script(units, old=OLD, etc=ETC, sbin=SBIN, remote=R))
ok(rc != 0 and 'RESULT=FAILED' in out and '还写着旧目录' in out and 'leftover.sh' in out and 'selftest_x.py' not in out and 'README.md' not in out,
   '归档的条件不满足(留下来的脚本里写着旧目录): RESULT=FAILED, 点名的是 leftover.sh(自检和说明不算)', out)
ok(os.path.exists(OLD + '/capture.py') and not [x for x in os.listdir(R + '/backup') if x.endswith('.tar.gz')],
   '归档的条件不满足(留下来的脚本里写着旧目录): 什么都没有删, 没有归档')

shutil.rmtree(W, ignore_errors=True)
print('\n共 %d 项, 没通过 %d 项' % (n, bad))
sys.exit(1 if bad else 0)
