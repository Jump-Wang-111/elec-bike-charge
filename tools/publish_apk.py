#!/usr/bin/env python3
"""把一个新的安装包发布到服务器。发布之后, 装了 App 的人启动时就能检查到并下载它。
用法(在项目根目录): python -I tools/publish_apk.py <安装包> [--notes "更新内容"] [--notes-file 文件] [--force]
做法:
  1. 在本机核对安装包:
     - 用 Android SDK 的 aapt 读包名、版本号、版本名; 包名必须是 com.jumpwang.evcharge
     - 用 apksigner 验证签名并读签名证书的指纹; 必须一直是同一把(下面的 SIGNER), 否则不发布
       (签名不一样的话, 已经装了的人不能覆盖安装)
     - 算大小和 SHA-256
  2. 问服务器现在发布的是什么(经 SSH, 用 vps.py): 版本号必须比它的大, 签名指纹必须和它的一样。
     --force 跳过这一步(服务器端的 app_release.py 还会再核对一次)
  3. 上传安装包和更新内容到 /opt/evcharge/app/incoming/, 再让服务器上的 app_release.py 核对大小和 SHA-256, 对得上才启用。
     没有发布成功时, 这次上传的文件从 incoming 里删掉
  4. 打印服务器上现在的发布
不打印密钥。Android SDK 的位置从 android/local.properties 里读。
退出码: 0 发布成功; 1 没有发布, 原因见输出
"""
import argparse
import hashlib
import os
import re
import shlex
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
VPS = os.path.join(HERE, 'vps.py')
PACKAGE = 'com.jumpwang.evcharge'
# 一直用来签名的那把密钥的证书指纹(调试密钥 androiddebugkey, 备份在项目外的 elec-bike-charge-signing 文件夹)
SIGNER = '057c086aec1d5621755422918a27a34e20a262a31e6b9df5f30d29f14e6ab9ea'
TOOL = 'python3 /opt/evcharge/app_release.py'      # 服务器端的发布工具; server/ 目录对应服务器的 /opt/evcharge/
INCOMING = '/opt/evcharge/app/incoming/'
NOTES_MAX = 4000


class PublishError(Exception):
    """没有发布; 消息就是原因"""


def sdk_dir():
    p = os.path.join(ROOT, 'android', 'local.properties')
    if not os.path.exists(p):
        raise PublishError("没有 android/local.properties, 不知道 Android SDK 在哪里")
    m = re.search(r'^sdk\.dir\s*=\s*(.+)$', open(p, encoding='utf-8').read(), re.M)
    if not m:
        raise PublishError("android/local.properties 里没有 sdk.dir")
    return m.group(1).strip().replace('\\:', ':').replace('\\\\', '\\')


def build_tools():
    """build-tools 里版本最高的那一个的目录(里面要有 aapt 和 apksigner)"""
    base = os.path.join(sdk_dir(), 'build-tools')
    best = None
    try:
        names = os.listdir(base)
    except OSError as e:
        raise PublishError("读不了 %s: %s" % (base, e))
    for d in names:
        if os.path.isfile(os.path.join(base, d, 'aapt.exe' if os.name == 'nt' else 'aapt')):
            key = tuple(int(x) for x in re.findall(r'\d+', d))
            if best is None or key > best[0]:
                best = (key, os.path.join(base, d))
    if not best:
        raise PublishError("%s 下面没有带 aapt 的版本" % base)
    return best[1]


def run(args):
    r = subprocess.run(args, capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').strip()


def apk_info(path):
    """读安装包的包名、版本号、版本名、签名证书的 SHA-256。读不出来或签名验证不通过时抛 PublishError"""
    bt = build_tools()
    exe = lambda n: os.path.join(bt, n + ('.exe' if os.name == 'nt' else ''))      # noqa: E731
    rc, out = run([exe('aapt'), 'dump', 'badging', path])
    m = re.search(r"^package: name='([^']*)' versionCode='(\d+)' versionName='([^']*)'", out, re.M)
    if rc != 0 or not m:
        raise PublishError("用 aapt 读不出安装包的版本信息: " + out[-300:])
    signer_exe = os.path.join(bt, 'apksigner' + ('.bat' if os.name == 'nt' else ''))
    rc, out = run([signer_exe, 'verify', '--print-certs', path])
    s = re.search(r'Signer #1 certificate SHA-256 digest: ([0-9a-f]{64})', out)
    if rc != 0 or not s:
        raise PublishError("用 apksigner 验证签名没有通过: " + out[-300:])
    return m.group(1), int(m.group(2)), m.group(3), s.group(1)


def vps(*args):
    """运行 vps.py(连接服务器)。返回 (退出码, 输出)"""
    return run([sys.executable, '-I', VPS] + list(args))


def current_release():
    """服务器上现在的发布: (版本号, 签名指纹); 还没有发布过时为 (0, '')"""
    rc, out = vps('run', TOOL + ' show')
    if rc != 0:
        raise PublishError("问不到服务器上现在的发布(vps.py 退出码 %d): %s" % (rc, out[-300:]))
    m = re.search(r'^当前: .*\(版本号 (\d+)\)', out, re.M)
    s = re.search(r'^\s+签名证书 ([0-9a-f]{64})', out, re.M)
    if not m:
        return 0, ''
    return int(m.group(1)), (s.group(1) if s else '')


def main():
    ap = argparse.ArgumentParser(description="把一个新的安装包发布到服务器")
    ap.add_argument('apk')
    ap.add_argument('--notes')
    ap.add_argument('--notes-file')
    ap.add_argument('--force', action='store_true', help='不检查"版本号必须比服务器上的大"')
    a = ap.parse_args()
    tmp = None
    uploaded = []
    try:
        apk = os.path.abspath(a.apk)
        if not os.path.isfile(apk):
            raise PublishError("找不到安装包: " + a.apk)
        pkg, code, name, signer = apk_info(apk)
        if pkg != PACKAGE:
            raise PublishError("包名是 %s, 不是 %s: 这不是这个 App 的安装包" % (pkg, PACKAGE))
        if signer != SIGNER:
            raise PublishError("签名证书的指纹是 %s…, 不是一直用来签名的那一把(%s…): 已经装了的人不能覆盖安装, 不发布"
                               % (signer[:16], SIGNER[:16]))
        if not name.strip():
            raise PublishError("安装包的版本名是空的")
        notes = a.notes if a.notes is not None else ''
        if a.notes_file:
            notes = open(a.notes_file, encoding='utf-8').read()
        notes = notes.strip()
        if len(notes) > NOTES_MAX:
            raise PublishError("更新内容太长了(最多 %d 个字, 现在是 %d 个)" % (NOTES_MAX, len(notes)))
        h = hashlib.sha256()
        with open(apk, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        size = os.path.getsize(apk)
        print("安装包: %s %s (版本号 %d), %d 字节" % (PACKAGE, name.strip(), code, size))
        print("签名证书: %s (与之前相同)" % signer)
        print("SHA-256: %s" % h.hexdigest())
        cur_code, cur_signer = current_release()
        print("服务器上现在的发布: " + ("还没有发布过" if not cur_code else "版本号 %d" % cur_code))
        if cur_code and not a.force:
            if code <= cur_code:
                raise PublishError("版本号 %d 不比服务器上的 %d 大: 不发布(已经装了新版的人装不回旧版)。"
                                   "确实要发布时加 --force" % (code, cur_code))
            if cur_signer and cur_signer != signer:
                raise PublishError("服务器上现在发布的版本是另一个签名(%s…)签的, 这个包是 %s…: 不能覆盖安装, 不发布"
                                   % (cur_signer[:16], signer[:16]))

        up_apk, up_notes = 'upload-%d.apk' % code, 'upload-%d.notes.txt' % code
        print("上传安装包到服务器…")
        rc, out = vps('put', apk, INCOMING + up_apk)
        print("   " + out[-200:])
        if rc != 0:
            raise PublishError("上传没有成功(vps.py 退出码 %d)" % rc)
        uploaded.append(INCOMING + up_apk)
        tmp = tempfile.mkdtemp(prefix='evcharge_publish_')
        notes_file, script = os.path.join(tmp, 'notes.txt'), os.path.join(tmp, 'publish.sh')
        open(notes_file, 'w', encoding='utf-8', newline='\n').write(notes)
        rc, out = vps('put', notes_file, INCOMING + up_notes)
        if rc != 0:
            raise PublishError("上传更新内容没有成功(vps.py 退出码 %d)" % rc)
        uploaded.append(INCOMING + up_notes)
        q = shlex.quote
        lines = [
            'set -u',
            '%s publish --file %s --version-code %d --version-name %s --size %d --sha256 %s --signer %s --notes-file %s' % (
                TOOL, q(up_apk), code, q(name.strip()), size, h.hexdigest(), signer, q(INCOMING + up_notes)),
            'RC=$?',
            # 发布成功时安装包已经被移走; 没有成功时把这次上传的两个文件删掉
            'rm -f %s %s' % (q(INCOMING + up_apk), q(INCOMING + up_notes)),
            '[ $RC -eq 0 ] && %s show' % TOOL,
            'exit $RC',
        ]
        open(script, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
        uploaded = []
        print("让服务器核对大小、SHA-256 并发布…")
        rc, out = vps('sh', script)
        print(out[-1500:])
        if rc != 0:
            raise PublishError("服务器上没有发布成(vps.py 退出码 %d)" % rc)
        print("已发布 %s (版本号 %d)。装了 App 的人下次打开时就会看到更新提示" % (name.strip(), code))
        return 0
    except PublishError as e:
        print("没有发布:", e)
        if uploaded:
            vps('run', 'rm -f ' + ' '.join(shlex.quote(u) for u in uploaded))
        return 1
    finally:
        if tmp:
            for n in os.listdir(tmp):
                os.remove(os.path.join(tmp, n))
            os.rmdir(tmp)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
