# -*- coding: utf-8 -*-
"""WiFi 链路：用实验箱自带的 WiFi 模块代替 USB 转串口线。

硬件原理
  每块节点板都带一个 HLK-RM04 串口转 WiFi 模块，节点板 S1 开关三档：
    左  STC 串口 ↔ DB9          有线；烧固件、配置 WiFi 模块时用
    中  STC 串口 ↔ WiFi 模块    正常运行（本模块对应这一档）
    右  WiFi 模块 ↔ DB9         用串口配置模块时用
  模块工作在 TCP 服务器模式（出厂端口 4001），把 TCP 收到的字节原样转给
  STC 串口，把串口收到的字节原样发回 TCP。所以本模块只把"串口读写"换成
  "socket 收发"，帧格式（高频 AA BB 帧、门禁 Modbus RTU）与业务层完全不变。

  出厂网络拓扑（指导书第 205–218 页《将物联网 RFID 实验箱恢复到出厂状态》）：
    12 号门禁节点   WiFi AP 模式     192.168.0.166:4001
    3 号高频节点    WiFi 网卡模式    192.168.0.161:4001（加入 12 号的 AP）
    4 号低频节点    同上             192.168.0.162:4001
    PC 连 12 号的 AP（FRO-RFID-xxxx，密码 12345678），开两条 TCP 客户端。

TCP 与串口的差别
  串口也是字节流，但一次 read 基本拿到一帧；TCP 同样是字节流且没有报文边界，
  一次 recv 可能只有半帧、或一帧半、或两帧粘在一起，所以必须按帧边界重组：
    高频  hf_frame_slice()      按 AA BB + 长度字段 + 逃逸规则
    门禁  lock_response_end()   按功能码推长度，再退化为逐长度验 CRC

  注意：高频扣款不是幂等操作，连接中断后本模块只断开、不自动重发，
  由上层决定是否重试；门禁的寄存器读写与重试由 service.Service 负责。
"""

from __future__ import annotations

import socket
import time

if __package__:
    from . import lf_proto as lf
    from . import lock_proto as lp
    from . import rfid_proto as rp
else:
    import lf_proto as lf
    import lock_proto as lp
    import rfid_proto as rp

DEFAULT_PORT = 4001
HEAD1 = rp.HEAD1
HEAD2 = rp.HEAD2
ESCAPE = rp.ESCAPE
MAX_HF_LENGTH = 300


# --------------------------------------------------------------------- 地址
def parse_addr(text, default_port=DEFAULT_PORT):
    """把 "192.168.0.161:4001" 或 "192.168.0.161" 解析成 (host, port)。"""
    s = (text or "").strip()
    if not s:
        raise ValueError("地址为空，应形如 192.168.0.161:4001")
    if ":" in s:
        host, _, port = s.rpartition(":")
        host = host.strip()
        try:
            port = int(port)
        except ValueError:
            raise ValueError("端口不是数字：%s" % port)
        if not host or not (0 < port < 65536):
            raise ValueError("地址不合法：%s" % s)
        return host, port
    return s, default_port


def fmt_addr(addr):
    return "%s:%d" % (addr[0], int(addr[1]))


# ----------------------------------------------------------- 高频 AA BB 帧切分
def hf_frame_slice(buf):
    """
    从字节流里切出一整条 AA BB 帧，返回 (start, end)；数据不够返回 None。

    长度字段按逃逸前的逻辑字节计；数据里等于 0xAA 的字节在传输时后面补一个
    0x00，因此要按逃逸规则逐个消费，不能用 4+length 直接定位帧尾。
    start 可能大于 0，表示帧前有杂字节（模块启动信息等），调用方丢掉即可。
    """
    i = 0
    n = len(buf)
    while True:
        i = buf.find(bytes([HEAD1, HEAD2]), i)
        if i < 0 or n < i + 4:
            return None
        length = buf[i + 2] | (buf[i + 3] << 8)
        # 最短的一帧是无数据下发：设备号 2 + 命令码 2 + 校验 1 = 5
        if length < 5 or length > MAX_HF_LENGTH:
            i += 2                          # 帧头不对，继续往后找
            continue
        j = i + 4
        body = 0
        while body < length:
            if j >= n:
                return None                 # 还没收全
            if buf[j] == HEAD1 and j + 1 < n and buf[j + 1] == ESCAPE:
                j += 1                      # 跳过转义补的 0x00
            j += 1
            body += 1
        return i, j


# --------------------------------------------------------- 门禁 Modbus 帧切分
def lock_request_end(buf):
    """
    服务端用：从字节流里切一条 Modbus 请求，返回结束下标，不够返回 None。

    读（功能码 03）固定 8 字节；写（功能码 10）为 7 + 字节数 + 2 字节 CRC。
    模拟节点的 TCP 服务用这个函数拆请求。
    """
    if len(buf) < 2:
        return None
    func = buf[1]
    if func == 0x03:
        return 8 if len(buf) >= 8 else None
    if func == 0x10:
        if len(buf) < 7:
            return None
        total = 9 + buf[6]
        return total if len(buf) >= total else None
    return None


def lock_response_end(buf, sent_len=0):
    """
    客户端用：从字节流里切一条 Modbus 应答，返回结束下标，不够返回 None。

    本实验箱门禁固件对写寄存器是整帧回显（长度等于请求，实测 11 字节），
    标准 Modbus 写应答则是 8 字节；两种都试，最后退化为逐长度验 CRC。
    """
    candidates = []
    if sent_len:
        candidates.append(sent_len)
    candidates.append(8)
    for total in candidates:
        if len(buf) >= total and _crc_ok(bytes(buf[:total])):
            return total
    for total in range(8, min(len(buf), 40) + 1):
        if _crc_ok(bytes(buf[:total])):
            return total
    return None


def _crc_ok(frame):
    if len(frame) < 4:
        return False
    body, crc = frame[:-2], frame[-2:]
    want = lp.crc16(body)
    return crc[0] == (want & 0xFF) and crc[1] == ((want >> 8) & 0xFF)


# ----------------------------------------------------------- 低频请求切分
def lf_request_end(buf):
    """
    服务端用：从字节流里切一条低频读卡请求，返回结束下标，不够返回 None。

    请求固定 FF FF 0A。低频应答没有帧头，不能按帧头切分，因此只在
    模拟节点的服务端按固定 3 字节请求切分。
    """
    i = buf.find(lf.REQUEST)
    if i < 0:
        return None
    return i + len(lf.REQUEST)


# ----------------------------------------------------------------- 传输实现
class SocketTransport:
    """
    WiFi 传输：低频、高频和门禁三个节点各一条 TCP 连接。

    接口与 service.SerialTransport 一致（open / close / name / xfer_lf /
    xfer_hf / xfer_lock），Service 层不需要知道底下是串口还是 WiFi。
    低频地址可以不配置，此时只有两个节点。
    """

    def __init__(self, hf_addr, lock_addr, lf_addr=None, timeout=2.0,
                 lf_timeout=None, lf_quiet=0.35):
        self.hf_addr = tuple(hf_addr)
        self.lock_addr = tuple(lock_addr)
        self.lf_addr = tuple(lf_addr) if lf_addr else None
        self.timeout = float(timeout)
        self.lf_timeout = float(lf_timeout) if lf_timeout else self.timeout
        self.lf_quiet = float(lf_quiet)
        self.sh = None
        self.sl = None
        self.sf = None
        parts = [fmt_addr(self.hf_addr), fmt_addr(self.lock_addr)]
        if self.lf_addr:
            parts.append(fmt_addr(self.lf_addr))
        self.name = "WiFi " + " / ".join(parts)

    # ---------------------------------------------------------------- 连接
    def open(self):
        self.close()
        try:
            self._connect("hf")
            self._connect("lock")
            if self.lf_addr:
                self._connect("lf")
        except OSError:
            self.close()
            raise
        return True

    def close(self):
        self._drop("hf")
        self._drop("lock")
        self._drop("lf")

    def _sock(self, which):
        return {"hf": self.sh, "lock": self.sl, "lf": self.sf}[which]

    def _addr(self, which):
        return {"hf": self.hf_addr, "lock": self.lock_addr,
                "lf": self.lf_addr}[which]

    def _connect(self, which):
        addr = self._addr(which)
        if addr is None:
            raise ConnectionError("未配置低频节点地址")
        sock = socket.create_connection(addr, timeout=self.timeout)
        sock.settimeout(self.timeout)
        if which == "hf":
            self.sh = sock
        elif which == "lock":
            self.sl = sock
        else:
            self.sf = sock
        return sock

    def _ensure(self, which):
        sock = self._sock(which)
        if sock is None:
            sock = self._connect(which)
        return sock

    def _drop(self, which):
        sock = self._sock(which)
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if which == "hf":
            self.sh = None
        elif which == "lock":
            self.sl = None
        else:
            self.sf = None

    # ---------------------------------------------------------------- 收发
    def xfer_hf(self, frame):
        return self._xfer("hf", frame, hf_frame_slice)

    def xfer_lock(self, frame):
        sent = len(frame)

        def slicer(buf):
            end = lock_response_end(buf, sent)
            return None if end is None else (0, end)

        return self._xfer("lock", frame, slicer)

    def xfer_lf(self, frame=None):
        """
        发一次低频读卡请求，返回本轮收到的原始字节。

        低频应答没有帧头。收到 5 字节即完整 UID；若先收到 1 字节 FF，
        继续等到截止时间，避免把以 FF 开头的卡号误判为无卡。无卡时固件
        只回一个 FF，因此收到首个字节后再等一个短的静默窗口即可结束。
        """
        if self.lf_addr is None:
            raise ConnectionError("未配置低频节点地址")
        frame = lf.build_request() if frame is None else frame
        sock = self._ensure("lf")
        deadline = time.time() + self.lf_timeout
        buf = bytearray()
        last_rx = time.time()
        try:
            sock.sendall(bytes(frame))
            while not lf.complete(buf):
                now = time.time()
                left = deadline - now
                if left <= 0:
                    break
                if buf and now - last_rx >= self.lf_quiet:
                    break
                sock.settimeout(min(0.2, max(0.02, left)))
                try:
                    chunk = sock.recv(64)
                except socket.timeout:
                    continue
                if not chunk:
                    raise ConnectionError("WiFi 连接被对端关闭（lf）")
                buf.extend(chunk)
                last_rx = time.time()
            return bytes(buf)
        except BaseException:
            self._drop("lf")
            raise

    def _xfer(self, which, frame, slicer):
        """
        发一帧、收一帧。slicer(buf) 返回 (start, end) 表示已拼出完整帧。

        出错时断开这条连接并把异常抛给上层；下次调用会自动重连。
        不在这里自动重发：高频扣款重复发送会重复扣钱。
        """
        sock = self._ensure(which)
        deadline = time.time() + self.timeout
        buf = bytearray()
        try:
            sock.sendall(bytes(frame))
            while True:
                got = slicer(buf)
                if got is not None:
                    start, end = got
                    return bytes(buf[start:end])
                left = deadline - time.time()
                if left <= 0:
                    raise TimeoutError(
                        "WiFi 应答超时（%s，%.1f 秒）" % (which, self.timeout))
                sock.settimeout(min(0.2, max(0.02, left)))
                try:
                    chunk = sock.recv(256)
                except socket.timeout:
                    continue
                if not chunk:
                    raise ConnectionError("WiFi 连接被对端关闭（%s）" % which)
                buf.extend(chunk)
        except BaseException:
            self._drop(which)
            raise


if __name__ == "__main__":
    # 直接运行本文件只做一次地址解析演示，真正的链路自检见 netcheck.py
    import sys

    print("地址解析示例：")
    for text in ("192.168.0.161:4001", "192.168.0.166", " 10.0.0.2:4001 "):
        print("  %-22s -> %s" % (text, fmt_addr(parse_addr(text))))
    sys.exit(0)
