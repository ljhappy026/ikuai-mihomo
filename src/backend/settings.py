"""面板设置与持久化状态。

所有外部更新源都放在 sources.json，不在代码里硬编码唯一地址。
"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

from util import atomic_write_json, hash_password, load_json

_LOCK = threading.RLock()

DEFAULT_USERS = []
DEFAULT_SUBSCRIPTIONS = []
DEFAULT_NODES = []

DEFAULT_RULES = {
    # 优先级最高：所有模式（含 global）下都直连
    "direct_domains": ["localhost", "*.local"],
    "direct_ips": [],
    # 强制走代理
    "proxy_domains": [],
    "proxy_ips": [],
    # 局域网段：默认预置标准私网段
    "lan_ipv4": [
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
    ],
    "lan_ipv6": [
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    ],
}

# 每个源提供多个备选地址，按需切换；用户可在页面新增
DEFAULT_SOURCES = {
    "geoip": {
        "active": "MetaCubeX/geo (metadb)",
        "options": [
            {
                "name": "MetaCubeX/geo (metadb)",
                "url": "https://github.com/MetaCubeX/geo/releases/latest/download/geoip.metadb",
            },
            {
                "name": "Loyalsoldier/geoip (dat)",
                "url": "https://github.com/Loyalsoldier/geoip/releases/latest/download/GeoIP.dat",
            },
            {
                "name": "MetaCubeX/meta-rules-dat (dat)",
                "url": "https://github.com/MetaCubeX/meta-rules-dat/releases/latest/download/geoip.dat",
            },
        ],
        "filename": "geoip.metadb",
    },
    "geosite": {
        "active": "MetaCubeX/geo (dat)",
        "options": [
            {
                "name": "MetaCubeX/geo (dat)",
                "url": "https://github.com/MetaCubeX/geo/releases/latest/download/geosite.dat",
            },
            {
                "name": "Loyalsoldier/geosite (dat)",
                "url": "https://github.com/Loyalsoldier/geosite/releases/latest/download/GeoSite.dat",
            },
            {
                "name": "MetaCubeX/meta-rules-dat (dat)",
                "url": "https://github.com/MetaCubeX/meta-rules-dat/releases/latest/download/geosite.dat",
            },
        ],
        "filename": "geosite.dat",
    },
    "kernel": {
        "release_api": "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest",
        "download_template": "https://github.com/MetaCubeX/mihomo/releases/download/{version}/{asset}",
    },
    "ui": {
        "url": "https://github.com/MetaCubeX/metacubexd/releases/latest/download/compressed-dist.tgz",
    },
    "rule_providers": {
        "active": [],
        "options": [
            {
                "name": "ACL4SSR",
                "url": "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/*.list",
            },
            {
                "name": "Loyalsoldier/clash-rules",
                "url": "https://raw.githubusercontent.com/Loyalsoldier/clash-rules/release/{name}.txt",
            },
        ],
    },
}

DEFAULT_TASKS = {
    "subscription": {"enabled": True, "interval_hours": 12},
    "geoip": {"enabled": True, "interval_hours": 72},
    "geosite": {"enabled": True, "interval_hours": 72},
    "kernel_check": {"enabled": False, "interval_hours": 24},
}

DEFAULT_SETTINGS = {
    "admin_password_hash": hash_password("admin"),
    "panel_port": 9090,
    "proxy_port": 7890,
    "internal_proxy_port": 17890,
    "controller_port": 9091,
    "mode": "rule",              # global / rule / direct
    "proxy_enabled": True,
    "transparent_enabled": False,
    "log_level": "info",
    "allow_lan": True,
    "dns_listen": "0.0.0.0:1053",
    "dns_nameservers": ["223.5.5.5", "119.29.29.29", "https://doh.pub/dns-query"],
    "dns_fallback": ["https://223.5.5.5/dns-query", "8.8.8.8"],
    "health_check_url": "https://www.baidu.com",
    "api_secret": "",
    "session_secret": "",
    "connectivity_targets": [
        {"name": "百度", "url": "https://www.baidu.com"},
        {"name": "GitHub", "url": "https://github.com"},
        {"name": "Google", "url": "https://www.google.com"},
        {"name": "Instagram", "url": "https://www.instagram.com"},
    ],
}


class Store:
    """负责所有 JSON 状态文件的读写，串行化避免并发覆盖。"""

    def __init__(self, data_dir: str):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.paths = {
            "settings": self.root / "settings.json",
            "users": self.root / "users.json",
            "subscriptions": self.root / "subscriptions.json",
            "nodes": self.root / "nodes.json",
            "rules": self.root / "rules.json",
            "sources": self.root / "sources.json",
            "tasks": self.root / "tasks.json",
            "metadata": self.root / "metadata.json",
        }
        self._initialize()

    def _initialize(self) -> None:
        defaults = {
            "settings": DEFAULT_SETTINGS,
            "users": DEFAULT_USERS,
            "subscriptions": DEFAULT_SUBSCRIPTIONS,
            "nodes": DEFAULT_NODES,
            "rules": DEFAULT_RULES,
            "sources": DEFAULT_SOURCES,
            "tasks": DEFAULT_TASKS,
            "metadata": {},
        }
        for key, path in self.paths.items():
            if not path.exists():
                atomic_write_json(path, copy.deepcopy(defaults[key]))
        # 补齐新增字段，兼容旧版本升级
        settings = self.get("settings")
        changed = False
        for key, value in DEFAULT_SETTINGS.items():
            if key not in settings:
                settings[key] = copy.deepcopy(value)
                changed = True
        import secrets
        if not settings.get("session_secret"):
            settings["session_secret"] = secrets.token_urlsafe(32)
            changed = True
        if not settings.get("api_secret"):
            settings["api_secret"] = secrets.token_urlsafe(24)
            changed = True
        # 旧版本默认探测地址在国内直连不可达，会让 url-test 组测速长期失败；升级时自动迁移
        if settings.get("health_check_url") in (
            "https://www.gstatic.com/generate_204", "http://www.gstatic.com/generate_204"
        ):
            settings["health_check_url"] = "https://www.baidu.com"
            changed = True
        if changed:
            self.set("settings", settings)

    def get(self, key: str):
        with _LOCK:
            return load_json(self.paths[key], {})

    def set(self, key: str, value) -> None:
        with _LOCK:
            atomic_write_json(self.paths[key], value)

    def update(self, key: str, patch: dict):
        """合并顶层字段后写回。"""
        with _LOCK:
            current = load_json(self.paths[key], {})
            current.update(patch)
            atomic_write_json(self.paths[key], current)
            return current

    def path(self, key: str) -> Path:
        return self.paths[key]

    def mark_updated(self, key: str, extra: dict | None = None) -> None:
        """记录资源最后更新成功时间。"""
        from util import timestamp
        with _LOCK:
            metadata = load_json(self.paths["metadata"], {})
            entry = {"last_success": timestamp()}
            if extra:
                entry.update(extra)
            metadata[key] = entry
            atomic_write_json(self.paths["metadata"], metadata)

    def metadata(self) -> dict:
        return self.get("metadata")


def source_url(store: Store, category: str) -> str:
    """返回当前选中的源地址；用户自定义源也走同一路径。"""
    sources = store.get("sources")
    config = sources.get(category, {})
    active = config.get("active")
    for option in config.get("options", []):
        if option.get("name") == active:
            return option.get("url", "")
    return ""
