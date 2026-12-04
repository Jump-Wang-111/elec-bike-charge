#!/usr/bin/env python3
"""把仓库里 server/ 目录下入库的文件同步到服务器的 /opt/evcharge/。两边的目录一一对应: 仓库 server/ 下的相对路径就是服务器上的相对路径。

不带参数只核对, 不做任何修改:
  本机:   server/ 里有没有没提交的改动(有就停: 只部署提交过的文件); 给每个入库的文件算 SHA-256
  服务器: 这些文件在 /opt/evcharge/ 下是不是一样 —— 一样 / 内容不同 / 没有 / 属主或权限不对;
          systemd/ 里的单元文件是不是从 /etc/systemd/system/ 链接过来的; 服务器上多出来的文件(只列出来, 不删)
--run 才执行(在两次换令牌之间的"安全窗口"里换文件, 最多等 15 分钟):
  1. 内容不同和没有的文件先上传到 /opt/evcharge/_sync/<时间>/, 服务器上先核对上传后的 SHA-256
  2. 被替换的文件备份到 /opt/evcharge/backup/sync-<时间>/; 按 root:root、脚本 755、其余 644 换入
  3. systemd/ 里的单元文件变了就 systemctl daemon-reload
  4. 换入的文件涉及正在运行的服务时重启它(见 RESTART), 重启后做健康检查; 不通过就用备份回滚、重启、再检查
  5. 打印回滚命令(服务器上的 backup/sync-<时间>/rollback.sh)
不上传、不改动: 服务器上才有的东西(secrets.json、notify.json、platform.json、数据、证书、虚拟环境、安装包、备份)。
服务器上的脚本都是这里生成出来的(下面几个函数), 目的目录、清单文件的路径是生成时填进去的参数:
线上用 REMOTE(/opt/evcharge); tests/tools/rehearse_sync.py 用别的目录和假的 systemctl 等命令, 在 WSL 里演练同样的脚本。
用法(在项目根目录):  python -I tools/sync_server.py           只核对
                     python -I tools/sync_server.py --run     执行
退出码: 0 一致(或同步成功); 1 服务器上有不一致(只核对时), 或执行失败; 2 本机的条件不满足, 或用法不对
"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)                     # -I 模式下脚本所在的目录不在 sys.path 里; migrate_layout.py 从这里导入下面的函数
sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)      # 输出重定向到文件时也一行一行地写: 等安全窗口要十几分钟, 中途要看进度

REMOTE = '/opt/evcharge'                     # 服务器上的目录, 对应仓库的 server/
ETC_SYSTEMD = '/etc/systemd/system'
MANIFEST_FILE = '/tmp/evcharge_sync_manifest.tsv'
# 改了这些文件, 正在运行的服务要重启才用得上。其余的脚本由定时器每次重新运行, 换了文件下一次运行就是新的
RESTART = {
    'token_store': ('token_store.py', 'access_key.py', 'piles_rules.py', 'platform_addr.py', 'systemd/token_store.service'),
    'evcharge-mitm': ('capture.py', 'push_token.py', 'platform_addr.py', 'access_key.py', 'systemd/evcharge-mitm.service'),
    'evcharge-redirect': ('iptables.sh', 'systemd/evcharge-redirect.service'),
}
# 改了这两个单元文件时只提示、不自动重启: 重启会打断服务器上的微信
NO_RESTART_UNITS = ('systemd/evcharge-wechat.service', 'systemd/evcharge-xvfb.service')
# 服务器上才有的东西: 不入库, 同步时不上传、不改动, 列"多出来的文件"时也不算
SERVER_ONLY_FILES = {'secrets.json', 'notify.json', 'platform.json', 'token.json', 'fixes.json', 'fixes.lock'}
SERVER_ONLY_DIRS = {'data', 'app', 'piles', 'conf', 'venv', 'backup', '_sync', '_migrate', '__pycache__'}
SERVICES = ('token_store', 'evcharge-mitm', 'evcharge-redirect', 'evcharge-wechat', 'evcharge-xvfb', 'evcharge-renew.timer',
            'evcharge-devices.timer', 'evcharge-wechat-keepalive.timer')


class Stop(Exception):
    """条件不满足, 停下"""


def vps(*args, check=True):
    """经 tools/vps.py 在服务器上执行。返回 (退出码, 输出); check=True 时退出码不是 0 就抛 Stop"""
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'vps.py'), *args], capture_output=True, cwd=ROOT)
    out = r.stdout.decode('utf-8', 'replace') + r.stderr.decode('utf-8', 'replace')
    if check and r.returncode != 0:
        raise Stop('tools/vps.py %s 失败(退出码 %d):\n%s' % (args[0], r.returncode, out[-3000:]))
    return r.returncode, out


def sh(name, body, *args):
    """把 body 作为脚本上传到服务器用 bash 执行(自动去掉 Windows 换行符), 参数原样传给脚本。返回 (退出码, 输出)"""
    with tempfile.NamedTemporaryFile('w', suffix='.sh', prefix=name + '_', encoding='utf-8', newline='\n', delete=False) as f:
        f.write(body)
    try:
        return vps('sh', f.name, *args, check=False)
    finally:
        os.unlink(f.name)


def mode_of(rel):
    return 0o755 if rel.endswith('.sh') else 0o644


def manifest():
    """server/ 下入库的文件: [(仓库 server/ 下的相对路径, SHA-256, 权限)]。server/ 里有没提交的改动时抛 Stop"""
    files = subprocess.run(['git', 'ls-files', '-z', '--', 'server'], capture_output=True, cwd=ROOT, check=True).stdout
    entries = []
    for path in sorted(p for p in files.decode('utf-8').split('\0') if p):
        rel = path[len('server/'):]
        with open(os.path.join(ROOT, path), 'rb') as f:
            data = f.read()
        if b'\r\n' in data:
            raise Stop('%s 里有 Windows 换行符(CRLF)。服务器上的脚本和单元文件必须是 LF; 检查 .gitattributes 和这个文件' % path)
        entries.append((rel, hashlib.sha256(data).hexdigest(), mode_of(rel)))
    return entries


def git_state():
    """(现在的提交, server/ 里有没有没提交的改动, git status --porcelain 的输出)"""
    head = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True, cwd=ROOT, check=True).stdout.decode().strip()
    st = subprocess.run(['git', 'status', '--porcelain', '--', 'server'], capture_output=True, cwd=ROOT, check=True).stdout.decode('utf-8')
    return head, bool(st.strip()), st


def fill(script, values):
    """把脚本里的 @名字@ 换成值; 换完还剩 @大写字母@ 就说明漏了"""
    for k, v in values.items():
        script = script.replace('@%s@' % k, v)
    left = re.findall(r'@[A-Z_]+@', script)
    if left:
        raise AssertionError('脚本里还有没替换的占位: %s' % sorted(set(left)))
    return script


def manifest_block(entries, actions, manifest_file):
    """脚本里的一段: 把清单写进一个临时文件。清单每行 "相对路径<TAB>SHA-256<TAB>权限(8 进制)[<TAB>动作]"
    (先用 bash 写进文件、再让 python 读: 两个 heredoc 不能嵌套着都用)"""
    out = []
    for rel, sha, mode in entries:
        line = '%s\t%s\t%o' % (rel, sha, mode)
        if actions is not None:
            line += '\t' + actions[rel]
        out.append(line)
    return "cat > %s <<'MAN'\n%s\nMAN\n" % (manifest_file, '\n'.join(out))


# ---------- 服务器上的脚本, 都是由下面几段拼出来的 ----------
# 读密钥、安全窗口、健康检查、重启并检查。和以前的部署脚本(deploy_fixes.sh 等)里的定义相同。
# 用到它的脚本先定义 R(服务器上的目录); 重启之前 SVC 里写上要重启的服务; fail "原因" 由调用方定义
PRELUDE = r"""K=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["token_key"])' "$R/secrets.json" 2>/dev/null)
STATE=$R/data/last_token.json
age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$STATE'))['ts']/1000))" 2>/dev/null || echo -1; }
# 令牌服务能用 = 能应答 ping, 且令牌接口返回 ok
healthy() {
  curl -sf --max-time 3 http://127.0.0.1:8734/ping >/dev/null 2>&1 \
    && curl -sf --max-time 3 "http://127.0.0.1:8734/token?key=$K" 2>/dev/null | grep -q '"ok": true'
}
# 安全窗口: 续期服务、位置表拉取都没在运行, 上一次换令牌在 60~780 秒之间。
# 重启会让令牌服务中断约 1 秒, 正好这时推送新令牌会失败, 仓库里就留着一个已经作废的旧令牌(要等下一次续期才换过来)
in_window() {
  [ "$(systemctl is-active evcharge-renew)" != "active" ] && [ "$(systemctl is-active evcharge-devices)" != "active" ] \
    && [ "$(age)" -ge 60 ] && [ "$(age)" -le 780 ]
}
wait_window() {
  local n=0
  echo "== 等安全窗口(最多 15 分钟)"
  until in_window; do
    n=$((n+1)); [ $n -ge 60 ] && { echo "STOP: 15 分钟内没有等到安全窗口, 线上的文件没有动"; return 1; }
    echo "   $(date -u +%T) 上次换令牌 $(age) 秒前, renew=$(systemctl is-active evcharge-renew) devices=$(systemctl is-active evcharge-devices); 等 15 秒"
    sleep 15
  done
  echo "   $(date -u +%T) 进入安全窗口, 上次换令牌 $(age) 秒前"
}
# 重启 SVC 里的服务并检查。不通过时调用 fail "原因"(fail 由调用方定义: 同步脚本里是回滚, 回滚脚本里是报告)
restart_and_check() {
  local T0 i L
  [ -n "$K" ] || fail "读不到 $R/secrets.json 里的 token_key"
  T0=$(date '+%Y-%m-%d %H:%M:%S')      # 服务器自己的时间: journalctl --since 按它解释
  case " $SVC " in *" token_store "*)
    systemctl restart token_store
    for i in $(seq 1 30); do sleep 0.5; if healthy; then break; fi; done
    healthy || fail "令牌服务重启之后不健康(ping 或令牌接口没有正常应答)"
    ;;
  esac
  case " $SVC " in *" evcharge-mitm "*)
    systemctl restart evcharge-mitm; sleep 4
    [ "$(systemctl is-active evcharge-mitm)" = active ] || fail "代理服务没有处在运行状态"
    L=$(ss -ltn | grep ':8080')
    [ "$(printf '%s\n' "$L" | grep -c .)" = 1 ] && printf '%s\n' "$L" | grep -q '127\.0\.0\.1:8080' \
      || fail "8080 的监听不对(应当只有 127.0.0.1:8080): $L"
    [ "$(journalctl -u evcharge-mitm --since "$T0" --no-pager -o cat | grep -c Traceback)" = 0 ] || fail "代理服务的日志里有 Traceback"
    ;;
  esac
  case " $SVC " in *" evcharge-redirect "*)
    systemctl restart evcharge-redirect
    [ "$(systemctl is-active evcharge-redirect)" = active ] || fail "重定向服务没有处在运行状态"
    iptables -S OUTPUT | grep -- '--comment evcharge-mitm' | grep -q -- '--dport 8080.*REJECT' || fail "禁止连 8080 的规则不在"
    [ "$(iptables -t nat -S OUTPUT | grep -c -- '--comment evcharge-mitm')" -ge 1 ] || fail "重定向规则不在"
    ;;
  esac
  case " $SVC " in *" token_store "*)
    [ "$(journalctl -u token_store --since "$T0" --no-pager -o cat | grep -c Traceback)" = 0 ] || fail "令牌服务的日志里有 Traceback"
    [ "$(journalctl -u token_store --since "$T0" --no-pager -o cat | grep -c -F -- "$K")" = 0 ] || fail "令牌服务的日志里出现了密钥"
    ;;
  esac
  echo "   $(date -u +%T) 重启并检查通过: $SVC"
}
"""


def report_script(entries, remote=REMOTE, etc=ETC_SYSTEMD, manifest_file=MANIFEST_FILE):
    """只读: 核对服务器上 remote 目录里的文件和清单是否一致"""
    return fill(r"""#!/bin/bash
# 由 tools/sync_server.py 生成。只读: 核对 @REMOTE@ 和仓库里 server/ 的入库文件是否一致, 不改任何东西
set -u
R=@REMOTE_QUOTED@
@MANIFEST@
trap 'rm -f @MANIFEST_FILE@' EXIT
age() { python3 -c "import json,time; print(int(time.time()-json.load(open('$R/data/last_token.json'))['ts']/1000))" 2>/dev/null || echo 读不到; }
python3 - <<'PY' || exit 1
import grp, hashlib, os, pwd, stat
R = '@REMOTE@'
ETC = '@ETC@'
MAN = [l.split('\t') for l in open('@MANIFEST_FILE@', encoding='utf-8').read().splitlines() if l]
ONLY_FILES = @ONLY_FILES@
ONLY_DIRS = @ONLY_DIRS@


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def server_only(rel):
    # 名单里的文件; data/、app/ 这些目录下的东西; 名字里带 .bak- 的旧备份; 结尾是 .lock、.tmp 的; python 的字节码缓存
    return (rel in ONLY_FILES or rel.split('/')[0] in ONLY_DIRS or '.bak-' in rel or rel.endswith(('.lock', '.tmp'))
            or '/__pycache__/' in rel)


for rel, want, mode in MAN:
    mode = int(mode, 8)
    p = os.path.join(R, rel)
    if os.path.islink(p):
        print('LINK\t%s\t是链接 -> %s' % (rel, os.readlink(p)))
        continue
    if not os.path.lexists(p):
        print('MISSING\t%s\t' % rel)
        continue
    if not os.path.isfile(p):
        print('NOTFILE\t%s\t不是普通文件' % rel)
        continue
    st = os.lstat(p)
    note = []
    if (st.st_uid, st.st_gid) != (0, 0):
        try:
            own = '%s:%s' % (pwd.getpwuid(st.st_uid).pw_name, grp.getgrgid(st.st_gid).gr_name)
        except KeyError:
            own = '%d:%d' % (st.st_uid, st.st_gid)      # 没有对应用户名、组名的(比如容器里建的文件)就写编号
        note.append('属主 %s, 应当 root:root' % own)
    if stat.S_IMODE(st.st_mode) != mode:
        note.append('权限 %o, 应当 %o' % (stat.S_IMODE(st.st_mode), mode))
    print('%s\t%s\t%s' % ('SAME' if sha(p) == want else 'DIFF', rel, '; '.join(note)))
# 服务器上多出来的文件: 不在清单里, 也不属于"服务器上才有的东西"
known = set(r[0] for r in MAN)
extra = []
for dp, dns, fns in os.walk(R):
    dns[:] = [d for d in dns if os.path.relpath(os.path.join(dp, d), R).replace(os.sep, '/') not in ONLY_DIRS]
    for n in fns + [d for d in dns if os.path.islink(os.path.join(dp, d))]:
        rel = os.path.relpath(os.path.join(dp, n), R).replace(os.sep, '/')
        if rel not in known and not server_only(rel):
            extra.append(rel)
for rel in sorted(extra):
    print('EXTRA\t%s\t' % rel)
# 单元文件: @ETC@/<名字> 应当是链接, 指向 <服务器目录>/systemd/<名字>
for rel, _, _ in MAN:
    if rel.startswith('systemd/'):
        etc = os.path.join(ETC, rel[len('systemd/'):])
        ok = os.path.islink(etc) and os.path.realpath(etc) == os.path.join(R, rel)
        state = ('已链接' if ok else '是链接, 但指向别处' if os.path.islink(etc)
                 else '不是链接' if os.path.lexists(etc) else '单元目录里没有')
        print('UNITLINK\t%s\t%s' % (rel, state))
PY
echo "-- 服务(上次换令牌 $(age) 秒前):"
for u in @SERVICES@; do printf '   %-28s %s\n' "$u" "$(systemctl is-active $u)"; done
""", {'REMOTE': remote, 'REMOTE_QUOTED': "'" + remote.replace("'", "'\\''") + "'", 'ETC': etc,
       'MANIFEST': manifest_block(entries, None, manifest_file), 'MANIFEST_FILE': manifest_file,
       'ONLY_FILES': repr(sorted(SERVER_ONLY_FILES)), 'ONLY_DIRS': repr(sorted(SERVER_ONLY_DIRS)), 'SERVICES': ' '.join(SERVICES)})


def parse_report(out):
    """服务器脚本的输出 -> {状态: [(相对路径, 说明)]}"""
    rows = {}
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) == 3 and parts[0] in ('SAME', 'DIFF', 'MISSING', 'LINK', 'NOTFILE', 'EXTRA', 'UNITLINK'):
            rows.setdefault(parts[0], []).append((parts[1], parts[2]))
    return rows


def upload(entries, remote_dir):
    """把 entries 上传到服务器的 remote_dir 下(保持相对路径里的子目录)"""
    dirs = sorted({os.path.dirname(rel) for rel, _, _ in entries})
    vps('run', 'mkdir -p ' + ' '.join('%s/%s' % (remote_dir, d) for d in dirs))
    for d in dirs:
        sel = [e[0] for e in entries if os.path.dirname(e[0]) == d]
        rc, out = vps('mput', '%s/%s' % (remote_dir, d), *[os.path.join(ROOT, 'server', rel) for rel in sel], check=False)
        print(out.rstrip())
        if rc != 0:
            raise Stop('上传失败')


# 换入的 python 部分: 动作 U = 上传的文件换入(先核对校验值), 动作 M = 内容一样、只改属主或权限
INSTALL_PY = r"""python3 - <<'PY'
import hashlib, os, shutil, stat, sys
R = '@REMOTE@'
S = R + '/@STAGING@'
B = R + '/backup/@NAME@'


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


MAN = [l.split('\t') for l in open('@MANIFEST_FILE@', encoding='utf-8').read().splitlines() if l]
# 先核对所有要换入的文件都在、校验值都和清单一致; 任何一个不对就停, 这时还没有动线上的文件
for rel, want, mode, act in MAN:
    if act == 'U' and sha(os.path.join(S, rel)) != want:
        print('STOP: 上传的文件和清单对不上:', rel)
        sys.exit(3)              # 3 = 线上的文件还没有动; 别的退出码 = 换到一半出了错
os.makedirs(os.path.join(B, 'files'), exist_ok=True)
n_rep = n_add = n_meta = 0
for rel, want, mode, act in MAN:
    p = os.path.join(R, rel)
    mode = int(mode, 8)
    if act == 'U':
        if os.path.lexists(p):
            bk = os.path.join(B, 'files', rel)
            os.makedirs(os.path.dirname(bk), exist_ok=True)
            shutil.copy2(p, bk, follow_symlinks=False)            # 备份: 连同属主、权限、时间
            with open(os.path.join(B, 'replaced'), 'a', encoding='utf-8') as f:
                f.write(rel + '\n')
            n_rep += 1
            print('替换', rel)
        else:
            with open(os.path.join(B, 'added'), 'a', encoding='utf-8') as f:
                f.write(rel + '\n')
            n_add += 1
            print('新增', rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + '.sync-new'                                    # 先复制到同一个目录里的临时文件, 定好属主权限, 再一步换过去
        shutil.copyfile(os.path.join(S, rel), tmp)
        os.chown(tmp, 0, 0)
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    else:
        st = os.lstat(p)
        with open(os.path.join(B, 'meta'), 'a', encoding='utf-8') as f:
            f.write('%s\t%o\t%d\t%d\n' % (rel, stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid))
        os.chown(p, 0, 0)
        os.chmod(p, mode)
        n_meta += 1
        print('改属主权限', rel)
if os.path.isdir(os.path.dirname(S)):                                # 这一次的暂存目录(有上传的文件时才有)
    shutil.rmtree(os.path.dirname(S))
    sync_dir = os.path.dirname(os.path.dirname(S))
    if not os.listdir(sync_dir):                                    # _sync/ 空了就一并删掉
        os.rmdir(sync_dir)
print('换入 %d 个(替换 %d, 新增 %d), 只改属主权限 %d 个; 备份在 %s' % (n_rep + n_add, n_rep, n_add, n_meta, B))
PY
rc=$?
[ "$rc" = 0 ] || [ "$rc" = 3 ] || fail "换入文件时出错(python 退出码 $rc, 见上面的输出)"
[ "$rc" = 0 ] || { echo "RESULT=FAILED 上传的文件和清单对不上, 线上的文件没有动"; exit 1; }
"""

# 恢复的 python 部分: 恢复被替换的、删掉新加的、属主权限改回去
RESTORE_PY = r"""python3 - <<'PY' || exit 1
import os, shutil
R = '@REMOTE@'
B = os.path.join(R, 'backup', '@NAME@')


def lines(name):
    p = os.path.join(B, name)
    return open(p, encoding='utf-8').read().split('\n') if os.path.exists(p) else []


for rel in filter(None, lines('replaced')):
    # 以 root 运行, 重新写出的是新文件、属于 root; 被替换的文件本来都是 root:root。权限和时间照备份里的
    shutil.copy2(os.path.join(B, 'files', rel), os.path.join(R, rel))
    print('恢复', rel)
for rel in filter(None, lines('added')):
    os.remove(os.path.join(R, rel))
    print('删除', rel)
for l in filter(None, lines('meta')):
    rel, mode, uid, gid = l.split('\t')
    p = os.path.join(R, rel)
    os.chown(p, int(uid), int(gid))
    os.chmod(p, int(mode, 8))
    print('改回属主权限', rel)
PY
systemctl daemon-reload
"""


def rollback_script(name, services, remote=REMOTE):
    """服务器上的 backup/<name>/rollback.sh: 恢复这一次之前的文件, 再重启这一次重启过的服务(自己等安全窗口)"""
    return fill(r"""#!/bin/bash
# 回滚 @NAME@ 这一次的改动(由 tools/sync_server.py 生成): 把被替换的文件恢复成备份、删掉这一次新加的文件、属主权限改回去,
# 再重启这一次重启过的服务(@WHAT@)。挑两次换令牌之间运行, 脚本自己会等。
# 之后要是又同步过, 这条命令会把那一次的改动一起退掉。
set -u
R=@REMOTE_QUOTED@
fail() { echo "!! 回滚之后仍然不正常: $1"; exit 1; }
@PRELUDE@
SVC="@SERVICES@"
# 先恢复文件(不等安全窗口: 让线上尽快回到这一次之前的样子), 再等安全窗口重启
@RESTORE_PY@
[ -n "$SVC" ] || { echo "已回滚(文件已经恢复成这一次之前的样子; 这一次没有重启过服务)"; exit 0; }
wait_window || exit 1
restart_and_check
echo "已回滚(文件已经恢复成这一次之前的样子, 服务已重启并检查通过)"
""", {'NAME': name, 'REMOTE_QUOTED': "'" + remote.replace("'", "'\\''") + "'",
       'WHAT': '、'.join(services) if services else '这一次没有重启过服务',
       'RESTORE_PY': fill(RESTORE_PY, {'REMOTE': remote, 'NAME': name}),
       'SERVICES': ' '.join(services), 'PRELUDE': PRELUDE})


def run_script(name, entries, actions, services, units_changed, remote=REMOTE, manifest_file=MANIFEST_FILE):
    """同步 <name>: 先写好回滚脚本 -> 等安全窗口 -> 核对上传的文件 -> 备份 -> 换入 -> daemon-reload -> 重启并检查, 不通过就回滚"""
    return fill(r"""#!/bin/bash
# 由 tools/sync_server.py 生成: 同步 @NAME@。先写好回滚脚本、等到安全窗口, 然后才动线上的文件
set -u
R=@REMOTE_QUOTED@
B=$R/backup/@NAME@
mkdir -p "$B"
cat > "$B/rollback.sh" <<'EOF'
@ROLLBACK@
EOF
chmod 700 "$B/rollback.sh"
@PRELUDE@
SVC="@SERVICES@"
fail() {
  echo "!! $1"
  echo "!! 回滚到这一次同步之前"
  bash "$B/rollback.sh"; echo "RESULT=ROLLED_BACK ($1)"; exit 1
}
wait_window || { echo "RESULT=NOT_CHANGED"; exit 1; }
@MANIFEST@
trap 'rm -f @MANIFEST_FILE@' EXIT
@INSTALL_PY@
@UNITS_RELOAD@
if [ -n "$SVC" ]; then
  restart_and_check
else
  echo "这一次换入的文件不涉及正在运行的服务, 不用重启"
fi
echo "RESULT=OK"
""", {'NAME': name, 'REMOTE_QUOTED': "'" + remote.replace("'", "'\\''") + "'", 'ROLLBACK': rollback_script(name, services, remote),
       'PRELUDE': PRELUDE, 'SERVICES': ' '.join(services),
       'MANIFEST': manifest_block(entries, actions, manifest_file),
       'INSTALL_PY': fill(INSTALL_PY, {'REMOTE': remote, 'STAGING': '_sync/' + name + '/files', 'NAME': name, 'MANIFEST_FILE': manifest_file}),
       'UNITS_RELOAD': 'systemctl daemon-reload\necho "单元文件变了, 已 daemon-reload"\n' if units_changed else '',
       'MANIFEST_FILE': manifest_file})


def restart_for(changed):
    """换了这些文件之后要重启的服务(按 RESTART 里的顺序)"""
    return [s for s in RESTART if set(RESTART[s]) & set(changed)]


def check(entries):
    """在服务器上只核对(不改任何东西), 打印结果。返回 {'changed': 内容不同或没有的文件, 'meta': 内容一样但属主或权限不对的,
    'bad_links': 没有链接好的单元文件, 'extra': 服务器上多出来的文件, 'odd': 是链接或不是普通文件的, 'services': 换入后要重启的服务}"""
    rc, out = sh('sync_report', report_script(entries))
    if rc != 0:
        print(out)
        raise Stop('服务器上的核对脚本没有跑完(退出码 %d)' % rc)
    rows = parse_report(out)
    print('== 服务器 %s(只核对, 没有改动):' % REMOTE)
    res = {
        'units': rows.get('UNITLINK', []),
        'changed': [r for s in ('DIFF', 'MISSING') for r, _ in rows.get(s, [])],
        'meta': [(r, note) for r, note in rows.get('SAME', []) if note],
        'bad_links': [(r, n) for r, n in rows.get('UNITLINK', []) if n != '已链接'],
        'extra': [r for r, _ in rows.get('EXTRA', [])],
        'odd': [(s, r, n) for s in ('LINK', 'NOTFILE') for r, n in rows.get(s, [])],
    }
    print('   一致 %d 个; 内容不同 %d 个; 没有 %d 个; 内容一样但属主或权限不对 %d 个' % (
        len(rows.get('SAME', [])) - len(res['meta']), len(rows.get('DIFF', [])), len(rows.get('MISSING', [])), len(res['meta'])))
    for s, title in (('DIFF', '内容不同'), ('MISSING', '没有')):
        if rows.get(s):
            print('   %s: %s' % (title, ', '.join(r for r, _ in rows[s])))
    if res['meta']:
        print('   属主或权限不对: ' + '; '.join('%s(%s)' % (r, n) for r, n in res['meta']))
    for s, title in (('LINK', '是链接'), ('NOTFILE', '不是普通文件')):
        for r, n in rows.get(s, []):
            print('   !! %s: %s %s' % (title, r, n))
    print('   服务器上多出来的文件(不入库, 也不在"服务器上才有的东西"名单里): '
          + (', '.join(res['extra']) if res['extra'] else '无'))
    print('   单元文件: 共 %d 个, 从 %s 链接到 %s/systemd/ 的 %d 个%s' % (
        len(rows.get('UNITLINK', [])), ETC_SYSTEMD, REMOTE, len(rows.get('UNITLINK', [])) - len(res['bad_links']),
        '; 没有链接好的: ' + ', '.join('%s(%s)' % x for x in res['bad_links']) if res['bad_links'] else ''))
    print(out[out.find('-- 服务'):].rstrip())
    res['services'] = restart_for(res['changed'])
    if res['services']:
        print('== 换入之后要重启的服务: ' + '; '.join(
            '%s(因为 %s)' % (s, ', '.join(c for c in res['changed'] if c in RESTART[s])) for s in res['services']))
    nr = [u for u in NO_RESTART_UNITS if u in res['changed']]
    if nr:
        print('== 这两个单元文件变了, 但不自动重启(会打断服务器上的微信), 需要时自己执行 systemctl restart: '
              + ', '.join(u[len('systemd/'):] for u in nr))
    res['bad'] = bool(res['changed'] or res['meta'] or res['bad_links'] or res['extra'] or res['odd'])
    return res


def main():
    if sys.argv[1:] not in ([], ['--run']):
        print(__doc__)
        sys.exit(2)
    try:
        head, dirty, st = git_state()
        if dirty:
            raise Stop('server/ 里有没提交的改动, 不部署。先提交(或者撤掉):\n' + st)
        entries = manifest()
        print('== 本机: 提交 %s; server/ 下入库的文件 %d 个, 没有未提交的改动' % (head, len(entries)))
        res = check(entries)
        if not res['bad']:
            print('结论: 一致, 没有要做的')
            sys.exit(0)
        if not sys.argv[1:]:
            print('结论: 不一致。只核对了, 没有改动; 加 --run 才同步(单元文件的链接不在这里做, 是迁移脚本做的事)')
            sys.exit(1)
        # --run
        if res['bad_links']:
            raise Stop('服务器还没有迁移到新的目录布局(%d 个单元文件不是指向 %s/systemd/ 的链接), 这时同步会把新文件装进一个还没准备好的目录。'
                       '先运行 python -I tools/migrate_layout.py' % (len(res['bad_links']), REMOTE))
        name = 'sync-' + time.strftime('%Y%m%d-%H%M%S')
        todo = [e for e in entries if e[0] in set(res['changed']) | {r for r, _ in res['meta']}]
        actions = {r: 'U' for r in res['changed']}
        actions.update({r: 'M' for r, _ in res['meta']})
        print('== 上传 %d 个文件到 %s/_sync/%s/files' % (len(res['changed']), REMOTE, name))
        upload([e for e in entries if e[0] in set(res['changed'])], '%s/_sync/%s/files' % (REMOTE, name))
        rc, out = sh('sync_run', run_script(name, todo, actions, res['services'],
                                            any(c.startswith('systemd/') for c in res['changed'])))
        print(out.rstrip())
        rollback_cmd = 'python -I tools/vps.py run "bash %s/backup/%s/rollback.sh"' % (REMOTE, name)
        if rc != 0 or 'RESULT=OK' not in out:
            print('== 同步没有完成(退出码 %d)。回滚命令:\n  %s' % (rc, rollback_cmd))
            sys.exit(1)
        print('== 同步完成: 备份在 %s/backup/%s/' % (REMOTE, name))
        print('回滚(挑两次换令牌之间, 脚本自己会等):\n  %s' % rollback_cmd)
    except Stop as e:
        print('STOP: %s' % e)
        sys.exit(2)


if __name__ == '__main__':
    main()
