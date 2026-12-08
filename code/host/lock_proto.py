# -*- coding: utf-8 -*-
"""
lock_node 帧协议：Modbus RTU，与固件 Write_Sense / Read_Sense 对齐

帧格式取自固件 cal_crc 的调用方式与已有分支，非推测：

  读寄存器  主机  <从机号> 03 <起始高> <起始低> <数量高> <数量低> <CRC 低> <CRC 高>
            从机  <从机号> 03 <字节数> <数据…> <CRC 低> <CRC 高>

  写寄存器  主机  <从机号> 10 <起始高> <起始低> <数量高> <数量低> <字节数> <数据…> <CRC 低> <CRC 高>
            从机  <从机号> 10 <起始高> <起始低> <数量高> <数量低> <CRC 低> <CRC 高>

CRC：CRC-16/MODBUS，多项式 0xA001 反射，初值 0xFFFF，低位先发。
  与固件 crc.c 的 cal_crc 一致，对从机号到最后一个数据字节计算。

本课设新增的寄存器：
  0x0080  开锁保持时长，单位毫秒，只写 2 字节，全 0 视为非法
  0x0081  开锁次数，2 字节，写 0 即清零
  读 0x0080 一次返回 6 字节：时长 2、次数 2、版本 2

已有寄存器（实训 1 使用）：0x0000 至 0x0003 节点地址，由 FF 30 开头的专用帧配置。
"""

if __package__:
    from .rfid_proto import _xor
else:
    from rfid_proto import _xor


def crc16(buf):
    """CRC-16/MODBUS，与固件 cal_crc 同参数。"""
    crc = 0xFFFF
    for b in buf:
        crc ^= b
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def _with_crc(body):
    c = crc16(body)
    return bytes(body) + bytes([c & 0xFF, (c >> 8) & 0xFF])


def build_read(slave, start, count):
    """读保持寄存器。"""
    return _with_crc(bytes([slave, 0x03,
                            (start >> 8) & 0xFF, start & 0xFF,
                            (count >> 8) & 0xFF, count & 0xFF]))


def build_unlock(slave):
    """
    开锁帧，写寄存器 0x0078，数据固定 00 01。

    固件 0x78 分支的判定是 RX1_Buffer[8] == 0x01 则驱动继电器，
    因此数据第 2 字节必须是 01，与实训 1 的 APP 帧
    0C 10 00 78 00 01 02 00 01 35 78 一致。这里的 00 01 是动作触发位，
    不参与保持时长的计算，时长由寄存器 0x0080 单独给出。
    """
    return _with_crc(bytes([slave, 0x10, 0x00, 0x78, 0x00, 0x01, 0x02, 0x00, 0x01]))


def build_write(slave, start, values):
    """
    写多个寄存器，values 为寄存器值列表，每个占两字节低位在前。

    字节序由固件决定：Write_Sense 把 RX1_Buffer[7] 存入 cfg_buf[2]、
    RX1_Buffer[8] 存入 cfg_buf[3]，而 cfg_get_ms 按 (cfg_buf[3]<<8)|cfg_buf[2]
    还原，因此寄存器值必须先低字节、后高字节。800 ms 实测帧为 20 03。
    """
    payload = bytearray()
    for v in values:
        payload.append(v & 0xFF)
        payload.append((v >> 8) & 0xFF)
    body = bytes([slave, 0x10,
                  (start >> 8) & 0xFF, start & 0xFF,
                  (len(values) >> 8) & 0xFF, len(values) & 0xFF,
                  len(payload)]) + bytes(payload)
    return _with_crc(body)


def parse_response(frame, expect_slave=None):
    """
    解析从机应答，返回 (从机号, 功能码, 数据)。

    功能码 0x03 的数据区为字节数加内容；0x10 的应答只有四字节地址与数量。
    异常应答功能码最高位置 1，直接抛出并把异常码带出来。
    """
    if len(frame) < 5:
        raise ValueError("帧长度不足 %d 字节" % len(frame))

    c = crc16(frame[:-2])
    if frame[-2] != (c & 0xFF) or frame[-1] != ((c >> 8) & 0xFF):
        raise ValueError("CRC 不符 计算 %04X 帧内 %02X%02X" % (c, frame[-1], frame[-2]))

    slave = frame[0]
    func = frame[1]
    if expect_slave is not None and slave != expect_slave:
        raise ValueError("从机号不符 期望 %02X 实际 %02X" % (expect_slave, slave))

    if func & 0x80:
        raise ValueError("从机异常应答 功能码 %02X 异常码 %02X" % (func, frame[2]))

    if func == 0x03:
        n = frame[2]
        if len(frame) != 3 + n + 2:
            raise ValueError("读应答长度不符 声明 %d 实际 %d" % (n, len(frame) - 5))
        return slave, func, bytes(frame[3:3 + n])

    if func == 0x10:
        if len(frame) == 8:
            return slave, func, bytes(frame[2:6])
        if len(frame) == 11:
            return slave, func, bytes(frame[2:6])
        raise ValueError("写应答长度应为 8 或 11 实际 %d" % len(frame))

    raise ValueError("未知功能码 %02X" % func)


def parse_write_response(frame, slave, start, count):
    """
    校验一条写寄存器应答是否与原请求匹配。

    兼容标准 Modbus 写应答（8 字节）和实验箱固件的整帧回显（11 字节）。
    必须同时满足：CRC 正确、从机号一致、功能码 0x10、起始寄存器一致、
    寄存器数量一致。返回 (从机号, 起始寄存器, 数量)。
    """
    frame = bytes(frame)
    if len(frame) not in (8, 11):
        raise ValueError("写应答长度应为 8 或 11，实际 %d" % len(frame))
    c = crc16(frame[:-2])
    if frame[-2] != (c & 0xFF) or frame[-1] != ((c >> 8) & 0xFF):
        raise ValueError("写应答 CRC 不符")
    if frame[0] != slave:
        raise ValueError("写应答从机号 %02X 与请求 %02X 不符" % (frame[0], slave))
    if frame[1] != 0x10:
        raise ValueError("写应答功能码 %02X 不是 0x10" % frame[1])
    got_start = (frame[2] << 8) | frame[3]
    got_count = (frame[4] << 8) | frame[5]
    if got_start != start:
        raise ValueError("写应答寄存器 %04X 与请求 %04X 不符"
                         % (got_start, start))
    if got_count != count:
        raise ValueError("写应答数量 %d 与请求 %d 不符" % (got_count, count))
    return frame[0], got_start, got_count


def regs_from_bytes(buf):
    """
    把读应答的数据区按两字节一寄存器解析成整数列表，低位在前。

    实测应答 0C 03 06 D0 07 00 00 01 00 表示时长 2000 ms、次数 0、版本 1，
    与 Read_Sense 中 mbus_Sendbuf[3]=cfg_buf[2]（低字节）的顺序一致。
    """
    if len(buf) % 2:
        raise ValueError("数据字节数为奇数 %d" % len(buf))
    return [buf[i] | (buf[i + 1] << 8) for i in range(0, len(buf), 2)]


def selftest():
    cases = []

    # CRC 参考值：01 03 00 00 00 01 的 CRC 为 0x0A84，低位先发得 84 0A
    cases.append(("CRC 参考向量", "%04X" % crc16(bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01])), "0A84"))
    cases.append(("CRC 空数据", "%04X" % crc16(b""), "FFFF"))

    f = build_read(0x0C, 0x0080, 3)
    want = "0C 03 00 80 00 03 " + "%02X %02X" % (crc16(bytes([0x0C, 0x03, 0x00, 0x80, 0x00, 0x03])) & 0xFF,
                                                 crc16(bytes([0x0C, 0x03, 0x00, 0x80, 0x00, 0x03])) >> 8)
    cases.append(("读 0x0080 组帧", " ".join("%02X" % b for b in f), want))

    f = build_write(0x0C, 0x0080, [800])
    cases.append(("写 800 ms 整帧",
                  " ".join("%02X" % b for b in f),
                  "0C 10 00 80 00 01 02 20 03 B8 C1"))

    f = build_unlock(0x0C)
    cases.append(("开锁帧对齐实训 1 APP",
                  " ".join("%02X" % b for b in f),
                  "0C 10 00 78 00 01 02 00 01 35 78"))

    f = build_write(0x0C, 0x0081, [0])
    cases.append(("清计数整帧",
                  " ".join("%02X" % b for b in f),
                  "0C 10 00 81 00 01 02 00 00 E0 D1"))

    read = bytes([0x0C, 0x03, 0x06, 0xD0, 0x07, 0x00, 0x00, 0x01, 0x00])
    read = _with_crc(read)
    slave, func, data = parse_response(read)
    cases.append(("解析读应答 数据", " ".join("%02X" % b for b in data), "D0 07 00 00 01 00"))
    cases.append(("解析读应答 寄存器", str(regs_from_bytes(data)), "[2000, 0, 1]"))

    read = _with_crc(bytes([0x0C, 0x03, 0x06, 0x20, 0x03, 0x01, 0x00, 0x01, 0x00]))
    slave, func, data = parse_response(read)
    cases.append(("改时长后 寄存器", str(regs_from_bytes(data)), "[800, 1, 1]"))

    write = _with_crc(bytes([0x0C, 0x10, 0x00, 0x80, 0x00, 0x01]))
    slave, func, data = parse_response(write)
    cases.append(("解析写应答 地址", " ".join("%02X" % b for b in data), "00 80 00 01"))

    cases.append(("标准写应答匹配请求",
                  str(parse_write_response(write, 0x0C, 0x0080, 1)),
                  "(12, 128, 1)"))
    echo = build_unlock(0x0C)
    cases.append(("实验箱整帧回显匹配请求",
                  str(parse_write_response(echo, 0x0C, 0x0078, 1)),
                  "(12, 120, 1)"))
    wrong_reg = _with_crc(bytes([0x0C, 0x10, 0x00, 0x80, 0x00, 0x01]))
    try:
        parse_write_response(wrong_reg, 0x0C, 0x0078, 1)
        cases.append(("寄存器不符应抛错", "未抛", "抛出"))
    except ValueError:
        cases.append(("寄存器不符应抛错", "抛出", "抛出"))
    wrong_count = _with_crc(bytes([0x0C, 0x10, 0x00, 0x78, 0x00, 0x02]))
    try:
        parse_write_response(wrong_count, 0x0C, 0x0078, 1)
        cases.append(("数量不符应抛错", "未抛", "抛出"))
    except ValueError:
        cases.append(("数量不符应抛错", "抛出", "抛出"))
    wrong_slave = _with_crc(bytes([0x0D, 0x10, 0x00, 0x78, 0x00, 0x01]))
    try:
        parse_write_response(wrong_slave, 0x0C, 0x0078, 1)
        cases.append(("从机号不符应抛错", "未抛", "抛出"))
    except ValueError:
        cases.append(("从机号不符应抛错", "抛出", "抛出"))
    wrong_func = _with_crc(bytes([0x0C, 0x03, 0x00, 0x78, 0x00, 0x01]))
    try:
        parse_write_response(wrong_func, 0x0C, 0x0078, 1)
        cases.append(("功能码不符应抛错", "未抛", "抛出"))
    except ValueError:
        cases.append(("功能码不符应抛错", "抛出", "抛出"))

    err = _with_crc(bytes([0x0C, 0x83, 0x02]))
    try:
        parse_response(err)
        cases.append(("异常应答应抛错", "未抛", "抛出"))
    except ValueError:
        cases.append(("异常应答应抛错", "抛出", "抛出"))

    bad = bytearray(read)
    bad[-1] ^= 0xFF
    try:
        parse_response(bytes(bad))
        cases.append(("坏 CRC 应抛错", "未抛", "抛出"))
    except ValueError:
        cases.append(("坏 CRC 应抛错", "抛出", "抛出"))

    passed = 0
    for name, got, want in cases:
        ok = got == want
        passed += ok
        line = "%-24s %s" % (name, "PASS" if ok else "FAIL")
        if not ok:
            line += "   期望 %s 实际 %s" % (want, got)
        print(line)
    print("")
    print("%d / %d 通过" % (passed, len(cases)))
    return passed == len(cases)


if __name__ == "__main__":
    import sys
    sys.exit(0 if selftest() else 1)
