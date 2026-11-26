#!/usr/bin/env python3
"""测试用: 构建"App 内更新"要用的两个安装包(代码相同, 只差版本号), 放在 android/app/build/test_apks/ 里。
  T3-1.2-rc.apk   测试基础包: 版本号 3、版本名 1.2-rc, 装进模拟器当作"现在装的版本"
  F4-1.2.apk      正式包: 版本号 4、版本名 1.2, 当作"要更新到的版本"
每次构建之前先删掉旧的打包产物, 构建之后立刻核对退出码, 再从安装包里读版本号和签名核对(README"构建"一节里的规矩)。
用法(在项目根目录): python -I research/_upd/build_apks.py
退出码: 0 两个包都构建成并且核对无误; 1 有问题
"""
import hashlib
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ANDROID = os.path.join(ROOT, 'android')
OUT = os.path.join(ANDROID, 'app', 'build', 'outputs', 'apk', 'debug')
KEEP = os.path.join(ANDROID, 'app', 'build', 'test_apks')
GRADLE = os.path.join(ANDROID, 'tools', 'gradle-8.9', 'bin', 'gradle.bat' if os.name == 'nt' else 'gradle')
SIGNER = '057c086aec1d5621755422918a27a34e20a262a31e6b9df5f30d29f14e6ab9ea'


def build(name, props, want):
    """构建并核对。[want] 是 (版本号, 版本名)"""
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))
    r = subprocess.run([GRADLE, ':app:assembleDebug'] + list(props), cwd=ANDROID, capture_output=True)
    out = (r.stdout + r.stderr).decode('utf-8', 'replace')
    if r.returncode != 0:
        print('构建 %s 没有成功(退出码 %d):' % (name, r.returncode))
        print('\n'.join(l for l in out.splitlines() if l.startswith('e: ') or 'FAILED' in l or 'wrong' in l)[:3000])
        return None
    sys.path.insert(0, os.path.join(ROOT, 'research', 'mitm'))
    import publish_apk
    apk = os.path.join(OUT, 'app-debug.apk')
    pkg, code, vname, signer = publish_apk.apk_info(apk)
    dest = os.path.join(KEEP, name + '.apk')
    os.makedirs(KEEP, exist_ok=True)
    shutil.copyfile(apk, dest)
    sha = hashlib.sha256(open(dest, 'rb').read()).hexdigest()
    ok = (pkg, code, vname, signer) == ('com.jumpwang.evcharge', want[0], want[1], SIGNER)
    print('%s: %s %s (版本号 %d), %d 字节, 签名 %s…  sha256 %s  %s' % (
        os.path.basename(dest), pkg, vname, code, os.path.getsize(dest), signer[:8], sha, '核对无误' if ok else '不对!'))
    return dest if ok else None


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    a = build('T3-1.2-rc', ['-PevchargeVersionCode=3', '-PevchargeVersionName=1.2-rc'], (3, '1.2-rc'))
    b = build('F4-1.2', [], (4, '1.2'))
    return 0 if a and b else 1


sys.exit(main())
