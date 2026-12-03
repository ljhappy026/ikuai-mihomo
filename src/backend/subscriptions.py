"""订阅管理：下载、解析、落盘、定时更新、增删改与单条触发。"""
from __future__ import annotations

import threading
import uuid

from parsers import parse_subscription, parse_share_link
from settings import Store
from util import DownloadError, ValidationError, http_get, require, timestamp, valid_url

_LOCK = threading.RLock()


class SubscriptionManager:
    def __init__(self, store: Store, config_applier):
        self.store = store
        self.apply_config = config_applier  # callable: 生成→校验→热重载

    def list(self) -> list:
        result = []
        for item in self.store.get("subscriptions"):
            public = dict(item)
            public["proxies"] = item.get("proxies", [])
            result.append(public)
        return result

    def add(self, name: str, url: str, user_agent: str = "", enabled: bool = True) -> dict:
        name = (name or "").strip()
        url = (url or "").strip()
        require(bool(name) and len(name) <= 60, "订阅名称不能为空且不能超过 60 字符")
        require(valid_url(url), "订阅链接必须是合法的 http/https URL")
        with _LOCK:
            items = self.store.get("subscriptions")
            item = {
                "id": uuid.uuid4().hex,
                "name": name,
                "url": url,
                "user_agent": user_agent.strip(),
                "enabled": bool(enabled),
                "proxies": [],
                "last_success": "",
                "last_error": "",
                "node_count": 0,
            }
            items.append(item)
            self.store.set("subscriptions", items)
            return item

    def update_item(self, subscription_id: str, patch: dict) -> dict:
        with _LOCK:
            items = self.store.get("subscriptions")
            for index, item in enumerate(items):
                if item.get("id") == subscription_id:
                    for key in ("name", "url", "user_agent", "enabled"):
                        if key in patch:
                            if key == "url":
                                require(valid_url(str(patch[key])), "订阅链接不合法")
                            items[index][key] = patch[key]
                    self.store.set("subscriptions", items)
                    return items[index]
            raise ValidationError("订阅不存在")

    def delete(self, subscription_id: str) -> None:
        with _LOCK:
            items = [item for item in self.store.get("subscriptions") if item.get("id") != subscription_id]
            self.store.set("subscriptions", items)
        self.apply_config()

    def fetch(self, subscription_id: str, *, reload_config: bool = True) -> dict:
        with _LOCK:
            items = self.store.get("subscriptions")
            item = next((i for i in items if i.get("id") == subscription_id), None)
            if not item:
                raise ValidationError("订阅不存在")
            headers = {"User-Agent": item.get("user_agent") or "clash.meta"}
            try:
                raw = http_get(item["url"], timeout=45, retries=3, headers=headers, max_bytes=32 * 1024 * 1024)
                parsed = parse_subscription(raw)
            except (DownloadError, ValidationError, ValueError) as exc:
                item["last_error"] = str(exc)[:300]
                self.store.set("subscriptions", items)
                raise
            item["proxies"] = parsed.get("proxies", [])
            item["node_count"] = len(item["proxies"])
            item["last_success"] = timestamp()
            item["last_error"] = ""
            self.store.set("subscriptions", items)
            self.store.mark_updated(f"subscription:{subscription_id}", {"name": item["name"], "nodes": item["node_count"]})
        if reload_config:
            self.apply_config()
        return {"id": subscription_id, "nodes": item["node_count"], "last_success": item["last_success"]}

    def fetch_all(self) -> dict:
        results = {"success": 0, "failed": 0, "errors": []}
        for item in self.store.get("subscriptions"):
            if not item.get("enabled", True):
                continue
            try:
                self.fetch(item["id"], reload_config=False)
                results["success"] += 1
            except (DownloadError, ValidationError, ValueError) as exc:
                results["failed"] += 1
                results["errors"].append(f"{item.get('name')}: {exc}")
        if results["success"]:
            self.apply_config()
        return results

    def import_one_click(self, content: str, name: str = "导入节点") -> dict:
        """一键导入：既接受分享链接，也接受订阅 URL。"""
        content = (content or "").strip()
        require(bool(content), "导入内容为空")
        share_prefixes = (
            "ss://", "ssr://", "vmess://", "vless://", "trojan://",
            "hysteria://", "hysteria2://", "hy2://", "socks5://",
        )
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        # 单条 http/https 且不是分享链接 → 视为订阅地址
        if len(lines) == 1 and lines[0].lower().startswith(("http://", "https://")) \
                and not lines[0].lower().startswith(share_prefixes):
            subscription = self.add(name, lines[0])
            return self.fetch(subscription["id"])

        links = lines
        nodes = self.store.get("nodes")
        imported = 0
        for link in links:
            try:
                proxy = parse_share_link(link)
                proxy["id"] = uuid.uuid4().hex
                proxy["enabled"] = True
                nodes.append(proxy)
                imported += 1
            except (ValidationError, ValueError):
                continue
        require(imported > 0, "未识别任何可导入的节点或订阅链接")
        self.store.set("nodes", nodes)
        self.apply_config()
        return {"imported_nodes": imported}
