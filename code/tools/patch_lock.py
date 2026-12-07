# -*- coding: utf-8 -*-
"""
lock_node 改造：可配置开锁时长 + 开锁次数掉电保存

每一步都断言锚点唯一，不符即中止且不写文件。
读入后 CRLF 归一为 LF，写回时还原。
"""
import io
import sys

SRC = r"D:\1\1university\31\RFID实验\课设\firmware\lock_node\src\main.c"
ENC = "gbk"


def load():
    with io.open(SRC, "r", encoding=ENC, newline="") as f:
        return f.read().replace("\r\n", "\n")


def save(text):
    with io.open(SRC, "w", encoding=ENC, newline="") as f:
        f.write(text.replace("\n", "\r\n"))


def anchor(text, needle, label):
    n = text.count(needle)
    if n != 1:
        print("ABORT: anchor '%s' matched %d times" % (label, n))
        sys.exit(1)
    return text.index(needle)


def insert_before(text, needle, block, label):
    i = anchor(text, needle, label)
    return text[:i] + block + text[i:]


def insert_after(text, needle, block, label):
    i = anchor(text, needle, label)
    return text[:i + len(needle)] + block + text[i + len(needle):]


text = load()
print("原始行数 %d" % text.count("\n"))

# 1 全局变量
text = insert_after(
    text,
    "uchar   xdata mbus_Sendbuf[255];",
    """

/* 课程设计新增：开锁参数，存在 EEPROM 扇区 1（0x0200 起）。
   扇区 0（0x0000 起）已有节点地址与传感器缓冲，两者不重叠。
   STC12C5A60S2 每扇区 512 字节，擦 0x0200 不影响 0x0000。
   布局：0 魔数，1 版本，2-3 开锁时长(ms)，4-5 开锁次数 */
#define CFG_BASE      0x0200
#define CFG_LEN       16
#define CFG_MAGIC     0xA5
#define CFG_DEF_MS    2000

uchar xdata cfg_buf[CFG_LEN];""",
    "mbus_Sendbuf",
)

# 2 原型
text = insert_after(
    text,
    "void Write_Sense(void);",
    """

void cfg_load(void);
void cfg_save(void);
uint cfg_get_ms(void);
uint cfg_get_count(void);
void cfg_inc_count(void);""",
    "Write_Sense prototype",
)

# 3 配置函数
cfg_funcs = """/*
 * 读配置到 cfg_buf。首次上电或魔数不符时写入默认值。
 */
void cfg_load(void)
{
    uchar i;

    EEPROM_read_n(CFG_BASE, cfg_buf, CFG_LEN);
    if(cfg_buf[0] != CFG_MAGIC)
    {
        for(i = 0; i < CFG_LEN; i++) { cfg_buf[i] = 0x00; }
        cfg_buf[0] = CFG_MAGIC;
        cfg_buf[1] = 0x01;
        cfg_buf[2] = (uchar)(CFG_DEF_MS & 0xFF);
        cfg_buf[3] = (uchar)((CFG_DEF_MS >> 8) & 0xFF);
        cfg_buf[4] = 0x00;
        cfg_buf[5] = 0x00;
        EEPROM_SectorErase(CFG_BASE);
        EEPROM_write_n(CFG_BASE, cfg_buf, CFG_LEN);
    }
}

/*
 * 整块回写，先擦后写，一次扇区操作。
 */
void cfg_save(void)
{
    EEPROM_SectorErase(CFG_BASE);
    EEPROM_write_n(CFG_BASE, cfg_buf, CFG_LEN);
}

/*
 * 开锁保持时长，单位毫秒。为 0 时回落到默认值。
 */
uint cfg_get_ms(void)
{
    uint v;
    v = ((uint)cfg_buf[3] << 8) | (uint)cfg_buf[2];
    if(v == 0) { v = CFG_DEF_MS; }
    return v;
}

/*
 * 开锁次数。
 */
uint cfg_get_count(void)
{
    return ((uint)cfg_buf[5] << 8) | (uint)cfg_buf[4];
}

/*
 * 开锁次数加一后整块回写。
 */
void cfg_inc_count(void)
{
    uint v;
    v = cfg_get_count();
    v++;
    cfg_buf[4] = (uchar)(v & 0xFF);
    cfg_buf[5] = (uchar)((v >> 8) & 0xFF);
    cfg_save();
}

"""
text = insert_before(text, "void Write_Sense(void)\n{", cfg_funcs, "Write_Sense definition")

# 4 启动加载
text = insert_after(
    text,
    "EEPROM_read_n(0x0000,mbus_buffer,255);",
    "\n\tcfg_load();",
    "boot EEPROM_read_n",
)

# 5 读寄存器 0x0080
read80 = """\t         /* 课程设计新增：读 0x0080 起的配置寄存器。
\t            返回 6 字节：时长 2、次数 2、版本 2 */
\t         if(RX1_Buffer[0x03] == 0x80)
\t         {
\t             mbus_Sendbuf[2] = cfg_buf[2];
\t             mbus_Sendbuf[3] = cfg_buf[3];
\t             mbus_Sendbuf[4] = cfg_buf[4];
\t             mbus_Sendbuf[5] = cfg_buf[5];
\t             mbus_Sendbuf[6] = cfg_buf[1];
\t             mbus_Sendbuf[7] = 0x00;

\t             mbus_Sendbuf[0] = mbus_buffer[1];
\t             mbus_Sendbuf[1] = 0x03;

\t             Crc_return_data = cal_crc(mbus_Sendbuf, 8);
\t             Crc_buf[0] = ((Crc_return_data >> 8) & 0xff);
\t             Crc_buf[1] = (Crc_return_data & 0xff);
\t             mbus_Sendbuf[8] = Crc_buf[1];
\t             mbus_Sendbuf[9] = Crc_buf[0];

\t             if(mbus_buffer[0x02] == 0x01)
\t             {
\t                 halRfSendPacket(mbus_Sendbuf, 10);
\t             }
\t             else
\t             {
\t                 for(i = 0; i < 10; i++)
\t                 {
\t                     Uart1_TxByte(mbus_Sendbuf[i]);
\t                 }
\t             }
\t         }

"""
text = insert_before(text, "\t         if(RX1_Buffer[0x03] == 0x50)", read80, "0x50 read branch")

# 6 写寄存器 0x0080 与 0x0081
write80 = """\t         /* 课程设计新增：写 0x0080 开锁时长，2 字节，低位在前。
\t             全 0 视为非法，回落默认值。 */
\t         if(RX1_Buffer[0x03] == 0x80)
\t         {
\t             cfg_buf[2] = RX1_Buffer[0x07];
\t             cfg_buf[3] = RX1_Buffer[0x08];
\t             if((cfg_buf[2] == 0) && (cfg_buf[3] == 0))
\t             {
\t                 cfg_buf[2] = (uchar)(CFG_DEF_MS & 0xFF);
\t                 cfg_buf[3] = (uchar)((CFG_DEF_MS >> 8) & 0xFF);
\t             }
\t             cfg_save();

\t             if(mbus_buffer[0x02] == 0x01)
\t             {
\t                 halRfSendPacket(RX1_Buffer, 11);
\t             }
\t             else
\t             {
\t                 for(i = 0; i < 11; i++)
\t                 {
\t                     Uart1_TxByte(RX1_Buffer[i]);
\t                 }
\t             }
\t         }

\t         /* 课程设计新增：写 0x0081 开锁次数，用于现场清零 */
\t         if(RX1_Buffer[0x03] == 0x81)
\t         {
\t             cfg_buf[4] = RX1_Buffer[0x07];
\t             cfg_buf[5] = RX1_Buffer[0x08];
\t             cfg_save();

\t             if(mbus_buffer[0x02] == 0x01)
\t             {
\t                 halRfSendPacket(RX1_Buffer, 11);
\t             }
\t             else
\t             {
\t                 for(i = 0; i < 11; i++)
\t                 {
\t                     Uart1_TxByte(RX1_Buffer[i]);
\t                 }
\t             }
\t         }

"""
text = insert_before(text, "\t\t\t if(RX1_Buffer[0x03] == 0x4A)", write80, "0x4A write branch")

# 7 继电器分支改用配置时长
old_relay = "\t\t        Relay = 1;\t\n\t\t\t\tdelay_ms(2000);\t\n\t\t\t\tRelay = 0;"
new_relay = """\t\t        Relay = 1;
\t\t\t\t/* 课程设计改动：保持时长由寄存器 0x0080 决定。
\t\t\t\t   原固件写死 delay_ms(2000)，约 2 秒。
\t\t\t\t   delay_ms 形参是 unsigned char，超过 255 会截断，
\t\t\t\t   因此按时长分段调用，每段不超过 200 ms。 */
\t\t\t\t{
\t\t\t\t    uint hold;
\t\t\t\t    hold = cfg_get_ms();
\t\t\t\t    while(hold > 200)
\t\t\t\t    {
\t\t\t\t        delay_ms(200);
\t\t\t\t        hold -= 200;
\t\t\t\t    }
\t\t\t\t    if(hold > 0) { delay_ms((uchar)hold); }
\t\t\t\t}
\t\t\t\tcfg_inc_count();
\t\t\t\tRelay = 0;"""
i = anchor(text, old_relay, "relay hold delay")
text = text[:i] + new_relay + text[i + len(old_relay):]

save(text)

after = load()
checks = [
    ("cfg_buf", "uchar xdata cfg_buf[CFG_LEN];", 1),
    ("cfg_load 原型+定义", "void cfg_load(void)", 2),
    ("cfg_save 原型+定义", "void cfg_save(void)", 2),
    ("cfg_inc_count 原型+定义", "void cfg_inc_count(void)", 2),
    ("启动加载调用", "cfg_load();\n\tUart1_String", 1),
    ("读 0x0080", "if(RX1_Buffer[0x03] == 0x80)\n\t         {\n\t             mbus_Sendbuf[2]", 1),
    ("写 0x0081", "if(RX1_Buffer[0x03] == 0x81)", 1),
    ("继电器用配置", "hold = cfg_get_ms();", 1),
    ("开锁后计数", "cfg_inc_count();\n\t\t\t\tRelay = 0;", 1),
    ("写死 2000 已移除", "delay_ms(2000)", 0),
]
ok = True
for label, needle, expect in checks:
    n = after.count(needle)
    if n != expect:
        ok = False
    print("%-26s 期望 %d 实际 %d  %s" % (label, expect, n, "OK" if n == expect else "注意"))
print("最终行数 %d" % after.count("\n"))
print("结果 %s" % ("全部符合" if ok else "有偏差"))
sys.exit(0 if ok else 1)
