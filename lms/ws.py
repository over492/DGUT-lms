"""极简 WebSocket 客户端 + Chrome DevTools Protocol 调用。

只用于本地调试端口（ws://127.0.0.1:xxxx），实现 RFC6455 最小子集：
握手、文本帧、掩码、分片、ping/pong。不依赖任何第三方库。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct


class WSError(Exception):
    pass


class WSClient:
    def __init__(self, url: str, timeout: float = 6.0):
        if not url.startswith("ws://"):
            raise WSError("只支持 ws:// 本地调试端点")
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {hostport}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        self._buf = b""
        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WSError("握手失败")
            self._buf += chunk
        head, _, self._buf = self._buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b"101" not in status:
            raise WSError("握手被拒绝: %s" % status.decode("latin-1"))

    # ---------- 底层帧 ----------
    def _exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WSError("连接已关闭")
            self._buf += chunk
        data, self._buf = self._buf[:n], self._buf[n:]
        return data

    def _recv_frame(self):
        b1, b2 = self._exact(2)
        fin, op = b1 & 0x80, b1 & 0x0F
        masked, length = b2 & 0x80, b2 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._exact(8))[0]
        mask = self._exact(4) if masked else None
        payload = self._exact(length) if length else b""
        if mask:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        return fin, op, payload

    def send_text(self, text: str):
        data = text.encode("utf-8")
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        self.sock.sendall(bytes(header) + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))

    def _send_ctrl(self, op: int, payload: bytes = b""):
        header = bytearray([0x80 | op])
        header.append(0x80 | len(payload))
        mask = os.urandom(4)
        header += mask
        self.sock.sendall(bytes(header) + bytes(c ^ mask[i % 4] for i, c in enumerate(payload)))

    def recv_text(self) -> str:
        chunks = []
        while True:
            fin, op, payload = self._recv_frame()
            if op == 0x9:          # ping
                self._send_ctrl(0xA, payload)
                continue
            if op == 0x8:          # close
                raise WSError("连接已关闭")
            if op in (0x1, 0x0):
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", "replace")

    def close(self):
        try:
            self._send_ctrl(0x8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class CDP:
    """单个 DevTools target 的 JSON-RPC 通道。"""

    def __init__(self, ws_url: str, timeout: float = 6.0):
        self.ws = WSClient(ws_url, timeout=timeout)
        self._id = 0
        self._timeout = timeout

    def call(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        mid = self._id
        self.ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv_text())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise WSError(str(msg["error"]))
                return msg.get("result", {})

    def cookies(self) -> list[dict]:
        return self.call("Network.getAllCookies").get("cookies", [])

    def close(self):
        self.ws.close()
