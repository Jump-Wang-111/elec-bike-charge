#!/usr/bin/env python3
"""比较两个安装包是不是"同一个程序"。给发布前的核对用: 入库的源码重新构建出来的包, 和已经交付(或测过)的包, 是不是只差构建工具
每次都会变的东西。

为什么不能直接比 sha256: 2026-12-03 实测, 同样的源码三次干净构建得到三个不同的 sha256(已交付的那一次、干净克隆里的一次、
原目录里的一次)。差别全部在 classes*.dex 里的一张表: R8(Android Gradle 插件自带)往 dex 里写一个以 ~~~ 开头的串,
内容是"类名 -> 一个 36 进制的数"的对照表; 其中 D8 把 lambda 拆出来的合成类(Api$$ExternalSyntheticLambda0 这一类)那个数每次构建
都不一样, 别的类每次都一样。表一变, dex 里的偏移跟着变, 整个文件的校验值就变了。
所以这里的比较分三层:
  1. 安装包里的条目(文件名、每个条目的内容): 逐个比; 不同的条目列出来
  2. 内容不同的 classes*.dex: 用 SDK 里的 dexdump 反汇编, 只去掉每条指令在文件里的偏移再逐行比 —— 指令的字节、方法里的地址、
     方法/字段/字符串的索引、常量、行号表、字段初值全都保留着比。按行对不上时再按类对齐(把每个类单独比): 类的集合一样、每个类逐行一样才算一样;
     有差别的类逐个列出来(2026-12-22 之前这一层只按行配对, 中间差一行后面就全对不上, 报出来的数是虚高的)
  3. 字符串表: 每一项都比; 以 ~~~ 开头的不同只报告"哈希表不同"和有几项不同, 别的字符串不同则原样列出来
结论"是同一个程序"= 条目内容不同之处只有 classes*.dex, 而这些 dex 第 2 层完全一样, 第 3 层只有 ~~~ 表不同、而且表里值不一样的全是 lambda 合成类。
这个结论的含义要说清楚: 它证明的是两份源码编译出的程序一样, 不证明两个安装包逐字节相同 —— 逐字节相同只能靠"同一个文件"。
2026-12-22 的一个教训: 带地图的包如果是在原目录里接着上一次的产物增量构建的, 拿来和干净构建的包比, 第 2 层会报出真有差别的类、
第 3 层会报出表里值不一样的条目"有别的类"。那样的包不能交付(原因见契约文档第八章"交付的包必须是从头构建的")。

用法(在项目根目录): python -I tools/compare_apk.py <安装包 A> <安装包 B>
退出码: 0 是同一个程序; 1 不是(或者比不了); 2 用法、环境不对。需要 SDK 的 build-tools(位置从 android/local.properties 读)。
没有自检(要 SDK 的 dexdump 才能跑)。2026-12-22 用 1.3.5 的三对真实的包跑过: 干净克隆里的包对自己(退出码 0); 它对从头构建的带地图的包
(只差地图条目和 ~~~ 表里 140 个 lambda 合成类, 按行逐行一样); 它对增量构建的带地图的包(按类对齐之后报出几十个内容不同的类)。
"""
import hashlib
import os
import re
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding='utf-8')
import android_sdk  # noqa: E402


def dex_strings(dex):
    """dex 的字符串表(按索引)"""
    n, off = struct.unpack_from('<II', dex, 0x38)
    out = []
    for i in range(n):
        p = struct.unpack_from('<I', dex, off + 4 * i)[0]
        r = s = 0                                   # uleb128 的长度
        while True:
            b = dex[p]
            p += 1
            r |= (b & 0x7f) << s
            s += 7
            if not b & 0x80:
                break
        out.append(dex[p:p + r].decode('utf-8', 'replace'))
    return out


CODE_OFF = re.compile(r'\|\[[0-9a-f]+\]')          # 每个方法代码块在文件里的位置, 如 |[03a42c]: 前面的类变大变小, 后面的全跟着挪


def dump_lines(dexdump, path):
    r = subprocess.run([dexdump, '-d', path], capture_output=True)
    text = r.stdout.decode('utf-8', 'replace')
    if r.returncode != 0 or len(text) < 1000:
        raise RuntimeError('dexdump 没有输出: 退出码 %d, %s' % (r.returncode, r.stderr.decode('utf-8', 'replace')[-300:]))
    out = []
    for l in text.splitlines():
        if l.startswith(('Processing ', 'Opened ')):
            continue
        l = CODE_OFF.sub('|', l)                   # 去掉方法代码块在文件里的位置
        m = re.match(r'^[0-9a-f]+: (.*)$', l)
        out.append(m.group(1) if m else l)          # 只去掉这一条在文件里的偏移
    return out


def tilde_pairs(s):
    """~~~ 表 -> {类名: 值}"""
    body = s[3:]
    return dict(re.findall(r'"([^"]+)":"([0-9a-z]+)"', body))


def by_class(lines):
    """dexdump 的输出按类切开: {类的名字: 这一个类的那些行}。第一个类之前的行放在 '' 这一项下面"""
    out, cur, desc = {}, [], ''
    for l in lines:
        if l.startswith('Class #'):
            out[desc] = cur
            cur, desc = [l], None
        else:
            if 'Class descriptor' in l:
                desc = l.split(':', 1)[1].strip().strip("'")
            cur.append(l)
    out[desc] = cur
    return out


def compare_dex(dexdump, da, db, name, tmp):
    """返回 (是同一个程序?, 说明行列表)"""
    notes = []
    ok = True
    pa, pb = os.path.join(tmp, 'a.dex'), os.path.join(tmp, 'b.dex')
    with open(pa, 'wb') as f:
        f.write(da)
    with open(pb, 'wb') as f:
        f.write(db)
    la, lb = dump_lines(dexdump, pa), dump_lines(dexdump, pb)
    if la == lb:
        notes.append('     %s: 反汇编(去掉文件偏移)逐行一样, %d 行' % (name, len(la)))
    else:
        # 按行配对时, 中间多一行或少一行, 后面就全对不上, 报出来的"不同"是虚高的(2026-12-22: 8 万多处, 真有差别的类是几十个)。
        # 所以按类对齐了再看: 类的集合一样、每个类逐行一样,才算一样; 有差别的类逐个列出来, 不给一个笼统的数
        ca, cb = by_class(la), by_class(lb)
        only_a, only_b = sorted(set(ca) - set(cb)), sorted(set(cb) - set(ca))
        changed = sorted(k for k in set(ca) & set(cb) if ca[k] != cb[k])
        if not only_a and not only_b and not changed:
            notes.append('     %s: 按行配对不一样, 按类对齐之后逐行一样(%d 个类, 两边各 %d 行): 只是类在文件里的次序不同'
                         % (name, len(ca), len(la)))
        else:
            ok = False
            notes.append('     %s: 按类对齐之后有差别 —— 只在 A 里的类 %d 个, 只在 B 里的类 %d 个, 两边都有但内容不同的类 %d 个(两边各 %d、%d 行)'
                         % (name, len(only_a), len(only_b), len(changed), len(la), len(lb)))
            for k in (only_a + only_b)[:6]:
                notes.append('        只在一边: %s' % k[:150])
            for k in changed[:6]:
                i = next((n for n, (x, y) in enumerate(zip(ca[k], cb[k])) if x != y), min(len(ca[k]), len(cb[k])))
                notes.append('        内容不同: %s (A %d 行, B %d 行, 第 %d 行起不同)' % (k[:110], len(ca[k]), len(cb[k]), i))
                if i < min(len(ca[k]), len(cb[k])):
                    notes.append('            A: %s' % ca[k][i][:140])
                    notes.append('            B: %s' % cb[k][i][:140])
    sa, sb = dex_strings(da), dex_strings(db)
    if len(sa) != len(sb):
        ok = False
        notes.append('     %s: 字符串表大小不同(%d、%d)' % (name, len(sa), len(sb)))
    else:
        bad = [(i, x, y) for i, (x, y) in enumerate(zip(sa, sb)) if x != y]
        tilde = [(i, x, y) for i, x, y in bad if x.startswith('~~~') and y.startswith('~~~')]
        other = [(i, x, y) for i, x, y in bad if not (x.startswith('~~~') and y.startswith('~~~'))]
        for i, x, y in tilde:
            pa_, pb_ = tilde_pairs(x), tilde_pairs(y)
            changed = sorted(k for k in set(pa_) | set(pb_) if pa_.get(k) != pb_.get(k))
            notes.append('     %s: ~~~ 哈希表不同: 表里 %d 项, %d 项的值不一样, %s' % (
                name, len(pa_), len(changed),
                '全是 $$ExternalSyntheticLambda 合成类' if changed and all('$$ExternalSyntheticLambda' in k for k in changed) else '其中有别的类: ' + ', '.join(changed[:5])))
            if not changed or not all('$$ExternalSyntheticLambda' in k for k in changed):
                ok = False
        if other:
            ok = False
            notes.append('     %s: 有 %d 个别的字符串不同。前 5 个:' % (name, len(other)))
            for i, x, y in other[:5]:
                notes.append('        #%d A: %r  B: %r' % (i, x[:100], y[:100]))
        if not bad:
            notes.append('     %s: 字符串表逐项一样(%d 项)' % (name, len(sa)))
    return ok, notes


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    a, b = sys.argv[1:]
    for p in (a, b):
        if not os.path.isfile(p):
            print('找不到:', p)
            sys.exit(2)
    try:
        bt = android_sdk.build_tools()
    except android_sdk.SdkError as e:
        print('找不到 SDK 的 build-tools:', e)
        sys.exit(2)
    exe = 'dexdump.exe' if os.name == 'nt' else 'dexdump'
    dexdump = os.path.join(bt, exe)
    if not os.path.isfile(dexdump):
        print('build-tools 里没有 dexdump:', dexdump)
        sys.exit(2)

    def sha(p):
        h = hashlib.sha256()
        with open(p, 'rb') as f:
            for b in iter(lambda: f.read(1 << 20), b''):
                h.update(b)
        return h.hexdigest()
    print('A:', a)
    print('B:', b)
    print('sha256 A:', sha(a))
    print('sha256 B:', sha(b), '(两次构建的包这个值必然不同, 见文件开头的说明)' if sha(a) != sha(b) else '(两个是同一个文件)')
    za, zb = zipfile.ZipFile(a), zipfile.ZipFile(b)
    na, nb = set(za.namelist()), set(zb.namelist())
    print('== 条目: A %d 个, B %d 个; 只在 A 里: %s; 只在 B 里: %s' % (len(na), len(nb), sorted(na - nb)[:8], sorted(nb - na)[:8]))
    ok = na == nb
    same = 0
    diff = []
    for n in sorted(na & nb):
        if za.getinfo(n).CRC == zb.getinfo(n).CRC and za.read(n) == zb.read(n):
            same += 1
        else:
            diff.append(n)
    print('   内容一样: %d 个; 内容不同: %s' % (same, diff or '无'))
    if not diff:
        print('结论: 两个安装包的条目逐个一样')
        sys.exit(0 if ok else 1)
    with tempfile.TemporaryDirectory(prefix='evcharge_cmpapk_') as tmp:
        for n in diff:
            if not re.fullmatch(r'classes\d*\.dex', n):
                print('     %s: 不是 dex, 内容不同' % n)
                ok = False
                continue
            good, notes = compare_dex(dexdump, za.read(n), zb.read(n), n, tmp)
            ok = ok and good
            print('\n'.join(notes))
    print('结论: %s' % ('是同一个程序(只差 R8 每次构建都会变的 ~~~ 哈希表和它引起的偏移)' if ok else '不是同一个程序'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
