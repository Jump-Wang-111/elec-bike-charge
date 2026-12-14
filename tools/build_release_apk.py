#!/usr/bin/env python3
"""构建放进 GitHub Release 的安装包: 从只含入库内容的干净克隆里构建, 不带离线地图, 并核对。
仓库不带高德地图的瓦片包(它的使用条款不允许再分发), 所以公开的安装包里没有离线地图; 带离线地图的包由维护者私下提供。

用法(在项目根目录):
  python -I tools/build_release_apk.py <标签> [--tested <测过的安装包>] [--out <输出目录>]
做法:
  1. 用 git clone 把本仓库克隆到系统临时目录下的一个新目录, 检出 <标签>。克隆里只有入库的文件: 没有瓦片包, 没有 local.properties
  2. Android SDK 的位置从本机不入库的 android/local.properties 里的 sdk.dir 读(tools/android_sdk.py), 用环境变量 ANDROID_HOME 交给
     Gradle; 克隆里不写 local.properties, 签名用 Android 默认的调试密钥(~/.android/debug.keystore) —— 和发布过的各个版本是同一把
  3. 构建: gradlew --no-daemon --offline :app:assembleDebug(依赖都在本机的 Gradle 缓存里; 不联网)。构建之后立刻记下退出码, 不是 0 就停
  4. 核对: 包名必须是 com.jumpwang.evcharge; 版本名必须等于标签去掉开头的 v; 签名证书的指纹必须是 tools/publish_apk.py 里那一把;
     包里不能有 .mbtiles
  5. 输出到 <输出目录>(默认 dist/release-<版本名>/): evcharge-<版本名>.apk、它的 .sha256、构建说明 BUILD.txt
     给了 --tested 时, 再用 tools/compare_apk.py 和测过的那个包比, 结果写进 compare.txt(带地图的包和它只差瓦片包,
     compare_apk.py 按它的定义会判"不是同一个程序", 要看的是条目的差别只有 assets/campus_v2.mbtiles、dex 逐行相同)
不做的事: 不上传, 不发布, 不打标签。构建出来的包还要装到模拟器上测(tests/app/set_real_relay.py、real_server_test.py、
release_smoke.py、regress.py crashes), 测过的才放进 Release —— 测过的、交付的、发布的必须是同一个文件。
没有自检(要 SDK 和 Gradle 才能跑); 2026-12-14 用 v1.3.4 实际跑过。
退出码: 0 构建并核对通过; 1 构建失败或核对不通过; 2 用法、环境不对
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # tools/ -> 项目根目录
sys.path.insert(0, HERE)                         # -I 模式下脚本所在的目录不在 sys.path 里, 导入同目录的模块要自己加
import android_sdk  # noqa: E402

PACKAGE = 'com.jumpwang.evcharge'


class Fail(Exception):
    """做不下去了: 消息就是原因"""


def git(*args, cwd=ROOT):
    r = subprocess.run(['git', '-c', 'core.quotepath=false', *args], cwd=cwd, capture_output=True)
    if r.returncode != 0:
        raise Fail('git %s 失败(退出码 %d): %s' % (args[0], r.returncode, r.stderr.decode('utf-8', 'replace')[-300:]))
    return r.stdout.decode('utf-8', 'replace').strip()


def signer_of_publish_tool():
    """tools/publish_apk.py 里那一把签名证书的指纹。从它的源码里读, 两边不会各写各的"""
    with open(os.path.join(HERE, 'publish_apk.py'), encoding='utf-8') as f:
        m = re.search(r"^SIGNER = '([0-9a-f]{64})'", f.read(), re.M)
    if not m:
        raise Fail('tools/publish_apk.py 里找不到 SIGNER')
    return m.group(1)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tag', metavar='标签', help='要构建的那一版的标签, 例如 v1.3.4')
    ap.add_argument('--tested', metavar='安装包', help='测过的那个安装包(带离线地图的): 和它比, 结果写进 compare.txt')
    ap.add_argument('--out', metavar='目录', help='输出目录(默认 dist/release-<版本名>)')
    a = ap.parse_args(argv)
    tag, tested, out = a.tag, a.tested, a.out
    print('== 标签 %s' % tag)
    commit = git('rev-parse', '--verify', tag + '^{commit}')
    version = tag[1:] if tag.startswith('v') else tag
    out = os.path.abspath(out or os.path.join(ROOT, 'dist', 'release-' + version))
    sdk = android_sdk.sdk_dir()
    bt = android_sdk.build_tools()
    exe = '.exe' if os.name == 'nt' else ''
    work = tempfile.mkdtemp(prefix='evcharge_release_')
    clone = os.path.join(work, 'clone')
    try:
        git('clone', '--quiet', '--no-hardlinks', ROOT, clone)
        git('checkout', '--quiet', '--detach', tag, cwd=clone)
        head = git('rev-parse', 'HEAD', cwd=clone)
        if head != commit:
            raise Fail('克隆里检出的提交(%s)和标签 %s 指的(%s)不一样' % (head[:10], tag, commit[:10]))
        stray = git('status', '--porcelain', '--ignored', cwd=clone)
        if stray:
            raise Fail('克隆里有不该有的文件(未跟踪或被忽略的):\n' + stray)
        print('   干净的克隆在 %s, 检出 %s(提交 %s); 克隆里没有未跟踪的文件' % (clone, tag, commit[:10]))
        android = os.path.join(clone, 'android')
        if os.path.exists(os.path.join(android, 'local.properties')):
            raise Fail('克隆里有 android/local.properties: 它不该入库')
        cmd = ['cmd', '/c', 'gradlew.bat'] if os.name == 'nt' else ['./gradlew']
        cmd += ['--no-daemon', '--offline', ':app:assembleDebug']
        env = dict(os.environ, ANDROID_HOME=sdk, ANDROID_SDK_ROOT=sdk)
        os.makedirs(out, exist_ok=True)
        log = os.path.join(out, 'build.log')
        t0 = time.time()
        with open(log, 'w', encoding='utf-8') as f:
            code = subprocess.run(cmd, cwd=android, env=env, stdout=f, stderr=subprocess.STDOUT).returncode
        print('   构建: %s —— 退出码 %d, 用了 %.0f 秒(日志在 %s)' % (' '.join(cmd), code, time.time() - t0, log))
        if code != 0:
            raise Fail('构建失败。日志的最后几行:\n' + '\n'.join('   ' + l for l in open(log, encoding='utf-8', errors='replace').read().splitlines()[-15:]))
        built = os.path.join(android, 'app', 'build', 'outputs', 'apk', 'debug', 'app-debug.apk')
        meta = json.load(open(os.path.join(os.path.dirname(built), 'output-metadata.json'), encoding='utf-8'))['elements'][0]
        # 核对
        r = subprocess.run([os.path.join(bt, 'aapt' + exe), 'dump', 'badging', built], capture_output=True, text=True, encoding='utf-8', errors='replace')
        m = re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", r.stdout)
        if r.returncode != 0 or not m:
            raise Fail('用 aapt 读不出安装包的信息(退出码 %d)' % r.returncode)
        name, vcode, vname = m.groups()
        if name != PACKAGE:
            raise Fail('包名是 %s, 应当是 %s' % (name, PACKAGE))
        if vname != version:
            raise Fail('安装包里的版本名是 %s, 标签 %s 对应的版本名是 %s: 这个标签不是这一版的源码' % (vname, tag, version))
        if str(meta['versionCode']) != vcode or meta['versionName'] != vname:
            raise Fail('Gradle 写的 output-metadata.json(%s, %s)和安装包里读出的(%s, %s)不一样' % (meta['versionCode'], meta['versionName'], vcode, vname))
        signer = signer_of_publish_tool()
        r = subprocess.run([os.path.join(bt, 'apksigner.bat' if os.name == 'nt' else 'apksigner'), 'verify', '--print-certs', built],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        fp = re.search(r'certificate SHA-256 digest: ([0-9a-f]+)', r.stdout)
        if r.returncode != 0 or not fp or fp.group(1) != signer:
            raise Fail('签名核对不通过: 证书的指纹%s' % ('是 ' + fp.group(1) if fp else '读不出'))
        with zipfile.ZipFile(built) as z:
            names = z.namelist()
        tiles = [n for n in names if n.endswith('.mbtiles')]
        if tiles:
            raise Fail('安装包里有离线地图的瓦片包: %s' % ' '.join(tiles))
        print('   核对: 包名 %s, 版本号 %s, 版本名 %s, 签名证书的指纹 %s…, 包里没有 .mbtiles' % (name, vcode, vname, signer[:8]))
        # 输出
        apk = os.path.join(out, 'evcharge-%s.apk' % version)
        shutil.copyfile(built, apk)
        data = open(apk, 'rb').read()
        digest = hashlib.sha256(data).hexdigest()
        with open(apk + '.sha256', 'w', encoding='utf-8', newline='\n') as f:
            f.write('%s  %s\n' % (digest, os.path.basename(apk)))
        compare = ''
        if tested:
            r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'compare_apk.py'), apk, os.path.abspath(tested)], cwd=ROOT,
                               capture_output=True, text=True, encoding='utf-8', errors='replace')
            text = r.stdout + r.stderr
            with open(os.path.join(out, 'compare.txt'), 'w', encoding='utf-8', newline='\n') as f:
                f.write(text)
            compare = '\n'.join('   ' + l for l in text.splitlines()
                                if '.dex' in l or '条目' in l or '内容不同' in l or '结论' in l)
            print('   和测过的包比(tools/compare_apk.py 的退出码 %d, 全文在 compare.txt):' % r.returncode)
            print(compare)
        with open(os.path.join(out, 'BUILD.txt'), 'w', encoding='utf-8', newline='\n') as f:
            f.write('evcharge-%s.apk\n' % version
                    + '从只含入库内容的干净克隆里构建, 不带离线地图(仓库里没有高德地图的瓦片包)\n'
                    + '标签 %s, 提交 %s\n构建时间 %s(UTC)\n构建命令 %s(--offline)\n' % (tag, commit, time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()), ' '.join(cmd))
                    + '包名 %s, 版本号 %s, 版本名 %s\n大小 %d 字节\nSHA-256 %s\n签名证书的 SHA-256 %s(调试密钥, 和发布过的各个版本相同)\n'
                    % (name, vcode, vname, len(data), digest, signer)
                    + '签名用的是 Android 默认的调试密钥文件 ~/.android/debug.keystore\n'
                    + '放进 Release 之前要在模拟器上测这一个文件: tests/app/set_real_relay.py、tests/app/real_server_test.py、tests/app/release_smoke.py、tests/app/regress.py crashes\n')
        shutil.rmtree(work, ignore_errors=True)
    except Fail as e:
        print('STOP: %s\n(克隆留在 %s, 排查之后可以删)' % (e, clone if os.path.isdir(clone) else work))
        return 1
    print('== 完成: %s\n   SHA-256 %s\n   大小 %d 字节; 构建说明在同目录的 BUILD.txt' % (apk, digest, len(data)))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except android_sdk.SdkError as e:
        print('STOP: %s' % e)
        sys.exit(2)
