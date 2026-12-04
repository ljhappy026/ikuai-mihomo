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
            print("API SMOKE TEST PASSED")
        finally:
            app.stop()


if __name__ == "__main__":
    main()
