"""规则列表管理：直连 / 代理 / 局域网 IP 三组列表的增删改与校验。"""
from __future__ import annotations

import threading

from settings import DEFAULT_RULES, Store
from util import ValidationError, require, valid_domain, valid_ip_or_cidr

_FIELDS = {
    "direct_domains", "direct_ips", "proxy_domains", "proxy_ips", "lan_ipv4", "lan_ipv6"
}
_VALIDATORS = {
    "direct_domains": valid_domain,
    "proxy_domains": valid_domain,
    "direct_ips": valid_ip_or_cidr,
    "proxy_ips": valid_ip_or_cidr,
    "lan_ipv4": valid_ip_or_cidr,
    "lan_ipv6": valid_ip_or_cidr,
}
_LOCK = threading.RLock()


class RuleManager:
    def __init__(self, store: Store, config_applier):
        self.store = store
        self.apply_config = config_applier

    def get(self) -> dict:
        rules = dict(DEFAULT_RULES)
        rules.update(self.store.get("rules"))
        return rules

    def set_field(self, field: str, values: list) -> dict:
        require(field in _FIELDS, "未知规则字段")
        require(isinstance(values, list), "规则值必须是数组")
        cleaned = []
        for value in values:
            text = str(value).strip()
            if not text:
                continue
            require(_VALIDATORS[field](text), f"非法规则值：{text}")
            if text not in cleaned:
                cleaned.append(text)
        with _LOCK:
            rules = self.get()
            rules[field] = cleaned
            self.store.set("rules", rules)
        self.apply_config()
        return self.get()

    def bulk_set(self, patch: dict) -> dict:
        require(isinstance(patch, dict), "请求体必须是对象")
        for field, values in patch.items():
            require(field in _FIELDS, f"未知规则字段：{field}")
            require(isinstance(values, list), f"{field} 必须是数组")
            for value in values:
                require(_VALIDATORS[field](str(value).strip()), f"非法规则值：{value}")
        with _LOCK:
            rules = self.get()
            for field, values in patch.items():
                rules[field] = list(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))
            self.store.set("rules", rules)
        self.apply_config()
        return self.get()

    def reset_lan(self) -> dict:
        with _LOCK:
            rules = self.get()
            rules["lan_ipv4"] = list(DEFAULT_RULES["lan_ipv4"])
            rules["lan_ipv6"] = list(DEFAULT_RULES["lan_ipv6"])
            self.store.set("rules", rules)
        self.apply_config()
        return self.get()
