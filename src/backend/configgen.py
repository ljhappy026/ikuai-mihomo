"""根据面板状态生成 mihomo 配置。

规则顺序即优先级：直连 > 局域网 > 代理 > 规则集 > MATCH。
生成结果交由 kernel.validate_config 校验后再原子落盘。
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

from settings import Store
from util import ValidationError, valid_domain, valid_ip_or_cidr, valid_port, require


def _dedupe_names(proxies: list) -> list:
    seen: dict[str, int] = {}
    result = []
    for proxy in proxies:
        if not isinstance(proxy, dict) or not proxy.get("name"):
            continue
        name = str(proxy["name"]).strip()[:80]
        count = seen.get(name, 0)
        if count:
            name = f"{name} [{count + 1}]"
        seen[proxy["name"]] = count + 1
        item = copy.deepcopy(proxy)
        item["name"] = name
        result.append(item)
    return result


def collect_proxies(store: Store) -> list:
    """汇总手动节点 + 订阅解析出的节点。"""
    proxies = []
    for node in store.get("nodes"):
        if node.get("enabled", True):
            proxies.append(node)
    for subscription in store.get("subscriptions"):
        if subscription.get("enabled", True):
            for node in subscription.get("proxies", []) or []:
                proxies.append(node)
    return _dedupe_names(proxies)


def build_rules(store: Store, *, global_mode: bool = False) -> list:
    rules = store.get("rules")
    errors = []

    def add_domain(values, target):
        for value in values or []:
            value = str(value).strip().rstrip(".")
            if not value:
                continue
            if not valid_domain(value):
                errors.append(f"非法域名：{value}")
                continue
            if value.startswith("*.") or value.startswith("."):
                suffix = value.lstrip("*.")
                rules_list.append(f"DOMAIN-SUFFIX,{suffix},{target}")
            elif value.startswith("*") and value.endswith("*"):
                rules_list.append(f"DOMAIN-KEYWORD,{value.strip('*')},{target}")
            else:
                rules_list.append(f"DOMAIN,{value},{target}")

    def add_ip(values, target):
        for value in values or []:
            value = str(value).strip()
            if not value:
                continue
            if not valid_ip_or_cidr(value):
                errors.append(f"非法 IP/CIDR：{value}")
                continue
            rules_list.append(f"IP-CIDR,{value},{target},no-resolve")

    rules_list: list[str] = []
    # 1. 用户直连（最高优先级，全局生效）
    add_domain(rules.get("direct_domains"), "DIRECT")
    add_ip(rules.get("direct_ips"), "DIRECT")
    # 2. 局域网直连（预置，防止转发环路）
    add_ip(rules.get("lan_ipv4"), "DIRECT")
    add_ip(rules.get("lan_ipv6"), "DIRECT")
    # 3. 用户强制代理与规则集（全局代理模式下无需逐条分流，MATCH 已覆盖）
    if not global_mode:
        add_domain(rules.get("proxy_domains"), "PROXY")
        add_ip(rules.get("proxy_ips"), "PROXY")
        sources = store.get("sources").get("rule_providers", {})
        for provider in sources.get("active", []) or []:
            if isinstance(provider, dict) and provider.get("name"):
                rules_list.append(f"RULE-SET,{provider['name']},PROXY")
    # 4. 内置兜底：特殊地址直连
    rules_list.append("IP-CIDR,0.0.0.0/8,DIRECT,no-resolve")
    rules_list.append("IP-CIDR,100.64.0.0/10,DIRECT,no-resolve")
    # 5. 默认策略
    rules_list.append("MATCH,PROXY")
    if errors:
        raise ValidationError("；".join(errors[:5]))
    return rules_list


def build_config(store: Store, *, allow_transparent: bool | None = None) -> dict:
    settings = store.get("settings")
    panel_port = int(settings.get("panel_port", 9090))
    proxy_port = int(settings.get("proxy_port", 7890))
    internal_port = int(settings.get("internal_proxy_port", 17890))
    controller_port = int(settings.get("controller_port", 9091))
    for value, label in ((panel_port, "管理端口"), (proxy_port, "代理端口"),
                         (internal_port, "内部代理端口"), (controller_port, "控制端口")):
        require(valid_port(value), f"{label}不合法：{value}")
    require(len({panel_port, proxy_port, internal_port, controller_port}) == 4,
            "管理端口、代理端口、内部端口、控制端口不能重复")

    mode = settings.get("mode", "rule")
    require(mode in ("global", "rule", "direct"), "代理模式不合法")
    if not settings.get("proxy_enabled", True):
        mode = "direct"
    # mihomo 的 global 模式会跳过所有规则，导致直连列表失效。
    # 这里用 rule 模式 + MATCH,PROXY 模拟「全局代理」，保留直连最高优先级。
    kernel_mode = "rule" if mode == "global" else mode

    proxies = collect_proxies(store)
    proxy_names = [proxy["name"] for proxy in proxies] or ["DIRECT"]
    health_url = settings.get("health_check_url") or "https://www.baidu.com"
    groups = [
        {"name": "PROXY", "type": "select", "proxies": ["自动选择", "故障转移"] + proxy_names + ["DIRECT"]},
        # lazy 必须开启：否则内核 -t 校验 / 启动时就做健康检查，节点不可达会阻塞配置落盘和内核启动
        {"name": "自动选择", "type": "url-test", "proxies": proxy_names,
         "url": health_url, "interval": 300, "tolerance": 50, "lazy": True},
        {"name": "故障转移", "type": "fallback", "proxies": proxy_names,
         "url": health_url, "interval": 300, "lazy": True},
    ]

    config: dict = {
        "mixed-port": internal_port,
        "allow-lan": False,
        "bind-address": "127.0.0.1",
        "mode": kernel_mode,
        "log-level": settings.get("log_level", "info"),
        "external-controller": f"127.0.0.1:{controller_port}",
        "secret": settings.get("api_secret", ""),
        "external-ui": "ui",
        "ipv6": True,
        "proxies": proxies,
        "proxy-groups": groups,
        "rules": build_rules(store, global_mode=(mode == "global")),
        "dns": {
            "enable": True,
            "listen": settings.get("dns_listen", "0.0.0.0:1053"),
            "enhanced-mode": "fake-ip",
            "fake-ip-range": "198.18.0.1/16",
            "fake-ip-filter": [
                "*.local", "localhost", "*.lan", "*.arpa",
                "+.msftconnecttest.com", "+.msftncsi.com",
            ],
            "nameserver": settings.get("dns_nameservers", ["223.5.5.5", "119.29.29.29"]),
            "fallback": settings.get("dns_fallback", ["https://223.5.5.5/dns-query"]),
            "fallback-filter": {"geoip": True, "geoip-code": "CN", "ipcidr": ["240.0.0.0/4"]},
        },
        "geodata-mode": True,
        "geodata-loader": "standard",
        "profile": {"store-selected": True},
    }

    # 透明代理：只有容器具备 NET_ADMIN + /dev/net/tun 时才会真正启用
    transparent = bool(settings.get("transparent_enabled", False))
    if allow_transparent is not None:
        transparent = transparent and allow_transparent
    if transparent:
        config["tun"] = {
            "enable": True,
            "device": "MhMomo",
            "stack": "gvisor",
            "auto-route": True,
            "auto-detect-interface": True,
            "auto-redirect": False,
            "route-exclude-address": ["239.0.0.0/8", "224.0.0.0/4"],
            "inet4-address": ["198.19.0.1/30"],
            "inet6-address": ["fdfe:dcba:9876::1/126"],
            "dns-hijack": ["any:53", "tcp://any:53"],
        }
    return config


def write_config(store: Store, data_dir: str, *, allow_transparent: bool | None = None) -> str:
    """生成并原子落盘，返回配置路径。"""
    from util import atomic_write_text

    config = build_config(store, allow_transparent=allow_transparent)
    target = Path(data_dir) / "config" / "config.yaml"
    atomic_write_text(str(target), yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
    return str(target)
