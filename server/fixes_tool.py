#!/usr/bin/env python3
"""查看、删除"现场记录的桩位置"(令牌服务 token_store.py 存在同目录 fixes.json 里的记录; 服务器上是 /opt/evcharge/)。在服务器上以 root 运行。

  python3 fixes_tool.py list [桩编号]     每台桩列出每条记录(序号、时间、位置、精度、名字)和分组结果
  python3 fixes_tool.py drop 桩编号 序号   删除这一条。序号见 list; 删除后其余记录的序号会往前挪, 要重新 list
记错了、桩挪走了、名字乱填了, 用它删除。删除之后, 各个 App 下一次取记录时就会看到变化。

读文件、写文件、分组都直接用令牌服务文件里的函数(把它当模块读进来, 不启动服务), 所以规则只有一份。
存储和分组在同一个文件锁里完成, 不会和正在处理上传的服务撞上。

--service <文件>  指定另一份 token_store.py(自检时用), 默认是同目录的那一份
退出码: 0 成功; 1 用法不对、没有这台桩或这个序号; 2 记录文件读不出来或写不进去
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True        # 不在服务器的目录里留下 __pycache__


def load_service(path):
    spec = importlib.util.spec_from_file_location("token_store_for_fixes_tool", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def when(ms):
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ms / 1000))


def main(argv):
    path = os.path.join(HERE, "token_store.py")
    if "--service" in argv:
        i = argv.index("--service")
        path, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    if not argv or argv[0] not in ("list", "drop") or (argv[0] == "drop" and len(argv) != 3) \
            or (argv[0] == "list" and len(argv) > 2):
        print(__doc__.strip())
        return 1
    try:
        ts = load_service(path)
    except Exception as e:
        print("读不了令牌服务的文件 %s: %r" % (path, e))
        return 2
    lock = ts._FixLock()
    try:
        lock.__enter__()
    except Exception as e:
        print("位置记录文件加不上锁: %r" % (e,))
        return 2
    try:
        try:
            d = ts._fix_load()
        except Exception as e:
            print("位置记录文件读不出来: %r" % (e,))
            return 2
        if argv[0] == "list":
            gids = sorted(d["records"])
            if len(argv) == 2:
                if argv[1] not in d["records"]:
                    print("没有 %s 这台桩的记录" % argv[1])
                    return 1
                gids = [argv[1]]
            if not gids:
                print("还没有任何记录(%s 不存在或为空)" % ts.FIXES_FILE)
            for gid in gids:
                recs = d["records"][gid]
                if not recs:
                    print("%s  没有记录" % gid)
                    continue
                groups = ts._fix_groups(recs)
                s = ts._fix_summary(recs)
                print("%s  采用的位置 %.6f, %.6f  最多的一组 %d 条, 第二多的一组 %d 条, 其余共 %d 条(离得最远约 %.0f 米)" % (
                    gid, s["lat"], s["lng"], s["n"], s["second"], s["others"], s["farM"]))
                print("   这一组里的名字: %s" % ("、".join(s["names"]) or "(都没有署名)"))
                for k, r in enumerate(recs):
                    grp = next(i for i, g in enumerate(groups) if k in g)
                    tag = "采用" if grp == 0 else "第 %d 组, 不采用" % (grp + 1)
                    print("   %3d  %s  %.6f, %.6f  精度 %2.0f 米  %-14s %s" % (
                        k, when(r[0]), r[1], r[2], r[3], r[4] or "(未署名)", tag))
        else:
            gid, idx = argv[1], argv[2]
            recs = d["records"].get(gid)
            if recs is None:
                print("没有 %s 这台桩的记录" % gid)
                return 1
            try:
                idx = int(idx)
                r = recs[idx]
            except (ValueError, IndexError):
                print("%s 没有序号 %s 这一条(共 %d 条, 序号从 0 开始; 先运行 list 看)" % (gid, argv[2], len(recs)))
                return 1
            del recs[idx]
            if not recs:
                del d["records"][gid]
            try:
                ts._fix_save(d)
            except Exception as e:
                print("位置记录没有写进磁盘, 没有删除: %r" % (e,))
                return 2
            print("已删除 %s 的第 %d 条: %s  %.6f, %.6f  精度 %.0f 米  %s" % (
                gid, idx, when(r[0]), r[1], r[2], r[3], r[4] or "(未署名)"))
    finally:
        lock.__exit__(None, None, None)
    return 0


sys.exit(main(sys.argv[1:]))
