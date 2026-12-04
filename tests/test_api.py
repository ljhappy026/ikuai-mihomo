"""本地 API 冒烟测试：用假内核验证 Web 服务与管理流程。"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "backend"))

from kernel import KernelManager  # noqa: E402

# 保留真实校验实现，供配置校验兜底逻辑单测使用（下面会 monkeypatch 假内核）
RealValidateConfig = KernelManager.validate_config
RealLocalValidate = KernelManager._local_validate

# 假内核：校验永远通过，API 返回空对象
KernelManager.validate_config = lambda self, path: (True, "")
KernelManager.start = lambda self, config_path: None
KernelManager.stop = lambda self: None
KernelManager.is_running = lambda self: True
KernelManager.version = lambda self: "v1.19.34"
KernelManager.api = lambda self, method, path, payload=None, timeout=10: {}
KernelManager.check_latest = lambda self: {"current": "v1.19.34", "latest": "v1.19.34", "update_available": False}

from main import Application  # noqa: E402

PORT = 19090
BASE = f"http://127.0.0.1:{PORT}"


def request(path, method="GET", body=None, cookie=None):
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as response:
            return response.status, response.read().decode(), response.headers.get("Set-Cookie")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(), None


def test_socks5_upstream_handshake():
    """回归：前置代理必须先与上游 mihomo 完成 SOCKS5 握手，再转发 CONNECT。"""
    import socket
    import struct
    from proxyfront import ProxyFront

    def recv_exact(sock, size):
        data = b""
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("连接提前关闭")
            data += chunk
        return data

    def free_port():
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        return port

    upstream_port, front_port = free_port(), free_port()
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", upstream_port))
    listener.listen(1)
    errors = []

    def fake_mihomo():
        try:
            conn, _ = listener.accept()
            conn.settimeout(5)
            greeting = recv_exact(conn, 2)
            methods = recv_exact(conn, greeting[1])
            # 修复前这里会收到客户端的 CONNECT 包（0x05 0x01 0x00 ...），断言失败
            assert greeting[0] == 0x05 and 0x00 in methods, (greeting, methods)
            conn.sendall(b"\x05\x00")
            request = recv_exact(conn, 4)
            assert request[0] == 0x05 and request[1] == 0x01, request
            atyp = request[3]
            if atyp == 0x03:
                length = recv_exact(conn, 1)[0]
                recv_exact(conn, length)
            elif atyp == 0x01:
                recv_exact(conn, 4)
            recv_exact(conn, 2)
            conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01" + struct.pack("!H", 80))
            payload = conn.recv(1024)
            conn.sendall(b"ECHO:" + payload)
            conn.shutdown(socket.SHUT_WR)
            try:
                conn.recv(1)  # 等对端先关，避免 Windows 上未读数据触发 RST
            except OSError:
                pass
            conn.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            listener.close()

    threading.Thread(target=fake_mihomo, daemon=True).start()

    class FakeStore:
        def get(self, key):
            if key == "settings":
                return {"proxy_port": front_port, "internal_proxy_port": upstream_port}
            if key == "users":
                return [{"username": "so", "password": "lion4pasd", "enabled": True}]
            return []

    front = ProxyFront(FakeStore(), tempfile.mkdtemp())
    assert front.start() is True
    try:
        client = socket.create_connection(("127.0.0.1", front_port), timeout=5)
        client.settimeout(5)
        try:
            client.sendall(b"\x05\x01\x02")
            assert recv_exact(client, 2) == b"\x05\x02", "认证方法协商失败"
            client.sendall(b"\x01\x02so\x09lion4pasd")
            assert recv_exact(client, 2) == b"\x01\x00", "账号认证失败"
            host = b"example.com"
            client.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + struct.pack("!H", 80))
            reply = recv_exact(client, 10)
            assert reply[:2] == b"\x05\x00", f"CONNECT 失败：{reply!r}"
            client.sendall(b"ping")
            echo = recv_exact(client, 9)
            assert echo == b"ECHO:ping", f"数据透传失败：{echo!r}"
        finally:
            client.close()
        assert not errors, f"上游 mihomo 模拟异常：{errors}"
    finally:
        front.stop()
    print("SOCKS5 UPSTREAM HANDSHAKE TEST PASSED")


def main():
    with tempfile.TemporaryDirectory() as directory:
        os.environ["DATA_DIR"] = directory
        os.environ["PANEL_PORT"] = str(PORT)
        app = Application(data_dir=directory)
        app.store.update("settings", {"panel_port": PORT, "api_secret": "test-secret"})
        app.start()
        time.sleep(0.5)
        try:
            status, body, _ = request("/api/session")
            assert status == 200 and json.loads(body)["logged_in"] is False, body

            status, body, cookie_header = request("/api/login", "POST", {"password": "admin"})
            assert status == 200, (status, body)
            assert cookie_header and "mh_session=" in cookie_header, cookie_header
            cookie = cookie_header.split(";")[0]

            status, body, _ = request("/api/status", cookie=cookie)
            data = json.loads(body)
            assert status == 200 and data["version"] == "v1.19.34", data

            status, body, _ = request("/api/rules", "PUT", {"direct_domains": ["example.com"]}, cookie)
            assert status == 200 and "example.com" in json.loads(body)["direct_domains"], body

            status, body, _ = request("/api/users", "POST", {"username": "alice", "password": "secret"}, cookie)
            assert status == 200 and json.loads(body)["username"] == "alice", body
            _, body, _ = request("/api/users", cookie=cookie)
            assert json.loads(body)["users"][0]["password_set"] is True
            assert "secret" not in body

            status, body, _ = request("/api/nodes", "POST",
                                      {"link": "ss://YWVzLTI1Ni1nY206cGFzc3dvcmQ@1.2.3.4:8388#TestSS"}, cookie)
            assert status == 200 and json.loads(body)["name"] == "TestSS", body
            _, body, _ = request("/api/nodes", cookie=cookie)
            assert len(json.loads(body)["nodes"]) == 1

            status, body, _ = request("/api/settings", "PUT", {"mode": "global"}, cookie)
            assert status == 200 and json.loads(body)["mode"] == "global", body

            # 订阅编辑：名称 / URL / UA / 启用状态都要能改
            status, body, _ = request("/api/subscriptions", "POST",
                                      {"name": "sub1", "url": "https://example.com/sub", "user_agent": "ua-1"}, cookie)
            assert status == 200 and json.loads(body)["user_agent"] == "ua-1", body
            sub_id = json.loads(body)["id"]
            status, body, _ = request(f"/api/subscriptions/{sub_id}", "PUT",
                                      {"name": "sub2", "url": "https://example.com/sub2",
                                       "user_agent": "ua-2", "enabled": False}, cookie)
            edited = json.loads(body)
            assert status == 200 and edited["name"] == "sub2", body
            assert edited["user_agent"] == "ua-2" and edited["enabled"] is False, body
            assert "sub2" in edited["url"], body
            request(f"/api/subscriptions/{sub_id}", "DELETE", cookie=cookie)

            # 连通性检查：直连与代理两路结果都要返回（用本地目标避免依赖外网）
            request("/api/settings", "PUT", {
                "proxy_enabled": False,
                "connectivity_targets": [{"name": "本地", "url": f"http://127.0.0.1:{PORT}/api/session"}],
            }, cookie)
            status, body, _ = request("/api/status/connectivity", "POST", {}, cookie)
            conn = json.loads(body)
            assert status == 200 and isinstance(conn["results"], list), body
            if conn["results"]:
                first = conn["results"][0]
                assert "direct" in first and "proxy" in first, first
                assert "ok" in first["direct"], first

            status, body, _ = request("/api/tasks/geoip", "PUT", {"enabled": True, "interval_hours": 6}, cookie)
            assert status == 200 and json.loads(body)["geoip"]["interval_hours"] == 6, body

            status, body, _ = request("/api/logs/system", cookie=cookie)
            assert status == 200 and isinstance(json.loads(body)["lines"], list)

            status, body, _ = request("/api/status")
            assert status == 401, (status, body)

            config = (Path(directory) / "config" / "config.yaml").read_text(encoding="utf-8")
            assert "DOMAIN,example.com,DIRECT" in config
            assert "mixed-port: 17890" in config
            assert "listen: 0.0.0.0:1053" in config

            # 回归：url-test / fallback 必须 lazy，否则内核 -t 会触发健康检查阻塞启动
            import yaml as _yaml
            groups = _yaml.safe_load(config)["proxy-groups"]
            assert all(g.get("lazy") is True for g in groups
                       if g.get("type") in ("url-test", "fallback")), groups

            # 回归：本地结构校验能识别非法配置
            bad = Path(directory) / "config" / "bad.yaml"
            bad.write_text("rules:\n  - MATCH,PROXY\n", encoding="utf-8")
            local_ok, local_err = RealLocalValidate(str(bad))
            assert local_ok is False and "proxies" in local_err, (local_ok, local_err)
            bad.unlink(missing_ok=True)
            assert RealLocalValidate(str(Path(directory) / "config" / "config.yaml"))[0] is True

            # 回归：内核 -t 超时不应阻塞配置落盘（用假内核实例 + monkeypatch subprocess）
            import subprocess as _subprocess
            fake_kernel = KernelManager.__new__(KernelManager)
            fake_kernel.store = app.store
            fake_kernel.root = Path(directory)
            fake_kernel.kernel_dir = Path(directory) / "kernel"
            original_run = _subprocess.run
            original_binary = KernelManager.binary
            KernelManager.binary = lambda self: Path(sys.executable)

            def timeout_run(*args, **kwargs):
                raise _subprocess.TimeoutExpired(args[0] if args else "mihomo", kwargs.get("timeout", 15))

            _subprocess.run = timeout_run
            try:
                ok, error = RealValidateConfig(fake_kernel, str(Path(directory) / "config" / "config.yaml"))
                assert ok is True and "超时" in error, (ok, error)
            finally:
                _subprocess.run = original_run
                KernelManager.binary = original_binary

            test_socks5_upstream_handshake()
            print("API SMOKE TEST PASSED")
        finally:
            app.stop()


if __name__ == "__main__":
    main()
