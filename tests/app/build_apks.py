#!/usr/bin/env python3
"""测试用: 构建"App 内更新"要用的两个安装包(代码相同, 只差版本号), 放在 android/app/build/test_apks/ 里。
  T3-1.2-rc.apk          测试基础包: 版本号 3、版本名 1.2-rc, 装进模拟器当作"现在装的版本"
  F<版本号>-<版本名>.apk   正式包: 版本号和版本名取自 android/app/build.gradle.kts 里的正式值, 当作"要更新到的版本"
                          (2026-11-26 发布 1.2.1 时是 F5-1.2.1.apk; 以后每发一个新版本都会多出一个)
每次构建之前先删掉旧的打包产物, 构建之后立刻核对退出码, 再从安装包里读版本号和签名核对(契约文档第十章"交付和构建"里的规矩)。
用法(在项目根目录): python -I tests/app/build_apks.py
退出码: 0 两个包都构建成并且核对无误; 1 有问题
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ANDROID = os.path.join(ROOT, 'android')
OUT = os.path.join(ANDROID, 'app', 'build', 'outputs', 'apk', 'debug')
KEEP = os.path.join(ANDROID, 'app', 'build', 'test_apks')
GRADLE = os.path.join(ANDROID, 'gradlew.bat' if os.name == 'nt' else 'gradlew')      # Gradle Wrapper: 项目里固定的那一版 Gradle 8.9
SIGNER = '057c086aec1d5621755422918a27a34e20a262a31e6b9df5f30d29f14e6ab9ea'
BASE_CODE, BASE_NAME = 3, '1.2-rc'      # 测试基础包的版本号和版本名(版本号 3 没有对外发布过)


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
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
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


def release_version():
    """build.gradle.kts 里的正式版本号和版本名(不从安装包里读, 是构建之前就应该知道的值)"""
    s = open(os.path.join(ANDROID, 'app', 'build.gradle.kts'), encoding='utf-8').read()
    code = re.search(r'versionCode = \(providers\.gradleProperty\("evchargeVersionCode"\)\.orNull \?: "(\d+)"\)', s)
    name = re.search(r'versionName = providers\.gradleProperty\("evchargeVersionName"\)\.orNull \?: "([^"]+)"', s)
    if not code or not name:
        raise RuntimeError('读不出 build.gradle.kts 里的 versionCode / versionName')
    return int(code.group(1)), name.group(1)


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    code, name = release_version()
    if code <= BASE_CODE:
        print('build.gradle.kts 里的版本号 %d 不比测试基础包的 %d 大, 没法测"更新到新版本"' % (code, BASE_CODE))
        return 1
    a = build('T%d-%s' % (BASE_CODE, BASE_NAME),
              ['-PevchargeVersionCode=%d' % BASE_CODE, '-PevchargeVersionName=%s' % BASE_NAME], (BASE_CODE, BASE_NAME))
    b = build('F%d-%s' % (code, name), [], (code, name))
    return 0 if a and b else 1


sys.exit(main())
