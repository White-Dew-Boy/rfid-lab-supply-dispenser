# -*- coding: utf-8 -*-
"""WiFi 链路自检工具。

用法
  python netcheck.py                     按 config.ini 探测两个真机节点
  python netcheck.py --selftest          本机回环 + 模拟节点，跑完整业务流程
  python netcheck.py --hf 192.168.0.161:4001 --lock 192.168.0.166:4001
  python netcheck.py --scan              只列出 config.ini 解析出的连接参数

--selftest 不需要任何硬件：在 127.0.0.1 起两个 TCP 服务器，把 simulator 里的
假节点接到 socket 上，再用 link.SocketTransport + service.Service 跑一遍
发卡、读卡、扣款开锁、充值、余额不足、门禁配置读写，验证 TCP 的粘包/拆包、
超时与收发是否正常。改动 link.py 或 service.py 后先跑它。

探测真机时如果连不上，先在上位机所在 PC 上确认：
  1 节点已上电，S1 拨到中间（STC 串口与 WiFi 模块相连）
  2 PC 已连上 12 号节点的 AP（FRO-RFID-xxxx，密码 12345678）
  3 两个 TCP 地址与 config.ini 一致（出厂 192.168.0.161 / 192.168.0.166:4001）
"""

import argparse
import os
import shutil
import socket
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import db
import link
import lock_proto as lp
import rfid_proto as rp
import service as svc
import simulator as sim


# --------------------------------------------------------------- 回环服务器
class _EchoHandler:
    """把 socket 收到的字节流按帧拆开，交给模拟节点处理，再把应答写回。"""

    def __init__(self, node, split):
        self.node = node
        self.split = split

    def handle(self, conn):
        buf = bytearray()
        while True:
            chunk = conn.recv(256)
            if not chunk:
                return
            buf.extend(chunk)
            while True:
                frame = self.split(buf)
                if frame is None:
                    break
                resp = self.node.handle(frame)
                if resp:
                    conn.sendall(resp)


class HfHandler(_EchoHandler):
    def __init__(self, node):
        super().__init__(node, self._split)

    @staticmethod
    def _split(buf):
        got = link.hf_frame_slice(buf)
        if got is None:
            return None
        start, end = got
        frame = bytes(buf[start:end])
        del buf[:end]
        return frame


class LockHandler(_EchoHandler):
    def __init__(self, node):
        super().__init__(node, self._split)

    @staticmethod
    def _split(buf):
        end = link.lock_request_end(buf)
        if end is None:
            return None
        frame = bytes(buf[:end])
        del buf[:end]
        return frame


class LoopServer(threading.Thread):
    def __init__(self, handler, name):
        super().__init__(daemon=True, name=name)
        self.handler = handler
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.addr = self.sock.getsockname()
        self.error = None

    def run(self):
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        try:
            self.handler.handle(conn)
        except OSError as exc:
            self.error = exc
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def stop(self):
        try:
            self.sock.close()
        except OSError:
            pass


# ------------------------------------------------------------------- 自测
def selftest():
    cases = []

    def check(name, cond, detail=""):
        cases.append((name, bool(cond), detail))

    # 1 高频帧拆包：逐字节喂入，含 0xAA 转义
    body = bytes([0x00, 0x00, 0x01, 0x06, 0x00, 0xAA, 0x00, 0x2C, 0x01])
    chk = rp._xor(body)
    frame = (bytes([0xAA, 0xBB, (len(body) + 1) & 0xFF, 0x00])
             + rp._escape(body) + bytes([chk]))
    buf = bytearray()
    got = None
    for byte in frame:
        buf.append(byte)
        got = link.hf_frame_slice(buf)
        if got is not None:
            break
    check("高频帧含转义逐字节组装",
          got is not None and bytes(buf[got[0]:got[1]]) == frame)

    # 2 高频两帧粘连
    two = bytearray(frame + frame)
    g1 = link.hf_frame_slice(two)
    first = bytes(two[g1[0]:g1[1]]) if g1 else b""
    if g1:
        del two[:g1[1]]
    g2 = link.hf_frame_slice(two)
    second = bytes(two[g2[0]:g2[1]]) if g2 else b""
    check("高频两帧粘连可切分", first == frame and second == frame)

    # 3 半帧应继续等
    check("高频半帧等待", link.hf_frame_slice(bytearray(frame[:-1])) is None)

    # 4 Modbus 请求切分
    rq = lp.build_read(0x0C, 0x0080, 3)
    wq = lp.build_write(0x0C, 0x0080, [800])
    check("Modbus 读请求 8 字节", link.lock_request_end(bytearray(rq)) == len(rq) == 8)
    check("Modbus 写请求 11 字节", link.lock_request_end(bytearray(wq)) == len(wq) == 11)

    # 5 Modbus 应答切分：固件回显 11、模拟器标准 8
    resp_read = lp._with_crc(bytes([0x0C, 0x03, 0x06, 0xD0, 0x07, 0x00, 0x00, 0x01, 0x00]))
    resp_write8 = lp._with_crc(bytes([0x0C, 0x10, 0x00, 0x80, 0x00, 0x01]))
    check("Modbus 读应答 11 字节", link.lock_response_end(bytearray(resp_read), 8) == 11)
    check("Modbus 写应答 8 字节", link.lock_response_end(bytearray(resp_write8), 11) == 8)
    check("Modbus 写应答回显 11", link.lock_response_end(bytearray(wq), len(wq)) == 11)

    # 6 端到端：TCP 回环 + 模拟节点 + 真实 Service 业务流程
    hf = sim.HfNode()
    uid = bytes([0x39, 0x8B, 0xBE, 0x96])
    hf.insert(sim.MifareCard(uid, balance=2000))
    hf.place(uid)
    lock = sim.LockNode(slave=0x0C)

    hf_srv = LoopServer(HfHandler(hf), "hf-sim")
    lock_srv = LoopServer(LockHandler(lock), "lock-sim")
    hf_srv.start()
    lock_srv.start()

    tmpdir = tempfile.mkdtemp(prefix="netcheck_")
    transport = link.SocketTransport(hf_srv.addr, lock_srv.addr, timeout=2.0)
    try:
        transport.open()
        ledger = db.Ledger(os.path.join(tmpdir, "ledger.db"))
        service = svc.Service(transport, ledger)

        r = service.issue("张三", "20240101", 1, 1, 2000)
        check("WiFi 发卡", r["uid"] == "398BBE96" and r["balance"] == 2000, r["uid"])

        balance, _ = service.read_wallet()
        check("WiFi 读钱包", balance == 2000, "%d 分" % balance)

        r = service.borrow(1, 0x0C)
        check("WiFi 扣款并开锁", r["balance"] == 1700 and r["hold_ms"] == 2000, str(r))

        conf = service.lock_config(0x0C)
        check("WiFi 读门禁配置",
              conf["hold_ms"] == 2000 and conf["count"] == 1 and conf["version"] == 1, str(conf))

        service.lock_set_hold(0x0C, 800)
        check("WiFi 写开锁时长", service.lock_config(0x0C)["hold_ms"] == 800)

        r = service.borrow(1, 0x0C)
        check("改时长后领用取新时长", r["hold_ms"] == 800, str(r))

        r = service.recharge(500, 0x0C)
        check("WiFi 充值", r["amount"] == 500 and r["balance"] == 1900, str(r))

        r = service.borrow(3, 0x0C)          # 面包板 1200 分
        check("WiFi 大额领用", r["balance"] == 700, str(r))
        try:
            service.borrow(3, 0x0C)
            check("WiFi 余额不足被拒", False, "未抛异常")
        except svc.ServiceError as exc:
            check("WiFi 余额不足被拒", "余额不足" in str(exc), str(exc)[:40])

        service.lock_reset_count(0x0C)
        check("WiFi 清开锁计数", service.lock_config(0x0C)["count"] == 0)
    except Exception as exc:
        check("端到端未抛异常", False, "%s: %s" % (type(exc).__name__, exc))
    finally:
        transport.close()
        hf_srv.stop()
        lock_srv.stop()
        shutil.rmtree(tmpdir, ignore_errors=True)

    passed = 0
    for name, ok, detail in cases:
        passed += ok
        line = "%-24s %s" % (name, "PASS" if ok else "FAIL")
        if detail and not ok:
            line += "   " + str(detail)
        print(line)
    print("")
    print("%d / %d 通过" % (passed, len(cases)))
    return passed == len(cases)


# ------------------------------------------------------------------- 真机探测
def probe(cfg):
    print("连接方式：WiFi %s / %s"
          % (link.fmt_addr(cfg["hf_addr"]), link.fmt_addr(cfg["lock_addr"])))
    transport = link.SocketTransport(cfg["hf_addr"], cfg["lock_addr"], cfg["timeout"])
    try:
        transport.open()
    except OSError as exc:
        print("连接失败：%s" % exc)
        print("")
        print("排查顺序：")
        print("  1 节点是否上电，S1 是否拨到中间")
        print("  2 PC 是否连上 12 号节点的 AP（FRO-RFID-xxxx，密码 12345678）")
        print("  3 地址是否与 config.ini 一致（出厂 .161:4001 / .166:4001）")
        print("  4 也可先用 TCP&UDP 测试工具手动连一次确认")
        return 1

    ok = True
    try:
        print("高频节点 %s" % link.fmt_addr(cfg["hf_addr"]))
        t0 = time.time()
        resp = transport.xfer_hf(rp.build(rp.CMD_REQUEST, bytes([0x52])))
        cost = (time.time() - t0) * 1000
        cmd, status, data, rule = rp.parse(resp)
        if status == 0:
            print("  寻卡成功：ATQA %s（校验规则 %s，往返 %.0f ms）"
                  % (" ".join("%02X" % b for b in data), rule, cost))
        else:
            print("  链路正常，但寻卡返回 %s（卡没放天线上？）"
                  % rp.fault_text(status))

        print("门禁节点 %s" % link.fmt_addr(cfg["lock_addr"]))
        t0 = time.time()
        resp = transport.xfer_lock(lp.build_read(0x0C, 0x0080, 3))
        cost = (time.time() - t0) * 1000
        slave, func, payload = lp.parse_response(resp, expect_slave=0x0C)
        vals = lp.regs_from_bytes(payload)
        print("  开锁时长 %d ms，累计开锁 %d 次，配置版本 %04X（往返 %.0f ms）"
              % (vals[0], vals[1], vals[2], cost))
    except Exception as exc:
        print("  探测失败：%s" % exc)
        ok = False
    finally:
        transport.close()

    print("")
    print("结论：%s" % ("两条 WiFi 链路都通，可以演示" if ok else "存在失败项，见上面的提示"))
    return 0 if ok else 1


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    from start import load_config

    ap = argparse.ArgumentParser(description="WiFi 链路自检")
    ap.add_argument("--selftest", action="store_true", help="本机回环自测，不需要硬件")
    ap.add_argument("--scan", action="store_true", help="只打印 config.ini 的解析结果")
    ap.add_argument("--hf", default=None, help="高频节点地址，覆盖 config.ini")
    ap.add_argument("--lock", default=None, help="门禁节点地址，覆盖 config.ini")
    ap.add_argument("--timeout", type=float, default=None, help="单次收发超时秒数")
    args = ap.parse_args()

    if args.selftest:
        return 0 if selftest() else 1

    cfg = load_config()
    if args.hf:
        cfg["hf_addr"] = link.parse_addr(args.hf)
    if args.lock:
        cfg["lock_addr"] = link.parse_addr(args.lock)
    if args.timeout:
        cfg["timeout"] = float(args.timeout)

    if args.scan:
        print("模式：%s" % cfg["mode"])
        print("高频：%s" % link.fmt_addr(cfg["hf_addr"]))
        print("门禁：%s" % link.fmt_addr(cfg["lock_addr"]))
        print("超时：%.1f 秒" % cfg["timeout"])
        print("串口回退：%s / %s" % (cfg["port_hf"], cfg["port_lock"]))
        return 0

    return probe(cfg)


if __name__ == "__main__":
    sys.exit(main())
