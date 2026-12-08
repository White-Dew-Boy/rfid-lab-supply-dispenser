# -*- coding: utf-8 -*-
"""
hf_node 帧协议：组帧、解帧、校验、字段编解码

帧格式取自实验 6 指导书 3.6 节，基准帧逐条来自原文：

  下发  AA BB <长度 2> <设备号 2> <命令码 2> <数据 N> <校验 1>
  应答  AA BB <长度 2> <设备号 2> <命令码 2> <状态 1> <数据 N> <校验 1>

长度字段含设备号、命令码、状态、数据与校验自身，共 5+N 字节。
命令码低位在前，与 MAIN.C 第 1331 行一致。
数据中等于 0xAA 的字节后补一个 0x00，见指导书第 755 行。

校验有两条规则，均来自实测帧：

  正常帧  校验 = 命令码低 ^ 命令码高 ^ 数据
          寻卡下发 AA BB 06 00 00 00 01 02 52 51：01^02^52=51
          寻卡成功 AA BB 08 00 00 00 01 02 00 04 00 07：01^02^04=07

  错误帧  校验 = 故障码本身，不含命令码
          寻卡失败 AA BB 06 00 00 00 01 02 14 14：若含命令码应为 17
          对应 MAIN.C 第 1274 行 chkdata = g_cIcdevH ^ g_cIcdevL ^ faultcode

固件 AnswerOk 第 1143 行把长度低字节也算进校验，与指导书七条实测帧都不符，
以指导书为准。真机上若发现差值恒等于长度，把 checksum 切到 length 模式。
"""

HEAD1 = 0xAA
HEAD2 = 0xBB
ESCAPE = 0x00

FAULT_TEXT = {
    0: "成功",
    10: "通用错误",
    11: "不支持该命令",
    12: "参数错误",
    13: "无卡",
    14: "非高频机站",
    20: "未探测到标签",
    21: "防冲突失败",
    22: "密钥验证失败",
    23: "读块失败",
    24: "写块失败",
    29: "射频应答异常",
}

CMD_ANT_SELECT = 0x11FF
CMD_REQUEST = 0x0201
CMD_ANTICOLL = 0x0202


def _escape(payload):
    out = bytearray()
    for b in payload:
        out.append(b)
        if b == HEAD1:
            out.append(ESCAPE)
    return bytes(out)


def _unescape(buf, start, end):
    out = bytearray()
    i = start
    while i < end:
        out.append(buf[i])
        if buf[i] == HEAD1 and i + 1 < end and buf[i + 1] == ESCAPE:
            i += 1
        i += 1
    return bytes(out)


def _xor(seq):
    v = 0
    for b in seq:
        v ^= b
    return v


def build(command, data=b"", icdev=0x0000):
    """组一条下发帧。长度含校验位，校验为命令码与数据的异或。"""
    body = bytes([icdev & 0xFF, (icdev >> 8) & 0xFF,
                  command & 0xFF, (command >> 8) & 0xFF]) + bytes(data)
    chk = _xor(body)
    length = len(body) + 1
    head = bytes([HEAD1, HEAD2, length & 0xFF, (length >> 8) & 0xFF])
    return head + _escape(body) + bytes([chk])


def parse(frame, checksum="auto"):
    """
    解析应答帧，返回 (命令码, 状态, 数据, 命中的校验规则)。

    长度字段按转义前的逻辑字节计，含设备号、命令码、状态、数据与校验。
    实际传输时数据里每个 0xAA 后会补一个 0x00，因此帧的实际长度可能大于
    4+length，必须按转义规则逐个消费，不能用 4+length 直接定位校验位。
    """
    if len(frame) < 10:
        raise ValueError("帧长度不足 %d 字节" % len(frame))
    if frame[0] != HEAD1 or frame[1] != HEAD2:
        raise ValueError("帧头不符 %02X %02X" % (frame[0], frame[1]))

    length = frame[2] | (frame[3] << 8)
    if length < 6:
        raise ValueError("长度字段 %d 过小" % length)

    body = bytearray()
    i = 4
    while len(body) < length and i < len(frame):
        body.append(frame[i])
        if frame[i] == HEAD1 and i + 1 < len(frame) and frame[i + 1] == ESCAPE:
            i += 1
        i += 1

    if len(body) < length:
        raise ValueError("负载不足，长度字段 %d 实收 %d" % (length, len(body)))

    chk = body[length - 1]
    body = bytes(body[:length - 1])

    command = body[2] | (body[3] << 8)
    status = body[4]
    data = body[5:]

    by_cmd = _xor(body)
    by_len = by_cmd ^ (length & 0xFF)

    if checksum == "cmd":
        if chk != by_cmd:
            raise ValueError("校验不符 期望 %02X 帧内 %02X" % (by_cmd, chk))
        rule = "cmd"
    elif checksum == "fault":
        if chk != status:
            raise ValueError("校验不符 期望 %02X 帧内 %02X" % (status, chk))
        rule = "fault"
    elif checksum == "length":
        if chk != by_len:
            raise ValueError("校验不符 期望 %02X 帧内 %02X" % (by_len, chk))
        rule = "length"
    else:
        if chk == by_cmd:
            rule = "cmd"
        elif chk == status and status != 0:
            rule = "fault"
        elif chk == by_len:
            rule = "length"
        else:
            raise ValueError("校验不符 cmd=%02X status=%02X len=%02X 帧内 %02X"
                             % (by_cmd, status, by_len, chk))

    return command, status, data, rule


def build_ant_select(channel):
    """
    多路高频节点选路，命令码 0x11FF，负载为 1 字节通道号。

    组帧后形如 AA BB 06 00 00 00 FF 11 <通道> <校验>，与实训 5 固件
    MAIN.C 的 0x11FF 分支和 antsel() 回显格式一致。
    """
    channel = int(channel)
    if not 1 <= channel <= 8:
        raise ValueError("高频通道号须为 1 至 8，当前为 %d" % channel)
    return build(CMD_ANT_SELECT, bytes([channel]))


def parse_ant_select(frame, channel):
    """
    解析实训 5 多路固件的选路应答，返回已选通道号。

    该应答不是通用 AnswerOk 帧，没有状态字节，形如
        AA BB 06 00 00 00 FF 11 <回显通道> <回显请求校验>
    其中最后一字节是请求帧的校验值（00^00^FF^11^通道），不是应答校验。
    因此这里按专用格式核对长度、设备号、命令码、通道和回显字节。
    """
    frame = bytes(frame)
    channel = int(channel)
    if len(frame) != 10:
        raise ValueError("选路应答长度应为 10，实际 %d" % len(frame))
    if frame[0] != HEAD1 or frame[1] != HEAD2:
        raise ValueError("选路应答帧头不符 %02X %02X" % (frame[0], frame[1]))
    length = frame[2] | (frame[3] << 8)
    if length != 6:
        raise ValueError("选路应答长度字段应为 6，实际 %d" % length)
    if frame[4:8] != bytes([0x00, 0x00, CMD_ANT_SELECT & 0xFF,
                            (CMD_ANT_SELECT >> 8) & 0xFF]):
        raise ValueError("选路应答设备号或命令码不符")
    if frame[8] != channel:
        raise ValueError("选路应答通道 %d 与请求 %d 不符" % (frame[8], channel))
    echo = _xor(bytes([0x00, 0x00, CMD_ANT_SELECT & 0xFF,
                       (CMD_ANT_SELECT >> 8) & 0xFF, channel]))
    if frame[9] != echo:
        raise ValueError("选路应答回显校验 %02X 与请求 %02X 不符"
                         % (frame[9], echo))
    return channel


def fault_text(code):
    return FAULT_TEXT.get(code, "未知故障码 %d" % code)


def _h(s):
    return bytes.fromhex(s.replace(" ", ""))


def _fmt(buf):
    return " ".join("%02X" % b for b in buf)


def selftest():
    cases = []

    for name, hexstr in [
        ("下发寻卡", "AA BB 06 00 00 00 01 02 52 51"),
        ("下发波特率", "AA BB 06 00 00 00 01 01 01 01"),
    ]:
        b = _h(hexstr)
        cmd = b[6] | (b[7] << 8)
        cases.append((name + " 组帧", _fmt(build(cmd, b[8:-1])), _fmt(b)))

    for name, hexstr, cmd_want, st_want, data_want, rule_want in [
        ("寻卡成功", "AA BB 08 00 00 00 01 02 00 04 00 07", 0x0201, 0, "04 00", "cmd"),
        ("寻卡失败", "AA BB 06 00 00 00 01 02 14 14", 0x0201, 20, "", "fault"),
        ("防冲突", "AA BB 0A 00 00 00 02 02 00 4A FA 72 04 C6", 0x0202, 0, "4A FA 72 04", "cmd"),
    ]:
        cmd, st, data, rule = parse(_h(hexstr))
        cases.append((name + " 命令码", "%04X" % cmd, "%04X" % cmd_want))
        cases.append((name + " 状态", str(st), str(st_want)))
        cases.append((name + " 数据", _fmt(data), data_want))
        cases.append((name + " 校验规则", rule, rule_want))

    cases.append(("含 0xAA 仍可解析", _roundtrip(), "True"))

    for channel in (1, 2, 8):
        frame = build_ant_select(channel)
        cases.append(("选路帧通道 %d" % channel,
                      " ".join("%02X" % b for b in frame),
                      "AA BB 06 00 00 00 FF 11 %02X %02X"
                      % (channel, _xor(bytes([0x00, 0x00, 0xFF, 0x11, channel])))))
        # 实训固件把请求原样回显，取前 10 字节即为应答
        cases.append(("选路应答解析 %d" % channel,
                      str(parse_ant_select(frame[:10], channel)), str(channel)))

    bad = bytearray(build_ant_select(2)[:10])
    bad[8] = 1
    try:
        parse_ant_select(bytes(bad), 2)
        cases.append(("选路通道不符应抛错", "未抛", "抛出"))
    except ValueError:
        cases.append(("选路通道不符应抛错", "抛出", "抛出"))

    passed = 0
    for name, got, want in cases:
        ok = got == want
        passed += ok
        line = "%-22s %s" % (name, "PASS" if ok else "FAIL")
        if not ok:
            line += "   期望 %s 实际 %s" % (want, got)
        print(line)
    print("")
    print("%d / %d 通过" % (passed, len(cases)))
    return passed == len(cases)


def _roundtrip():
    """
    构造一条数据里含 0xAA 的应答帧，验证逃逸与解帧。
    应答帧比下发帧多一个状态字节，不能拿下发帧来解。
    """
    data = bytes([0xAA, 0x00, 0x2C, 0x01])
    body = bytes([0x00, 0x00, 0x02, 0x02, 0x00]) + data
    chk = _xor(body)
    length = len(body) + 1
    frame = bytes([HEAD1, HEAD2, length & 0xFF, 0x00]) + _escape(body) + bytes([chk])
    try:
        cmd, st, got, rule = parse(frame)
        return str(cmd == CMD_ANTICOLL and st == 0 and got == data and rule == "cmd")
    except ValueError:
        return "False"


if __name__ == "__main__":
    import sys
    sys.exit(0 if selftest() else 1)
