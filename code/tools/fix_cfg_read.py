# -*- coding: utf-8 -*-
"""修正 lock_node 的 0x0080 读配置分支。

问题有两处：
1. 读分支错放在 Write_Sense（功能码 0x10）里。Modbus 读配置走 Read_Sense
   （功能码 0x03），读指令根本到不了那段代码，所以串口一个字节都不回。
2. 应答把 mbus_Sendbuf[2] 当成数据首字节，占掉了 Modbus 应答的字节数位置，
   导致数据整体前移一字节、长度少 1，CRC 也按 8 字节算。

正确应答 11 字节：从机 功能码 字节数 数据6 CRC2。
数据 6 字节依次为 时长低 时长高 次数低 次数高 版本低 版本高。
"""
import pathlib
import sys

SRC = pathlib.Path(r"D:\1\1university\31\RFID实验\课设\firmware\lock_node\src\main.c")
lines = SRC.read_text(encoding="gb18030").splitlines(keepends=True)


def find_func(start_hint, name):
    for i in range(start_hint, len(lines)):
        if lines[i].strip().startswith(name):
            depth = 0
            for k in range(i, len(lines)):
                depth += lines[k].count("{") - lines[k].count("}")
                if k > i and depth == 0:
                    return i, k
    return None, None


# --- 定位 Read_Sense ---
rs_start, rs_end = find_func(800, "void Read_Sense(void)")
if rs_start is None:
    print("ABORT: 未找到 Read_Sense")
    sys.exit(1)
print("Read_Sense: 第 %d 行 到 第 %d 行" % (rs_start + 1, rs_end + 1))

ins_at = rs_end - 1
while ins_at > rs_start and lines[ins_at].strip() == "":
    ins_at -= 1
if lines[ins_at].strip() != "}":
    print("ABORT: Read_Sense 结尾结构不符，跳过空行后是 %r" % lines[ins_at])
    sys.exit(1)
print("插入点：第 %d 行之后（该行内容 %r）" % (ins_at + 1, lines[ins_at]))

NEW_BRANCH = """\
\t         /* 课程设计新增：读 0x0080 起的配置寄存器。
\t            应答 6 字节：时长 2、次数 2、版本 2，均为低位在前。 */
\t         if(RX1_Buffer[0x03] == 0x80)
\t         {
\t             mbus_Sendbuf[0] = mbus_buffer[1];
\t             mbus_Sendbuf[1] = 0x03;
\t             mbus_Sendbuf[2] = 0x06;
\t             mbus_Sendbuf[3] = cfg_buf[2];
\t             mbus_Sendbuf[4] = cfg_buf[3];
\t             mbus_Sendbuf[5] = cfg_buf[4];
\t             mbus_Sendbuf[6] = cfg_buf[5];
\t             mbus_Sendbuf[7] = cfg_buf[1];
\t             mbus_Sendbuf[8] = 0x00;

\t             Crc_return_data = cal_crc(mbus_Sendbuf, 9);
\t             Crc_buf[0] = ((Crc_return_data >> 8) & 0xff);
\t             Crc_buf[1] = (Crc_return_data & 0xff);
\t             mbus_Sendbuf[9]  = Crc_buf[1];
\t             mbus_Sendbuf[10] = Crc_buf[0];

\t             if(mbus_buffer[0x02] == 0x01)
\t             {
\t                 halRfSendPacket(mbus_Sendbuf, 11);
\t             }
\t             else
\t             {
\t                 for(i = 0; i < 11; i++)
\t                 {
\t                     Uart1_TxByte(mbus_Sendbuf[i]);
\t                 }
\t             }
\t         }

"""

# 先插（行号大的），后删（行号小的），避免行号漂移
lines.insert(rs_end - 1, NEW_BRANCH)
print("已在 Read_Sense 末尾插入 0x80 读分支（%d 行）" % NEW_BRANCH.count("\n"))

# --- 定位并删除 Write_Sense 里的错位读分支 ---
ws_start, ws_end = find_func(300, "void Write_Sense(void)")
if ws_start is None:
    print("ABORT: 未找到 Write_Sense")
    sys.exit(1)

marker = "课程设计新增：读 0x0080 起的配置寄存器"
cand = [i for i in range(ws_start, ws_end + 1) if marker in lines[i]]
if len(cand) != 1:
    print("ABORT: Write_Sense 里注释标记匹配 %d 次（应为 1）" % len(cand))
    sys.exit(1)

c_start = cand[0] - 1          # 注释前一行是 /* 的上一行，实际从 cand-1 开始
if "/*" not in lines[c_start]:
    c_start = cand[0]
# 从注释块结束处的 if 开始，找到配对的 }
if_line = None
for i in range(c_start, c_start + 6):
    if "RX1_Buffer[0x03] == 0x80" in lines[i]:
        if_line = i
        break
if if_line is None:
    print("ABORT: 注释后未找到 if 行")
    sys.exit(1)

depth = 0
c_end = None
for k in range(if_line, ws_end + 1):
    depth += lines[k].count("{") - lines[k].count("}")
    if k > if_line and depth == 0:
        c_end = k
        break
if c_end is None:
    print("ABORT: if 块未闭合")
    sys.exit(1)

# 删除范围：注释起始行到块结束行，含其后的一个空行
del_from = c_start
del_to = c_end
while del_to + 1 < len(lines) and lines[del_to + 1].strip() == "":
    del_to += 1
    break

removed = del_to - del_from + 1
del lines[del_from:del_to + 1]
print("已从 Write_Sense 删除错位的读分支：第 %d 至 %d 行，共 %d 行"
      % (del_from + 1, del_from + removed, removed))

SRC.write_text("".join(lines), encoding="gb18030")
print("写入完成，总行数 %d" % len(lines))
