"""订阅与分享链接解析：Clash YAML / SS / SSR / VMess / VLESS / Trojan / Hysteria。

输出统一为 mihomo `proxies` 条目（dict），并做字段白名单过滤，
避免订阅里的未知字段导致内核启动失败。
"""
from __future__ import annotations

import base64
import binascii
import json
import urllib.parse
from typing import Any

import yaml

from util import ValidationError, valid_domain, valid_ip, valid_port


def _b64decode(value: str) -> bytes:
    value = (value or "").strip()
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(value + padding)
    except (ValueError, binascii.Error):
        try:
            return base64.b64decode(value + padding, validate=False)
        except (ValueError, binascii.Error):
            raise ValidationError("Base64 解码失败")


def _b64text(value: str) -> str:
    return _b64decode(value).decode("utf-8", errors="replace")


def _unquote(value: str) -> str:
    return urllib.parse.unquote(value or "")


def _clean_name(value: str, fallback: str) -> str:
    value = _unquote(value or "").strip()
    value = value.replace("\n", " ").replace("\r", " ")[:80]
    return value or fallback


def _check_server(server: str, port) -> None:
    if not (valid_domain(server) or valid_ip(server)):
        raise ValidationError(f"服务器地址不合法：{server}")
    if not valid_port(port):
        raise ValidationError(f"端口不合法：{port}")


def _query(params: dict) -> dict:
    """把 urllib 解析出的 query 列表压成单值字典。"""
    return {key: values[0] for key, values in params.items() if values}


def _bool(value, default=False) -> bool:
    if value is None:
        return default
    return str(value).lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------- 各协议

def parse_ss(url: str) -> dict:
    raw = url[5:]
    fragment = ""
    if "#" in raw:
        raw, fragment = raw.split("#", 1)
    name = _clean_name(fragment, "SS")
    # 两种常见格式：ss://base64(method:pass@host:port) 与 ss://base64(method:pass)@host:port
    if "@" in raw:
        userinfo, serverpart = raw.rsplit("@", 1)
        try:
            decoded = _b64text(userinfo)
        except ValidationError:
            decoded = userinfo
        method, _, password = decoded.partition(":")
    else:
        decoded = _b64text(raw)
        method, _, rest = decoded.partition(":")
        if "@" not in rest:
            raise ValidationError("SS 链接缺少服务器地址")
        password, _, serverpart = rest.rpartition("@")
    # 去掉 plugin 查询串
    plugin = ""
    if "?" in serverpart:
        serverpart, query = serverpart.split("?", 1)
        plugin = _unquote(query)
    if ":" not in serverpart:
        raise ValidationError("SS 链接缺少端口")
    server, _, port = serverpart.rpartition(":")
    _check_server(server, port)
    result = {
        "name": name, "type": "ss", "server": server, "port": int(port),
        "cipher": method.strip(), "password": password,
    }
    if plugin.startswith("plugin="):
        result["plugin"] = plugin[len("plugin="):]
    return result


def parse_ssr(url: str) -> dict:
    payload = _b64text(url[6:]).strip()
    if "?" in payload:
        main, query = payload.split("?", 1)
        params = _query(urllib.parse.parse_qs(query))
    else:
        main, params = payload, {}
    parts = main.split(":")
    if len(parts) < 6:
        raise ValidationError("SSR 链接字段不足")
    server, port, protocol, method, obfs, encoded_password = parts[:6]
    _check_server(server, port)
    remarks = _b64text(params.get("remarks", "")) if params.get("remarks") else ""
    result = {
        "name": _clean_name(remarks, "SSR"),
        "type": "ssr", "server": server, "port": int(port),
        "cipher": method, "password": _b64text(encoded_password),
        "protocol": protocol, "obfs": obfs,
    }
    if params.get("obfsparam"):
        result["obfs-param"] = _b64text(params["obfsparam"])
    if params.get("protoparam"):
        result["protocol-param"] = _b64text(params["protoparam"])
    return result


def parse_vmess(url: str) -> dict:
    data = json.loads(_b64text(url[8:]))
    server = str(data.get("add", ""))
    port = data.get("port")
    _check_server(server, port)
    network = str(data.get("net", "tcp")).lower()
    result: dict[str, Any] = {
        "name": _clean_name(str(data.get("ps", "")), "VMess"),
        "type": "vmess", "server": server, "port": int(port),
        "uuid": str(data.get("id", "")),
        "alterId": int(data.get("aid", 0) or 0),
        "cipher": "auto",
    }
    if data.get("scy") and data["scy"] != "auto":
        result["cipher"] = str(data["scy"])
    tls = str(data.get("tls", "")).lower() == "tls"
    if tls:
        result["tls"] = True
        if data.get("sni"):
            result["servername"] = str(data["sni"])
        if data.get("allowInsecure") in (True, "true", 1, "1"):
            result["skip-cert-verify"] = True
    if network != "tcp":
        result["network"] = network
    if network == "ws":
        opts = {"path": str(data.get("path", "/"))}
        if data.get("host"):
            opts["headers"] = {"Host": str(data["host"])}
        result["ws-opts"] = opts
    elif network == "grpc":
        result["grpc-opts"] = {"grpc-service-name": str(data.get("path", ""))}
    elif network == "h2":
        opts = {"path": str(data.get("path", "/"))}
        if data.get("host"):
            hosts = data["host"] if isinstance(data["host"], list) else [data["host"]]
            opts["headers"] = {"Host": hosts}
        result["h2-opts"] = opts
    return result


def parse_vless(url: str) -> dict:
    parsed = urllib.parse.urlparse(url)
    server = parsed.hostname or ""
    _check_server(server, parsed.port)
    params = _query(urllib.parse.parse_qs(parsed.query))
    name = _clean_name(parsed.fragment, "VLESS")
    result: dict[str, Any] = {
        "name": name, "type": "vless", "server": server, "port": int(parsed.port),
        "uuid": _unquote(parsed.username),
        "network": params.get("type", "tcp"),
    }
    if params.get("flow"):
        result["flow"] = params["flow"]
    security = params.get("security", "").lower()
    if security in ("tls", "reality"):
        result["tls"] = True
        result["servername"] = params.get("sni", params.get("host", server))
        result["client-fingerprint"] = params.get("fp", "chrome")
        if params.get("allowInsecure") in ("1", "true"):
            result["skip-cert-verify"] = True
    if security == "reality":
        result["reality-opts"] = {
            "public-key": params.get("pbk", ""),
            "short-id": params.get("sid", ""),
        }
    network = result["network"]
    if network == "ws":
        opts = {"path": params.get("path", "/")}
        if params.get("host"):
            opts["headers"] = {"Host": params["host"]}
        result["ws-opts"] = opts
    elif network == "grpc":
        result["grpc-opts"] = {"grpc-service-name": params.get("serviceName", "")}
    return result


def parse_trojan(url: str) -> dict:
    parsed = urllib.parse.urlparse(url)
    server = parsed.hostname or ""
    _check_server(server, parsed.port)
    params = _query(urllib.parse.parse_qs(parsed.query))
    result: dict[str, Any] = {
        "name": _clean_name(parsed.fragment, "Trojan"),
        "type": "trojan", "server": server, "port": int(parsed.port),
        "password": _unquote(parsed.username),
    }
    if params.get("sni") or params.get("host"):
        result["sni"] = params.get("sni") or params["host"]
    if params.get("allowInsecure") in ("1", "true"):
        result["skip-cert-verify"] = True
    if params.get("fp"):
        result["client-fingerprint"] = params["fp"]
    network = params.get("type", "tcp")
    if network != "tcp":
        result["network"] = network
    if network == "ws":
        opts = {"path": params.get("path", "/")}
        if params.get("host"):
            opts["headers"] = {"Host": params["host"]}
        result["ws-opts"] = opts
    elif network == "grpc":
        result["grpc-opts"] = {"grpc-service-name": params.get("serviceName", "")}
    return result


def parse_hysteria(url: str) -> dict:
    parsed = urllib.parse.urlparse(url)
    server = parsed.hostname or ""
    _check_server(server, parsed.port)
    params = _query(urllib.parse.parse_qs(parsed.query))
    is_v2 = parsed.scheme in ("hysteria2", "hy2")
    result: dict[str, Any] = {
        "name": _clean_name(parsed.fragment, "Hysteria"),
        "type": "hysteria2" if is_v2 else "hysteria",
        "server": server, "port": int(parsed.port),
    }
    if is_v2:
        result["password"] = _unquote(parsed.username) or params.get("password", "")
        if params.get("sni") or params.get("host"):
            result["sni"] = params.get("sni") or params["host"]
        if params.get("insecure") in ("1", "true"):
            result["skip-cert-verify"] = True
        if params.get("obfs"):
            result["obfs"] = params["obfs"]
            result["obfs-password"] = params.get("obfs-password", "")
    else:
        result["auth-str"] = params.get("auth", _unquote(parsed.username))
        result["protocol"] = params.get("protocol", "udp")
        if params.get("alpn"):
            result["alpn"] = [part for part in params["alpn"].split(",") if part]
        if params.get("obfs"):
            result["obfs"] = params["obfs"]
        if params.get("insecure") in ("1", "true"):
            result["skip-cert-verify"] = True
    for key in ("up", "down"):
        if params.get(key):
            result[key] = params[key]
    return result


def parse_simple(url: str) -> dict:
    """http / socks5 分享链接。"""
    parsed = urllib.parse.urlparse(url)
    server = parsed.hostname or ""
    _check_server(server, parsed.port)
    result = {
        "name": _clean_name(parsed.fragment, parsed.scheme.upper()),
        "type": parsed.scheme.lower().replace("socks5", "socks5"),
        "server": server, "port": int(parsed.port),
    }
    if parsed.username:
        result["username"] = _unquote(parsed.username)
    if parsed.password:
        result["password"] = _unquote(parsed.password)
    return result


PARSERS = {
    "ss": parse_ss, "ssr": parse_ssr, "vmess": parse_vmess,
    "vless": parse_vless, "trojan": parse_trojan,
    "hysteria": parse_hysteria, "hysteria2": parse_hysteria,
    "hy2": parse_hysteria, "http": parse_simple, "https": parse_simple,
    "socks5": parse_simple, "socks": parse_simple,
}


def parse_share_link(url: str) -> dict:
    """解析单条分享链接。"""
    url = (url or "").strip()
    if not url:
        raise ValidationError("链接为空")
    scheme = url.split("://", 1)[0].lower() if "://" in url else ""
    parser = PARSERS.get(scheme)
    if not parser:
        raise ValidationError(f"不支持的协议：{scheme or '未知'}")
    return parser(url)


def parse_clash_yaml(raw: str | bytes) -> dict:
    """解析 Clash YAML 订阅，返回 {proxies, proxy_providers}。"""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    text = raw.strip()
    if not text.startswith(("proxies:", "proxy-groups:", "port:", "mixed-port:", "rules:")):
        try:
            text = _b64text(text)
        except ValidationError:
            pass
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValidationError(f"Clash YAML 解析失败：{exc}") from None
    if not isinstance(data, dict):
        raise ValidationError("Clash 配置根节点必须是映射")
    proxies = data.get("proxies") or []
    if not isinstance(proxies, list):
        proxies = []
    providers = data.get("proxy-providers") or {}
    if not isinstance(providers, dict):
        providers = {}
    return {"proxies": [p for p in proxies if isinstance(p, dict)], "proxy_providers": providers}


def parse_subscription(raw: bytes | str) -> dict:
    """自动识别订阅格式：Clash YAML / 分享链接集合 / base64 分享链接集合。"""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    stripped = (text or "").strip()
    if not stripped:
        raise ValidationError("订阅内容为空")
    # 优先尝试 YAML 结构
    if any(line.startswith(("proxies:", "proxy-providers:", "mixed-port:", "port:", "rules:")) for line in stripped.splitlines()):
        return parse_clash_yaml(stripped)
    results = []
    errors = []
    for line in stripped.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "://" not in line:
            continue
        try:
            results.append(parse_share_link(line))
        except (ValidationError, ValueError, json.JSONDecodeError, KeyError) as exc:
            errors.append(str(exc))
    if results:
        return {"proxies": results, "proxy_providers": {}, "errors": errors[:5]}
    # 纯 base64 分享链接集合
    try:
        decoded = _b64text(stripped.replace("\n", ""))
    except ValidationError:
        decoded = ""
    for line in decoded.splitlines():
        line = line.strip()
        if "://" not in line:
            continue
        try:
            results.append(parse_share_link(line))
        except (ValidationError, ValueError, json.JSONDecodeError, KeyError) as exc:
            errors.append(str(exc))
    if not results:
        raise ValidationError("未能识别任何节点：" + (errors[0] if errors else "内容格式不受支持"))
    return {"proxies": results, "proxy_providers": {}, "errors": errors[:5]}
