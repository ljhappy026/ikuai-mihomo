"""通用工具：原子写入、输入校验、HTTP 下载、日志。

设计原则：
- 所有持久化写入都走原子替换，避免容器重启或进程被杀时产生半截文件。
- 所有外部输入（域名、IP、端口、URL、账号）必须先过校验，再进入 mihomo 配置。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_LOG_LOCK = threading.Lock()
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$"
)
_SIMPLE_HOST_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")


class ValidationError(ValueError):
    """用户输入不合法。"""


class DownloadError(RuntimeError):
    """外部资源下载失败。"""


# --------------------------------------------------------------------------- 日志

def now_str() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log_line(log_path: str, message: str, level: str = "INFO") -> None:
    """追加一行系统日志，线程安全。"""
    line = f"{now_str()} [{level}] {message}\n"
    try:
        with _LOG_LOCK:
            with open(log_path, "a", encoding="utf-8") as stream:
                stream.write(line)
    except OSError:
        pass


# --------------------------------------------------------------------------- 文件

def atomic_write_bytes(path: str | Path, data: bytes, mode: int = 0o600) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_write_text(path: str | Path, text: str, mode: int = 0o600) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode)


def atomic_write_json(path: str | Path, obj, mode: int = 0o600) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n", mode)


def load_json(path: str | Path, default):
    path = Path(path)
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream)
    except (OSError, ValueError):
        return default
    return value if value is not None else default


# --------------------------------------------------------------------------- 校验

def valid_domain(value: str) -> bool:
    """校验普通域名；允许 *.example.com 与以点开头的后缀写法。"""
    value = (value or "").strip().rstrip(".")
    if value.startswith("*."):
        value = value[2:]
    if value.startswith("."):
        value = value[1:]
    if not value:
        return False
    if _DOMAIN_RE.match(value):
        return True
    # 允许单标签主机名（局域网常见），但不接受空白与非法字符
    return bool(_SIMPLE_HOST_RE.match(value))


def valid_ip(value: str) -> bool:
    try:
        ipaddress.ip_address((value or "").strip())
        return True
    except ValueError:
        return False


def valid_cidr(value: str) -> bool:
    try:
        ipaddress.ip_network((value or "").strip(), strict=False)
        return True
    except ValueError:
        return False


def valid_ip_or_cidr(value: str) -> bool:
    return valid_ip(value) or valid_cidr(value)


def valid_port(value) -> bool:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return False
    return 1 <= port <= 65535


def valid_url(value: str, schemes=("http", "https")) -> bool:
    try:
        parsed = urllib.parse.urlparse((value or "").strip())
    except ValueError:
        return False
    return parsed.scheme in schemes and bool(parsed.netloc) and "\n" not in value


def valid_username(value: str) -> bool:
    """mihomo 认证用户名不能含冒号。"""
    value = value or ""
    return bool(value.strip()) and ":" not in value and "\n" not in value and "\r" not in value and len(value) <= 64


def valid_password(value: str) -> bool:
    value = value or ""
    if not value or len(value) > 128:
        return False
    return all(ch.isprintable() for ch in value)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 120000)
    return f"pbkdf2_sha256${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt, digest = encoded.split("$", 2)
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hash_password(password, salt).split("$", 2)[2]
        return secrets.compare_digest(candidate, digest)
    except (ValueError, TypeError):
        return False


# --------------------------------------------------------------------------- 下载

def classify_network_error(error: BaseException) -> str:
    """把底层异常归类为可读原因，不回显远端响应体。"""
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "TLS 证书校验失败"
    if isinstance(reason, ssl.SSLError):
        return "TLS 连接失败"
    if isinstance(reason, socket.gaierror):
        return "DNS 解析失败"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "连接超时"
    if isinstance(reason, ConnectionRefusedError):
        return "连接被拒绝"
    if isinstance(reason, ValueError):
        return "URL 或请求格式无效"
    return "网络连接失败"


def http_get(
    url: str,
    timeout: int = 30,
    retries: int = 3,
    headers: dict | None = None,
    allow_insecure: bool = False,
    max_bytes: int = 64 * 1024 * 1024,
    proxy_url: str | None = None,
) -> bytes:
    """下载外部资源；默认不使用宿主代理环境变量，避免订阅请求被自身代理绕回。

    直连失败时可显式传入 proxy_url（通常是本机 mihomo 的 mixed 端口），
    用于 GeoIP / 内核等公网资源下载，避免爱快容器直连 GitHub 超时。
    """
    require(valid_url(url), "下载地址必须是合法的 http/https URL")
    request_headers = {"User-Agent": "ikuai-mihomo/1.0"}
    if headers:
        request_headers.update(headers)
    context = ssl._create_unverified_context() if allow_insecure else ssl.create_default_context()
    if proxy_url:
        transport = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    else:
        transport = urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(transport, urllib.request.HTTPSHandler(context=context))
    failure = "空响应"
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers=request_headers)
            with opener.open(request, timeout=timeout) as response:
                data = response.read(max_bytes + 1)
            if not data:
                failure = "空响应"
            elif len(data) > max_bytes:
                raise DownloadError("下载内容超过大小限制")
            else:
                return data
        except DownloadError:
            raise
        except (OSError, ValueError) as error:
            failure = classify_network_error(error)
        if attempt < retries - 1:
            time.sleep(2 ** attempt)
    raise DownloadError(f"下载失败（重试 {retries} 次）：{failure}")


def timestamp() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")
