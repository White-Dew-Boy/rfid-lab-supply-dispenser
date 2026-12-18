"""通过本机 TCP 连接收发模拟节点的协议帧。"""

from contextlib import contextmanager
import re
from socketserver import BaseRequestHandler, TCPServer
from threading import Event, Thread
import time

from host.link import hf_frame_slice, lf_request_end, lock_request_end
from simulator.nodes import HfNode, LfNode, LockNode


def lock_frame_slice(buffer):
    end = lock_request_end(buffer)
    return (0, end) if end is not None else None


def lf_frame_slice(buffer):
    end = lf_request_end(buffer)
    return (0, end) if end is not None else None


class NodeHandler(BaseRequestHandler):
    def handle(self):
        buffer = bytearray()
        self.request.settimeout(0.2)
        while not self.server.stopping.is_set():
            try:
                chunk = self.request.recv(256)
            except TimeoutError:
                continue
            except OSError:
                return
            if not chunk:
                return

            buffer.extend(chunk)
            while (span := self.server.frame_slice(buffer)) is not None:
                start, end = span
                frame = bytes(buffer[start:end])
                del buffer[:end]
                response = self.server.node.handle(frame)
                if response:
                    try:
                        if getattr(self.server.node, "split_next", False):
                            self.server.node.split_next = False
                            self.request.sendall(response[:2])
                            time.sleep(0.1)
                            self.request.sendall(response[2:])
                        else:
                            self.request.sendall(response)
                    except OSError:
                        return


class NodeServer(TCPServer):
    def __init__(self, port, node, frame_slice, ip="127.0.0.1"):
        self.node = node
        self.frame_slice = frame_slice
        self.stopping = Event()
        super().__init__((ip, port), NodeHandler)


@contextmanager
def serve_nodes(hf, lock, lf=None, hf_port=0, lock_port=0, lf_port=0):
    """
    启动低频、高频和门禁监听端口，退出时关闭连接和监听线程。

    端口 0 由系统分配。未提供低频节点时返回的低频地址为 None。
    """
    servers = [NodeServer(hf_port, hf, hf_frame_slice, "192.168.0.100"),
               NodeServer(lock_port, lock, lock_frame_slice, "192.168.0.101")]
    if lf is not None:
        servers.append(NodeServer(lf_port, lf, lf_frame_slice, "192.168.0.102"))
    threads = []
    try:
        for server in servers:
            server.__enter__()
        for server in servers:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
            thread.start()
            threads.append((server, thread))
        addresses = [server.server_address for server in servers]
        if lf is None:
            addresses.append(None)
        yield tuple(addresses)
    finally:
        for server in servers:
            server.stopping.set()
        for server, thread in threads:
            try:
                server.shutdown()
            except Exception:
                pass
            thread.join()
        for server in servers:
            try:
                server.__exit__(None, None, None)
            except Exception:
                pass


def simulate_nodes(hf_port, lock_port, lf_port=0,
                   lf_uid="A1B2C3D4E5", lf_mode="tag", antennas=None):
    """按命令行配置创建模拟节点和监听服务。"""
    if not re.fullmatch(r"[0-9A-Fa-f]{10}", lf_uid or ""):
        raise ValueError("低频卡号须为 10 位十六进制字符，例如 A1B2C3D4E5")
    try:
        hf_port, lock_port, lf_port = int(hf_port), int(lock_port), int(lf_port)
    except ValueError:
        raise ValueError("端口须为 0 到 65535 之间的整数") from None
    if not all(0 <= port < 65536 for port in (hf_port, lock_port, lf_port)):
        raise ValueError("端口须为 0 到 65535 之间的整数")
    used = [port for port in (hf_port, lock_port, lf_port) if port]
    if len(used) != len(set(used)):
        raise ValueError("低频、高频和门禁端口须使用不同的端口号")

    hf = HfNode()
    for channel, tag_uid in (antennas or {}).items():
        hf.place_on(channel, bytes.fromhex(tag_uid))
    lf = LfNode(bytes.fromhex(lf_uid), mode=lf_mode)
    return serve_nodes(hf, LockNode(slave=0x0C), lf, hf_port, lock_port, lf_port)
