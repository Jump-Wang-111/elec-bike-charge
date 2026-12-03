import os

names = []
for root, _, fs in os.walk("rt_test/x.dir"):
    for n in fs:
        p = os.path.join(root, n)
        rel = "/" + os.path.relpath(p, "rt_test/x.dir").replace(os.sep, "/")
        names.append(rel)
print("文件数:", len(names), " 去重后:", len(set(names)))
calc = sum(4 + len(n.encode()) + 8 for n in names)
print("sum计算 =", calc)
odd = [n for n in names if not n.isascii()]
print("非ASCII名字:", odd[:5], "共", len(odd))
# 名字里是否有反斜杠残留或异常
weird = [n for n in names if "\\" in n or n.count("/") > 6]
print("异常路径:", weird[:5])
# 每个名字的str长度 vs utf8字节长度差异总量
diff = sum(len(n.encode()) - len(n) for n in names)
print("utf8与str长度差合计:", diff)
