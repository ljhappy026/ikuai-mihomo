"""HTTP / SOCKS5 认证前置代理。

作用：
1. 对外提供单一 mixed 端口，统一做账号密码认证；
2. 把每条访问记录（时间 / 来源 IP / 账号 / 目标）写入 access.log；
3. 认证通过后把流量转发到 127.0.0.1 上的 mihomo 内部 mixed 端口。

内核内部端口只绑 127.0.0.1，不对外暴露，避免绕过认证。
"""
from __future__ import annotations

import base64
import binascii
import select
import socket
import socketserver
import struct
import threading
import time
from pathlib import Path

from util import log_line, now_str

_BUF = 65536


class ProxyFront:
    def __init__(self, store, data_dir: str):
        self.store = store
        self.access_log = str(Path(data_dir) / "logs" / "access.log")
        self.system_log = str(Path(data_dir) / "logs" / "system.log")
        self._server: socketserver.ThreadingTCPServer | None = None
        self._thread: threading.Thread | None = None

    def internal_address(self):
        settings = self.store.get("settings")
        return "127.0.0.1", int(settings.get("internal_proxy_port", 17890))

    def check(self, username: str, password: str) -> bool:
        for user in self.store.get("users"):
            if user.get("enabled", True) and user.get("username") == username and user.get("password") == password:
                return True
        return False

    def has_users(self) -> bool:
        return any(user.get("enabled", True) for user in self.store.get("users"))

    def log_access(self, source_ip: str, username: str, target: str, protocol: str) -> None:
        line = f"{now_str()} | {source_ip} | {username or '-'} | {protocol} | {target}\n"
        try:
            with open(self.access_log, "a", encoding="utf-8") as stream:
                stream.write(line)
        except OSError:
            pass

    def start(self) -> bool:
        port = int(self.store.get("settings").get("proxy_port", 7890))
        if self._server is not None:
            return True
        front = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                front._handle(self.request)

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        try:
            self._server = Server(("0.0.0.0", port), Handler)
        except OSError as exc:
            log_line(self.system_log, f"代理端口 {port} 监听失败：{exc}", "ERROR")
            self._server = None
            return False
        self._thread = threading.Thread(target=self._server.serve_forever, name="proxy-front", daemon=True)
        self._thread.start()
        log_line(self.system_log, f"认证前置代理已监听 0.0.0.0:{port}")
        return True

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None

    # ----------------------------------------------------------------- 内部

    def _handle(self, client: socket.socket) -> None:
        client.settimeout(30)
        try:
            first = client.recv(1, socket.MSG_PEEK)
            if not first:
                return
            if first[0] == 0x05:
                self._handle_socks5(client)
            else:
                self._handle_http(client)
        except (OSError, TimeoutError, ValueError):
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass

    def _connect_upstream(self) -> socket.socket:
        host, port = self.internal_address()
        upstream = socket.create_connection((host, port), timeout=10)
        upstream.settimeout(30)
        return upstream

    def _relay(self, left: socket.socket, right: socket.socket) -> None:
        sockets = [left, right]
        while True:
            try:
                readable, _, errors = select.select(sockets, [], sockets, 120)
            except (OSError, ValueError):
                return
            if errors or not readable:
                return
            for source in readable:
                try:
                    data = source.recv(_BUF)
                except OSError:
                    return
                if not data:
                    return
                target = right if source is left else left
                try:
                    target.sendall(data)
                except OSError:
                    return

    # ----------------------------------------------------------------- HTTP

    def _http_reply(self, client: socket.socket, status: str, body: str = "") -> None:
        payload = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Length: {len(body.encode())}\r\n"
            "Connection: close\r\n\r\n" + body
        )
        try:
            client.sendall(payload.encode("utf-8", errors="replace"))
        except OSError:
            pass

    def _handle_http(self, client: socket.socket) -> None:
        header = b""
        while b"\r\n\r\n" not in header and len(header) < 65536:
            chunk = client.recv(4096)
            if not chunk:
                return
            header += chunk
        head, _, rest = header.partition(b"\r\n\r\n")
        lines = head.decode("latin-1", errors="replace").split("\r\n")
        if not lines:
            return
        parts = lines[0].split()
        if len(parts) < 2:
            self._http_reply(client, "400 Bad Request", "invalid request")
            return
        method, target = parts[0].upper(), parts[1]
        headers: dict[str, str] = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if sep:
                headers[name.strip().lower()] = value.strip()

        username = ""
        if self.has_users():
            auth = headers.get("proxy-authorization", "")
            if not auth.lower().startswith("basic "):
                self._http_reply(client, "407 Proxy Authentication Required", "authentication required")
                return
            try:
                decoded = base64.b64decode(auth.split(None, 1)[1]).decode("utf-8", errors="replace")
                username, _, password = decoded.partition(":")
            except (binascii.Error, ValueError, IndexError):
                self._http_reply(client, "407 Proxy Authentication Required", "invalid credentials")
                return
            if not self.check(username, password):
                self._http_reply(client, "403 Forbidden", "wrong username or password")
                return
        source_ip = client.getpeername()[0] if client.getpeername() else "-"
        target_name = target if method != "CONNECT" else target
        self.log_access(source_ip, username, target_name, "HTTP")

        upstream = self._connect_upstream()
        try:
            if method == "CONNECT":
                # 由 mihomo 解析域名并建立隧道；这里只转发表头，随后双向透传
                upstream.sendall(head + b"\r\n\r\n" + rest)
            else:
                upstream.sendall(header)
        except OSError:
            upstream.close()
            return
        client.settimeout(None)
        upstream.settimeout(None)
        self._relay(client, upstream)
        upstream.close()

    # ----------------------------------------------------------------- SOCKS5

    def _recv_exact(self, sock: socket.socket, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("连接提前关闭")
            data += chunk
        return data

    def _handle_socks5(self, client: socket.socket) -> None:
        greeting = self._recv_exact(client, 2)
        if greeting[0] != 0x05:
            return
        methods = self._recv_exact(client, greeting[1])
        want_auth = self.has_users()
        if want_auth:
            if 0x02 not in methods:
                client.sendall(b"\x05\xff")
                return
            client.sendall(b"\x05\x02")
            # RFC 1929：认证报文为 VER(1) + ULEN(1) + UNAME + PLEN(1) + PASSWD。
            # 此前这里先读 2 字节再读 ULEN，会把用户名首字符当成长度导致认证失败。
            auth = self._recv_exact(client, 1)
            if auth[0] != 0x01:
                client.sendall(b"\x01\x01")
                return
            user_len = self._recv_exact(client, 1)[0]
            username = self._recv_exact(client, user_len).decode("utf-8", errors="replace")
            pass_len = self._recv_exact(client, 1)[0]
            password = self._recv_exact(client, pass_len).decode("utf-8", errors="replace")
            client.sendall(b"\x01\x00" if self.check(username, password) else b"\x01\x01")
            if not self.check(username, password):
                return
        else:
            username = ""
            if 0x00 in methods:
                client.sendall(b"\x05\x00")
            elif 0x02 in methods:
                client.sendall(b"\x05\x02")
                self._recv_exact(client, 1)  # VER
                user_len = self._recv_exact(client, 1)[0]
                username = self._recv_exact(client, user_len).decode("utf-8", errors="replace")
                pass_len = self._recv_exact(client, 1)[0]
                self._recv_exact(client, pass_len)
                client.sendall(b"\x01\x00")
            else:
                client.sendall(b"\x05\xff")
                return

        request = self._recv_exact(client, 4)
        if request[0] != 0x05 or request[1] != 0x01:
            client.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
            return
        atyp = request[3]
        if atyp == 0x01:
            host = socket.inet_ntoa(self._recv_exact(client, 4))
        elif atyp == 0x03:
            length = self._recv_exact(client, 1)[0]
            host = self._recv_exact(client, length).decode("utf-8", errors="replace")
        elif atyp == 0x04:
            host = socket.inet_ntop(socket.AF_INET6, self._recv_exact(client, 16))
        else:
            client.sendall(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
            return
        port = struct.unpack("!H", self._recv_exact(client, 2))[0]
        source_ip = client.getpeername()[0] if client.getpeername() else "-"
        self.log_access(source_ip, username, f"{host}:{port}", "SOCKS5")

        upstream = None
        try:
            upstream = self._connect_upstream()
            # 必须先与上游 mihomo 完成 SOCKS5 握手，再转发 CONNECT 请求。
            # 直接转发会让 mihomo 把 CONNECT 包当作 greeting（0x05 0x01 0x00 ...），
            # 它回一个方法选择后双方互相等待，表现为客户端 SOCKS5 连接超时。
            upstream.sendall(b"\x05\x01\x00")
            method = self._recv_exact(upstream, 2)
            if method != b"\x05\x00":
                raise ConnectionError("上游代理握手失败")
            # request 的 4 字节已含 VER/CMD/RSV/ATYP，不能再补一个 ATYP，
            # 否则上游会把下一段的长度字段读错，隧道数据错位。
            upstream.sendall(request)
            if atyp == 0x01:
                upstream.sendall(socket.inet_aton(host))
            elif atyp == 0x03:
                encoded = host.encode("utf-8", errors="replace")
                upstream.sendall(bytes([len(encoded)]) + encoded)
            else:
                upstream.sendall(socket.inet_pton(socket.AF_INET6, host))
            upstream.sendall(struct.pack("!H", port))
        except (OSError, ConnectionError):
            # 给客户端明确失败响应，不要让它一直等到超时
            try:
                client.sendall(b"\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00")
            except OSError:
                pass
            if upstream is not None:
                try:
                    upstream.close()
                except OSError:
                    pass
            return
        client.settimeout(None)
        upstream.settimeout(None)
        self._relay(client, upstream)
        upstream.close()
