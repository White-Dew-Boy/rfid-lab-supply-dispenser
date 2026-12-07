"""通过本机 TCP 连接收发模拟节点的协议帧。"""

from contextlib import contextmanager
import re
from socketserver import BaseRequestHandler, TCPServer
from threading import Event, Thread

from host.link import hf_frame_slice, lock_request_end
from simulator.nodes import HfNode, LockNode, MifareCard


def lock_frame_slice(buffer):
    end = lock_request_end(buffer)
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
                        self.request.sendall(response)
                    except OSError:
                        return


class NodeServer(TCPServer):
    def __init__(self, port, node, frame_slice):
        self.node = node
        self.frame_slice = frame_slice
        self.stopping = Event()
        super().__init__(("127.0.0.1", port), NodeHandler)


@contextmanager
def serve_nodes(hf, lock, hf_port=0, lock_port=0):
    """启动两个监听端口，退出时关闭连接和监听线程。端口 0 由系统分配。"""
    with NodeServer(hf_port, hf, hf_frame_slice) as hf_server, NodeServer(
        lock_port, lock, lock_frame_slice
    ) as lock_server:
        servers = (hf_server, lock_server)
        threads = []
        try:
            for server in servers:
                thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
                thread.start()
                threads.append((server, thread))
            yield hf_server.server_address, lock_server.server_address
        finally:
            for server in servers:
                server.stopping.set()
            for server, thread in threads:
                server.shutdown()
                thread.join()


def simulate_nodes(uid, card_state, hf_port, lock_port):
    """按界面或命令行配置创建模拟节点和监听服务。"""
    if not re.fullmatch(r"[0-9A-Fa-f]{8}", uid):
        raise ValueError("卡号须为 8 位十六进制字符，例如 E9BBBE96")
    try:
        hf_port, lock_port = int(hf_port), int(lock_port)
    except ValueError:
        raise ValueError("端口须为 0 到 65535 之间的整数") from None
    if not (0 <= hf_port < 65536 and 0 <= lock_port < 65536):
        raise ValueError("端口须为 0 到 65535 之间的整数")
    if hf_port == lock_port != 0:
        raise ValueError("高频端口和门禁端口须使用不同的端口号")

    hf = HfNode()
    if card_state != "absent":
        card = MifareCard(bytes.fromhex(uid), balance=2000)
        if card_state == "blank":
            card.blocks[4] = bytes(16)
        hf.insert(card)
        hf.place(card.uid)
    return serve_nodes(hf, LockNode(slave=0x0C), hf_port, lock_port)
