# -*- coding: utf-8 -*-
"""把 0x0080 读分支从 if(CRC) 块外移到块内。

原工程 Read_Sense 的每个寄存器分支都在 if((RX1_Buffer[6]==...)&&(...)) 的
大括号内部，只有 CRC 校验通过才应答。上一版脚本用 rs_end-1 定位，插到了
该 if 的收尾 } 之后，即块外。
"""
import pathlib
import sys

SRC = pathlib.Path(r"D:\1\1university\31\RFID实验\课设\firmware\lock_node\src\main.c")
lines = SRC.read_text(encoding="gb18030").splitlines(keepends=True)

anchor_text = "课程设计新增：读 0x0080 起的配置寄存器"
starts = [i for i, l in enumerate(lines) if anchor_text in l]
if len(starts) != 1:
    print("ABORT: 锚点匹配 %d 次（应为 1）" % len(starts))
    sys.exit(1)
blk_start = starts[0]
if "/*" not in lines[blk_start]:
    print("ABORT: 锚点行不是注释开始: %r" % lines[blk_start])
    sys.exit(1)

depth = 0
opened = False
blk_end = None
for k in range(blk_start, len(lines)):
    depth += lines[k].count("{") - lines[k].count("}")
    if "{" in lines[k]:
        opened = True
    if opened and depth == 0:
        blk_end = k
        break
if blk_end is None:
    print("ABORT: 块未闭合")
    sys.exit(1)
print("新分支块：第 %d 至 %d 行" % (blk_start + 1, blk_end + 1))

j = blk_start - 1
while j >= 0 and lines[j].strip() == "":
    j -= 1
if lines[j].rstrip("\r\n") != "\t}":
    print("ABORT: 向上找到的收尾不是单 tab 的 }: %r" % lines[j])
    sys.exit(1)
print("if(CRC) 收尾在：第 %d 行" % (j + 1))

block = lines[blk_start:blk_end + 1]
tail_blank = []
del lines[blk_start:blk_end + 1]
while blk_start < len(lines) and lines[blk_start].strip() == "":
    tail_blank.append(lines.pop(blk_start))

lines[j:j] = block + ["\n"]
print("已移动 %d 行到第 %d 行之前" % (len(block), j + 1))

SRC.write_text("".join(lines), encoding="gb18030")
print("写入完成，文件行数 %d" % "".join(lines).count("\n"))
