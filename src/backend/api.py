"""Web 管理台 HTTP 服务与 REST API。"""
from __future__ import annotations

import concurrent.futures
import json
import mimetypes
import os
import re
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from auth import COOKIE_NAME, UserManager, make_token, verify_token
from util import ValidationError, classify_network_error, log_line

_WEB_ROOT = Path(os.environ.get("WEB_ROOT", "/app/web"))


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status
        self.message = message


class WebServer:
    def __init__(self, app, port: int):
        self.app = app
        self.port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        handler = make_handler(self.app)
        self._server = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, name="web-panel", daemon=True)
        self._thread.start()
        log_line(self.app.system_log, f"管理台已监听 0.0.0.0:{self.port}")

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ikuai-mihomo/1.0"

        def log_message(self, fmt, *args):
            # 不把每个静态资源请求写进系统日志
            return

        # ---------------------------------------------------------- 基础响应

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, status: int = 200, extra: dict | None = None):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", extra)

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError:
                raise ApiError("Content-Length 不合法")
            if length <= 0:
                return {}
            if length > 4 * 1024 * 1024:
                raise ApiError("请求体过大")
            raw = self.rfile.read(length)
            try:
                value = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ApiError("请求体不是合法 JSON")
            if not isinstance(value, dict):
                raise ApiError("请求体必须是 JSON 对象")
            return value

        def _cookie(self):
            raw = self.headers.get("Cookie", "")
            for part in raw.split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE_NAME:
                    return value
            return ""

        def _authorized(self) -> bool:
            settings = app.store.get("settings")
            return verify_token(settings.get("session_secret", ""), self._cookie())

        def _require_auth(self):
            if not self._authorized():
                raise ApiError("登录已过期，请重新登录", 401)

        # ---------------------------------------------------------- 路由入口

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def do_HEAD(self):
            self._dispatch("GET")

        def _dispatch(self, method: str):
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            self._responded = False
            try:
                if path.startswith("/api/"):
                    if path != "/api/login" and path != "/api/session":
                        self._require_auth()
                    result = self._api(method, path, query)
                    if not self._responded:
                        self._json(result)
                elif path.startswith("/clash/"):
                    self._require_auth()
                    self._reverse_proxy(method, path[len("/clash/"):], self.rfile.read(
                        int(self.headers.get("Content-Length", 0) or 0)))
                elif path.startswith("/ui/"):
                    self._serve_ui(path[len("/ui/"):])
                else:
                    self._serve_static(path)
            except ApiError as exc:
                self._json({"error": exc.message}, exc.status)
            except ValidationError as exc:
                self._json({"error": str(exc)}, 400)
            except Exception as exc:  # noqa: BLE001 - 统一返回结构化错误
                log_line(app.system_log, f"API 异常 {method} {path}: {exc}", "ERROR")
                self._json({"error": str(exc)}, 500)

        # ---------------------------------------------------------- API

        def _api(self, method: str, path: str, query: dict):
            # 登录 / 会话
            if path == "/api/login" and method == "POST":
                body = self._body()
                if not app.users.check_admin(str(body.get("password", ""))):
                    log_line(app.system_log, "管理台登录失败", "WARN")
                    raise ApiError("密码错误", 403)
                settings = app.store.get("settings")
                token = make_token(settings["session_secret"])
                self._json({"ok": True},
                           extra={"Set-Cookie": f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=43200"})
                self._responded = True
                return {"ok": True}
            if path == "/api/login" and method == "GET":
                return {"logged_in": self._authorized()}
            if path == "/api/logout" and method == "POST":
                self._json({"ok": True}, extra={"Set-Cookie": f"{COOKIE_NAME}=; Path=/; HttpOnly; Max-Age=0"})
                self._responded = True
                return {"ok": True}
            if path == "/api/session":
                return {"logged_in": self._authorized()}

            # 运行状态
            if path == "/api/status" and method == "GET":
                return app.status()
            if path == "/api/status/connectivity" and method == "POST":
                return app.connectivity()

            # 内核
            if path == "/api/kernel" and method == "GET":
                return app.kernel_info()
            if path == "/api/kernel/check" and method == "POST":
                return app.kernel.check_latest()
            if path == "/api/kernel/update" and method == "POST":
                return app.kernel.update()

            # 设置
            if path == "/api/settings" and method == "GET":
                settings = dict(app.store.get("settings"))
                settings.pop("session_secret", None)
                settings.pop("admin_password_hash", None)
                return settings
            if path == "/api/settings" and method == "PUT":
                return app.update_settings(self._body())
            if path == "/api/admin/password" and method == "PUT":
                app.users.set_admin_password(str(self._body().get("password", "")))
                return {"ok": True}

            # 代理用户
            if path == "/api/users" and method == "GET":
                return {"users": app.users.list()}
            if path == "/api/users" and method == "POST":
                body = self._body()
                return app.users.add(str(body.get("username", "")), str(body.get("password", "")),
                                     bool(body.get("enabled", True)))
            match = re.fullmatch(r"/api/users/([^/]+)", path)
            if match and method == "PUT":
                return app.users.update(match.group(1), self._body())
            if match and method == "DELETE":
                app.users.delete(match.group(1))
                return {"ok": True}

            # 订阅
            if path == "/api/subscriptions" and method == "GET":
                return {"subscriptions": app.subscriptions.list()}
            if path == "/api/subscriptions" and method == "POST":
                body = self._body()
                return app.subscriptions.add(str(body.get("name", "")), str(body.get("url", "")),
                                             str(body.get("user_agent", "")), bool(body.get("enabled", True)))
            if path == "/api/subscriptions/update-all" and method == "POST":
                return app.subscriptions.fetch_all()
            match = re.fullmatch(r"/api/subscriptions/([^/]+)", path)
            if match and method == "PUT":
                return app.subscriptions.update_item(match.group(1), self._body())
            if match and method == "DELETE":
                app.subscriptions.delete(match.group(1))
                return {"ok": True}
            match = re.fullmatch(r"/api/subscriptions/([^/]+)/update", path)
            if match and method == "POST":
                return app.subscriptions.fetch(match.group(1))

            # 一键导入
            if path == "/api/import" and method == "POST":
                body = self._body()
                return app.subscriptions.import_one_click(str(body.get("content", "")), str(body.get("name", "导入节点")))

            # 节点
            if path == "/api/nodes" and method == "GET":
                return {"nodes": app.nodes.list()}
            if path == "/api/nodes" and method == "POST":
                return app.nodes.add(str(self._body().get("link", "")))
            if path == "/api/nodes/config" and method == "POST":
                return app.nodes.add_config(self._body())
            if path == "/api/nodes/switch" and method == "POST":
                return app.nodes.switch(str(self._body().get("name", "")))
            if path == "/api/nodes/test" and method == "POST":
                body = self._body()
                return app.nodes.test(str(body.get("name", "")), str(body.get("kind", "url")), body.get("url"))
            match = re.fullmatch(r"/api/nodes/([^/]+)", path)
            if match and method == "PUT":
                return app.nodes.update(match.group(1), self._body())
            if match and method == "DELETE":
                app.nodes.delete(match.group(1))
                return {"ok": True}

            # 规则管理（资源源）
            if path == "/api/sources" and method == "GET":
                return {"sources": app.geo.sources(), "status": app.geo.status()}
            match = re.fullmatch(r"/api/sources/(geoip|geosite)/active", path)
            if match and method == "PUT":
                return app.geo.set_active(match.group(1), str(self._body().get("name", "")))
            match = re.fullmatch(r"/api/sources/(geoip|geosite)", path)
            if match and method == "POST":
                body = self._body()
                return app.geo.add_source(match.group(1), str(body.get("name", "")), str(body.get("url", "")))
            match = re.fullmatch(r"/api/sources/(geoip|geosite)/([^/]+)", path)
            if match and method == "DELETE":
                return app.geo.remove_source(match.group(1), match.group(2))
            match = re.fullmatch(r"/api/geo/(geoip|geosite)/update", path)
            if match and method == "POST":
                return app.geo.update(match.group(1))
            if path == "/api/geo/update-all" and method == "POST":
                return app.geo.update_all()

            # 规则列表
            if path == "/api/rules" and method == "GET":
                return app.rules.get()
            if path == "/api/rules" and method == "PUT":
                return app.rules.bulk_set(self._body())
            match = re.fullmatch(r"/api/rules/([a-z0-9_]+)", path)
            if match and method == "PUT":
                return app.rules.set_field(match.group(1), self._body().get("values", []))
            if path == "/api/rules/reset-lan" and method == "POST":
                return app.rules.reset_lan()

            # 定时任务
            if path == "/api/tasks" and method == "GET":
                return app.scheduler.config()
            match = re.fullmatch(r"/api/tasks/([a-z_]+)", path)
            if match and method == "PUT":
                body = self._body()
                return app.scheduler.set(match.group(1), bool(body.get("enabled")), body.get("interval_hours", 24))

            # 日志
            match = re.fullmatch(r"/api/logs/(system|access)", path)
            if match and method == "GET":
                return {"lines": app.read_log(match.group(1), int(query.get("lines", ["300"])[0]))}
            if match and method == "DELETE":
                app.clear_log(match.group(1))
                return {"ok": True}

            # 配置
            if path == "/api/config" and method == "GET":
                return {"yaml": app.current_config_text()}
            if path == "/api/config/apply" and method == "POST":
                app.apply_config()
                return {"ok": True}
            if path == "/api/ui/install" and method == "POST":
                return app.install_ui()

            raise ApiError("接口不存在", 404)

        # ---------------------------------------------------------- 静态资源

        def _serve_static(self, path: str):
            if path in ("/", ""):
                path = "/index.html"
            target = (_WEB_ROOT / path.lstrip("/")).resolve()
            if not str(target).startswith(str(_WEB_ROOT.resolve())) or not target.is_file():
                self._send(404, b"Not Found", "text/plain; charset=utf-8")
                return
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
                content_type += "; charset=utf-8"
            self._send(200, target.read_bytes(), content_type)

        def _serve_ui(self, path: str):
            ui_root = Path(str(app.data_dir)) / "config" / "ui"
            target = (ui_root / (path or "index.html")).resolve()
            if not target.is_file() or not str(target).startswith(str(ui_root.resolve())):
                self._send(200,
                           "<!doctype html><meta charset='utf-8'><h3>节点面板未安装</h3><p>请先在管理台下载 metacubexd 面板资源。</p>".encode("utf-8"),
                           "text/html; charset=utf-8")
                return
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            self._send(200, target.read_bytes(), content_type)

        def _reverse_proxy(self, method: str, path: str, body: bytes):
            settings = app.store.get("settings")
            port = int(settings.get("controller_port", 9091))
            secret = settings.get("api_secret", "")
            url = f"http://127.0.0.1:{port}/{path}"
            headers = {"Content-Type": self.headers.get("Content-Type", "application/json")}
            if secret:
                headers["Authorization"] = f"Bearer {secret}"
            request = urllib.request.Request(url, data=body or None, headers=headers, method=method)
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(request, timeout=20) as response:
                    data = response.read()
                    content_type = response.headers.get("Content-Type", "application/json")
                    status = response.status
            except urllib.error.HTTPError as exc:
                data, content_type, status = exc.read(), "application/json", exc.code
            except (urllib.error.URLError, OSError) as exc:
                raise ApiError(f"内核接口不可用：{classify_network_error(exc)}", 502) from None
            self._send(status, data, content_type)

    return Handler


def check_target(url: str, use_proxy: bool, proxy_url: str) -> dict:
    """连通性探测：可选经过本地代理。"""
    name = urllib.parse.urlparse(url).netloc or url
    try:
        handlers = []
        if use_proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        opener = urllib.request.build_opener(*handlers)
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ikuai-mihomo"})
        with opener.open(request, timeout=10) as response:
            return {"name": name, "url": url, "ok": True, "status": response.status}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"name": name, "url": url, "ok": False, "error": classify_network_error(exc)}
