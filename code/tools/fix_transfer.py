# -*- coding: utf-8 -*-
"""删除 ComWalletPay / ComWalletTop 中重复的 PcdTransfer 调用。

PcdValue() 内部已含 DECREMENT/INCREMENT + 传值 + TRANSFER 三段
（见 ISO14443A.C 的 PcdValue 定义），原固件 ComM1Decrement 也只调它一个函数。
重复 Transfer 时卡上没有待写入的值，会返回错误并把卡逐出 ACTIVE 态。
"""
import pathlib
import sys

SRC = pathlib.Path(r"D:\1\1university\31\RFID实验\课设\firmware\hf_node\MAIN.C")

PAIRS = [
    (
        "    g_cSt = PcdValue(PICC_DECREMENT, g_cBlockNo, g_cReceBuf);\n"
        "    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }\n"
        "\n"
        "    g_cSt = PcdTransfer(g_cBlockNo);\n"
        "    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }\n"
        "\n"
        "    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);\n",

        "    g_cSt = PcdValue(PICC_DECREMENT, g_cBlockNo, g_cReceBuf);\n"
        "    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }\n"
        "\n"
        "    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);\n",
    ),
    (
        "    g_cSt = PcdValue(PICC_INCREMENT, g_cBlockNo, g_cReceBuf);\n"
        "    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }\n"
        "\n"
        "    g_cSt = PcdTransfer(g_cBlockNo);\n"
        "    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }\n"
        "\n"
        "    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);\n",

        "    g_cSt = PcdValue(PICC_INCREMENT, g_cBlockNo, g_cReceBuf);\n"
        "    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }\n"
        "\n"
        "    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);\n",
    ),
]

text = SRC.read_text(encoding="gb18030")
orig_len = len(text)
for i, (old, new) in enumerate(PAIRS, 1):
    n = text.count(old)
    if n != 1:
        print("ABORT: 第 %d 处匹配 %d 次（应为 1），未改动任何内容" % (i, n))
        sys.exit(1)
    text = text.replace(old, new)

SRC.write_text(text, encoding="gb18030")
print("已删除 2 处重复 PcdTransfer 调用")
print("字符数 %d -> %d（减少 %d）" % (orig_len, len(text), orig_len - len(text)))
print("剩余 PcdTransfer 出现次数: %d" % text.count("PcdTransfer("))
