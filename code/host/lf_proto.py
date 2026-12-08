# -*- coding: utf-8 -*-
"""
低频节点协议：125 kHz EM4100 兼容 ID 卡读号

固件依据
  实训 1「门禁控制系统」低频节点代码 T5557-DX2.c：
    串口中断连续收到 FF FF 后取第 3 字节作命令，0x0A 分支读 ID 卡；
    主循环最多尝试 ReadCardNo() 100 次；
    成功发送 IDBuff[0..4] 共 5 字节，失败发送单字节 FF。
    COM_INI() 的 BRT = 0xDC，即 9600-8-N-1。

应答判定
  5 字节       完整卡号，转为大写十六进制并保留前导零
  单个 FF      本轮未读到卡
  不足 5 字节  截短帧，结果不确定
  0 字节       空应答，按链路或协议错误处理
  超过 5 字节  长度异常

卡号第 1 字节可能是 FF，不能把“以 FF 开头”直接当作无卡；只有截止时
仅收到一个 FF 才表示本轮无卡。
"""

REQUEST = bytes([0xFF, 0xFF, 0x0A])
UID_BYTES = 5

STATE_TAG = "tag"
STATE_NO_CARD = "no_card"
STATE_UNCERTAIN = "uncertain"
STATE_ERROR = "error"


def build_request():
    """读 ID 卡命令，固定 FF FF 0A。"""
    return REQUEST


def complete(buf):
    """收到 5 字节即认为本轮应答完整。"""
    return len(buf) >= UID_BYTES


def classify(raw, timed_out=True):
    """
    解释一次低频应答，返回 (state, uid, detail)。

    timed_out 为 False 表示仍在应答截止时间内，不足 5 字节时调用方应继续等待。
    """
    raw = bytes(raw)
    if len(raw) == 0:
        if not timed_out:
            return STATE_UNCERTAIN, None, "尚未收到应答"
        return STATE_ERROR, None, "空应答"
    if len(raw) == UID_BYTES:
        return STATE_TAG, raw.hex().upper(), ""
    if len(raw) == 1 and raw[0] == 0xFF:
        if not timed_out:
            return STATE_UNCERTAIN, None, "已收到 1 字节 FF，等待剩余卡号"
        return STATE_NO_CARD, None, "本轮未读到卡"
    if len(raw) < UID_BYTES:
        if not timed_out:
            return STATE_UNCERTAIN, None, "已收到 %d 字节，等待剩余卡号" % len(raw)
        return STATE_UNCERTAIN, None, "截短帧：仅收到 %d 字节" % len(raw)
    return STATE_ERROR, None, "长度异常：收到 %d 字节" % len(raw)


def _fmt(buf):
    return " ".join("%02X" % b for b in buf)


def selftest():
    cases = []

    cases.append(("请求固定 FF FF 0A", _fmt(build_request()), "FF FF 0A"))

    for name, raw, timed, want_state, want_uid in [
        ("完整卡号", bytes([0x12, 0x34, 0x56, 0x78, 0x9A]), True,
         STATE_TAG, "123456789A"),
        ("前导零卡号", bytes([0x00, 0x01, 0x02, 0x03, 0x04]), True,
         STATE_TAG, "0001020304"),
        ("FF 开头的完整卡号", bytes([0xFF, 0x01, 0x02, 0x03, 0x04]), True,
         STATE_TAG, "FF01020304"),
        ("单字节 FF 无卡", bytes([0xFF]), True, STATE_NO_CARD, None),
        ("单字节 FF 仍在等待", bytes([0xFF]), False, STATE_UNCERTAIN, None),
        ("空应答", b"", True, STATE_ERROR, None),
        ("截短帧", bytes([0x12, 0x34, 0x56]), True, STATE_UNCERTAIN, None),
        ("截短帧仍在等待", bytes([0x12, 0x34]), False, STATE_UNCERTAIN, None),
        ("超长应答", bytes([0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC]), True,
         STATE_ERROR, None),
    ]:
        state, uid, _detail = classify(raw, timed_out=timed)
        cases.append((name + " 状态", state, want_state))
        cases.append((name + " 卡号", str(uid), str(want_uid)))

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
