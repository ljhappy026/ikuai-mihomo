"""节点管理：增删改、Ping / TCPing / URL 连通性测速、切换当前节点。"""
from __future__ import annotations

import ipaddress
import socket
import subprocess
import threading
import time
import uuid

from parsers import parse_share_link
from settings import Store
from util import ValidationError, require



class NodeManager:
    def __init__(self, store: Store, kernel, config_applier):
        self.store = store
        self.kernel = kernel
        self.apply_config = config_applier

    def _all_nodes(self) -> list:
        result = []
        for node in self.store.get("nodes"):
            item = dict(node)
            item["source"] = "manual"
            result.append(item)
        for sub in self.store.get("subscriptions"):
            for node in sub.get("proxies", []) or []:
                item = dict(node)
                item["source"] = sub.get("name", "subscription")
                item["subscription_id"] = sub.get("id")
                result.append(item)
        return result

    def list(self) -> list:
        return self._all_nodes()

    def add(self, link: str) -> dict:
        proxy = parse_share_link(link)
        proxy["id"] = uuid.uuid4().hex
        proxy["enabled"] = True
        nodes = self.store.get("nodes")
        nodes.append(proxy)
        self.store.set("nodes", nodes)
        self.apply_config()
        return proxy

    def add_config(self, config: dict) -> dict:
        require(isinstance(config, dict) and config.get("type"), "节点配置必须包含 type 字段")
        proxy = dict(config)
        proxy["id"] = uuid.uuid4().hex
        proxy.setdefault("name", f"{proxy['type']}-{proxy['id'][:6]}")
        proxy.setdefault("enabled", True)
        server = str(proxy.get("server", ""))
        try:
            ipaddress.ip_address(server)
        except ValueError:
            from util import valid_domain
            require(valid_domain(server), "服务器地址不合法")
        require(str(proxy.get("port", "")).isdigit() and 1 <= int(proxy["port"]) <= 65535, "端口不合法")
        nodes = self.store.get("nodes")
        nodes.append(proxy)
        self.store.set("nodes", nodes)
        self.apply_config()
        return proxy

    def update(self, node_id: str, patch: dict) -> dict:
        nodes = self.store.get("nodes")
        for index, node in enumerate(nodes):
            if node.get("id") == node_id:
                for key, value in patch.items():
                    if key in ("id", "source", "subscription_id"):
                        continue
                    nodes[index][key] = value
                self.store.set("nodes", nodes)
                self.apply_config()
                return nodes[index]
        raise ValidationError("手动节点不存在（订阅节点请在订阅页更新）")

    def delete(self, node_id: str) -> None:
        nodes = [node for node in self.store.get("nodes") if node.get("id") != node_id]
        self.store.set("nodes", nodes)
        self.apply_config()

    def switch(self, name: str) -> dict:
        """切换 PROXY 策略组当前生效节点。"""
        require(bool(name), "节点名称不能为空")
        if not self.kernel.is_running():
            raise ValidationError(
                "内核未运行，无法切换节点。请到「运行状态」页确认配置已应用；"
                "若日志显示配置校验失败，请检查节点可用性后重试"
            )
        self.kernel.select_proxy("PROXY", name)
        return {"name": name}

    @staticmethod
    def _resolve(host: str) -> str | None:
        try:
            return socket.gethostbyname(host)
        except OSError:
            return None

    def test_ping(self, name: str, count: int = 4) -> dict:
        node = next((n for n in self._all_nodes() if n.get("name") == name), None)
        require(node is not None, "节点不存在")
        host = node.get("server", "")
        require(bool(host), "节点缺少服务器地址")
        try:
            result = subprocess.run(
                ["ping", "-c", str(count), "-W", "2", host],
                capture_output=True, text=True, timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"name": name, "type": "ping", "ok": False, "error": str(exc)}
        output = result.stdout or ""
        latency = None
        if "min/avg/max" in output:
            try:
                latency = float(output.split("min/avg/max")[1].split("=")[1].split("/")[1])
            except (IndexError, ValueError):
                pass
        return {
            "name": name, "type": "ping", "ok": result.returncode == 0,
            "latency_ms": latency, "packet_loss": "100%" if result.returncode else "0%",
        }

    def test_tcping(self, name: str, timeout: float = 3.0) -> dict:
        node = next((n for n in self._all_nodes() if n.get("name") == name), None)
        require(node is not None, "节点不存在")
        host = node.get("server", "")
        port = int(node.get("port", 0) or 0)
        require(bool(host) and port > 0, "节点缺少服务器或端口")
        started = time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                elapsed = (time.monotonic() - started) * 1000
            return {"name": name, "type": "tcping", "ok": True, "latency_ms": round(elapsed, 2)}
        except OSError as exc:
            return {"name": name, "type": "tcping", "ok": False, "error": str(exc)}

    def test_url(self, name: str, url: str | None = None, timeout: int = 5000) -> dict:
        settings = self.store.get("settings")
        target = url or settings.get("health_check_url") or "https://www.baidu.com"
        try:
            result = self.kernel.delay(name, target, timeout)
        except Exception as exc:  # noqa: BLE001 - 内核 API 异常统一转成测试结果
            return {"name": name, "type": "url", "ok": False, "error": str(exc)}
        delay = result.get("delay")
        return {"name": name, "type": "url", "ok": delay is not None, "latency_ms": delay}

    def test(self, name: str, kind: str, url: str | None = None) -> dict:
        if kind == "ping":
            return self.test_ping(name)
        if kind == "tcping":
            return self.test_tcping(name)
        if kind == "url":
            return self.test_url(name, url)
        raise ValidationError("测试类型必须是 ping / tcping / url")
