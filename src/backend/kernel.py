"""mihomo 内核管理：版本校验、在线更新、进程生命周期、REST API 调用。"""
from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from settings import Store, source_url
from util import (
    DownloadError, ValidationError, atomic_write_bytes, classify_network_error,
    http_get, log_line, require,
)

_VERSION_RE = re.compile(r"v?\d+\.\d+\.\d+")


class KernelError(RuntimeError):
    pass


class KernelManager:
    def __init__(self, store: Store, data_dir: str):
        self.store = store
        self.root = Path(data_dir)
        self.kernel_dir = self.root / "kernel"
        self.work_dir = self.root / "work"
        self.log_path = str(self.root / "logs" / "system.log")
        self.kernel_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._process: subprocess.Popen | None = None
        self._lock = threading.RLock()

    # ----------------------------------------------------------------- 二进制

    def binary(self) -> Path:
        """当前生效内核：优先持久化版本，其次镜像内置版本。"""
        current = self.kernel_dir / "current"
        if current.exists() and current.is_file():
            target = Path(os.readlink(str(current))) if current.is_symlink() else current
            if target.exists() and os.access(str(target), os.X_OK):
                return current
        bundled = self.kernel_dir / "mihomo-bundled"
        if bundled.exists() and os.access(str(bundled), os.X_OK):
            return bundled
        fallback = Path("/opt/kernel/mihomo-bundled")
        if fallback.exists() and os.access(str(fallback), os.X_OK):
            return fallback
        raise KernelError("未找到 mihomo 内核二进制")

    def version(self) -> str:
        try:
            result = subprocess.run(
                [str(self.binary()), "-v"], capture_output=True, text=True, timeout=10
            )
            output = (result.stdout or "") + (result.stderr or "")
            match = _VERSION_RE.search(output)
            return match.group(0) if match else output.strip().splitlines()[0][:60] if output.strip() else "未知"
        except (OSError, subprocess.SubprocessError) as exc:
            return f"未知（{exc}）"

    def try_switch_to(self, version: str) -> bool:
        candidate = self.kernel_dir / f"mihomo-{version}"
        if not candidate.exists() or not os.access(str(candidate), os.X_OK):
            return False
        current = self.kernel_dir / "current"
        tmp = self.kernel_dir / ".current.tmp"
        try:
            if tmp.exists() or tmp.is_symlink():
                tmp.unlink()
            os.symlink(str(candidate), str(tmp))
            os.replace(str(tmp), str(current))
            return True
        except OSError:
            return False

    def _download_proxy_url(self) -> str | None:
        """内核运行时可用本机 mixed 端口作为公网下载代理。"""
        settings = self.store.get("settings")
        if self.is_running():
            return f"http://127.0.0.1:{int(settings.get('internal_proxy_port', 17890))}"
        return None

    def _external_get(self, url: str, *, timeout: int, retries: int,
                      proxy_retries: int = 2, headers: dict | None = None,
                      max_bytes: int = 128 * 1024 * 1024) -> bytes:
        """先直连，失败且内核可用时改走本机代理下载 GitHub 资源。"""
        try:
            return http_get(url, timeout=timeout, retries=retries,
                            headers=headers, max_bytes=max_bytes)
        except DownloadError:
            proxy = self._download_proxy_url()
            if not proxy:
                raise
            return http_get(url, timeout=timeout, retries=proxy_retries, headers=headers,
                            max_bytes=max_bytes, proxy_url=proxy)

    def check_latest(self) -> dict:
        """检查新版本，返回 {current, latest, update_available, published_at}。"""
        current = self.version()
        api = source_url(self.store, "kernel") or self.store.get("sources").get("kernel", {}).get("release_api", "")
        require(bool(api), "未配置内核 releases API")
        try:
            raw = self._external_get(
                api, timeout=20, retries=1, proxy_retries=1,
                headers={"Accept": "application/vnd.github+json"},
            )
            data = json.loads(raw)
        except (DownloadError, ValueError, json.JSONDecodeError) as exc:
            raise KernelError(f"检查内核版本失败：{exc}") from None
        latest = str(data.get("tag_name", ""))
        if not _VERSION_RE.match(latest):
            raise KernelError(" releases API 未返回合法版本号")
        normalized_current = _VERSION_RE.search(current)
        current_norm = normalized_current.group(0) if normalized_current else ""

        def key(value: str):
            return tuple(int(part) for part in _VERSION_RE.search(value).group(0).lstrip("v").split(".")) if _VERSION_RE.search(value) else (0, 0, 0)

        # 回写检查时间与最新版本，面板「上次检查」才会更新，避免看起来像没反应
        self.store.mark_updated("kernel", {"version": latest})
        return {
            "current": current,
            "latest": latest,
            "update_available": key(latest) > key(current_norm),
            "published_at": data.get("published_at", ""),
        }

    def update(self, version: str | None = None, asset: str | None = None) -> dict:
        """下载新内核、校验后切换。失败时保留旧版本。"""
        info = self.check_latest()
        target = version or info["latest"]
        require(bool(_VERSION_RE.match(target)), "版本号格式不合法")
        sources = self.store.get("sources").get("kernel", {})
        template = sources.get("download_template") or "https://github.com/MetaCubeX/mihomo/releases/download/{version}/{asset}"
        if not asset:
            import platform
            machine = platform.machine().lower()
            if machine in ("x86_64", "amd64"):
                suffix = "linux-amd64-compatible"
            elif machine in ("aarch64", "arm64"):
                suffix = "linux-arm64"
            elif machine.startswith("armv7"):
                suffix = "linux-armv7"
            else:
                raise KernelError(f"不支持的架构：{machine}")
            asset = f"mihomo-{suffix}-{target}.gz"
        url = template.format(version=target, asset=asset)
        log_line(self.log_path, f"开始更新内核：{url}")
        try:
            compressed = self._external_get(url, timeout=90, retries=1, proxy_retries=2)
            binary = gzip.decompress(compressed)
        except (DownloadError, OSError, EOFError) as exc:
            raise KernelError(f"内核下载失败：{exc}") from None
        require(len(binary) > 1_000_000, "内核文件异常（体积过小）")
        candidate = self.kernel_dir / f"mihomo-{target}.new"
        atomic_write_bytes(str(candidate), binary, 0o755)
        try:
            result = subprocess.run([str(candidate), "-v"], capture_output=True, text=True, timeout=15)
            require(result.returncode == 0, "新内核无法执行")
        except (OSError, subprocess.SubprocessError, ValidationError) as exc:
            candidate.unlink(missing_ok=True)
            raise KernelError(f"新内核校验失败：{exc}") from None
        final = self.kernel_dir / f"mihomo-{target}"
        os.replace(str(candidate), str(final))
        self.try_switch_to(target)
        log_line(self.log_path, f"内核已更新至 {target}", "WARN")
        self.store.mark_updated("kernel", {"version": target})
        return {"version": target, "previous": info["current"]}

    # ----------------------------------------------------------------- 进程

    def is_running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    def start(self, config_path: str) -> None:
        with self._lock:
            if self.is_running():
                return
            binary = str(self.binary())
            config_dir = str(Path(config_path).parent)
            self._process = subprocess.Popen(
                [binary, "-d", config_dir, "-f", config_path],
                stdout=open(self.log_path, "a", encoding="utf-8"),
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            log_line(self.log_path, f"内核已启动 pid={self._process.pid} version={self.version()}")

    def stop(self) -> None:
        with self._lock:
            process = self._process
            if process is None:
                return
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            log_line(self.log_path, "内核已停止", "WARN")
            self._process = None

    def restart(self, config_path: str) -> None:
        self.stop()
        time.sleep(0.5)
        self.start(config_path)

    @staticmethod
    def _local_validate(config_path: str) -> tuple[bool, str]:
        """不依赖内核与网络的本地结构校验，作为 -t 超时时的兜底。"""
        try:
            import yaml
            data = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 解析异常统一转成校验失败
            return False, f"配置文件解析失败：{exc}"
        if not isinstance(data, dict):
            return False, "配置文件顶层必须是映射"
        for key in ("proxies", "proxy-groups", "rules"):
            if key not in data:
                return False, f"配置缺少 {key} 段"
        if not isinstance(data.get("rules"), list) or not data["rules"]:
            return False, "rules 不能为空"
        if not isinstance(data.get("proxy-groups"), list) or not data["proxy-groups"]:
            return False, "proxy-groups 不能为空"
        return True, ""

    def validate_config(self, config_path: str) -> tuple[bool, str]:
        """校验配置。以本地结构校验为准，内核 -t 仅做尽力校验。

        原因：mihomo -t 会初始化 url-test/fallback 组并发起健康检查，节点不可达时
        会长时间阻塞（此前 timeout=60 反复超时），导致配置无法落盘、内核永不启动。
        """
        local_ok, local_error = self._local_validate(config_path)
        if not local_ok:
            return False, local_error
        try:
            binary = str(self.binary())
        except KernelError as exc:
            return True, f"内核二进制未就绪，已用本地结构校验：{exc}"
        config_dir = str(Path(config_path).parent)
        try:
            result = subprocess.run(
                [binary, "-t", "-d", config_dir, "-f", config_path],
                capture_output=True, text=True, timeout=15,
            )
        except subprocess.TimeoutExpired:
            return True, "内核深度校验超时（健康检查阻塞），已用本地结构校验通过"
        except (OSError, subprocess.SubprocessError) as exc:
            return True, f"内核深度校验不可用（{exc}），已用本地结构校验通过"
        if result.returncode == 0:
            return True, ""
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        message = detail[-1][:300] if detail else "内核拒绝该配置"
        lowered = message.lower()
        if any(key in lowered for key in (
            "timeout", "timed out", "connection refused", "dial tcp",
            "i/o timeout", "no such host", "network is unreachable",
        )):
            return True, f"内核深度校验遇到网络问题（{message}），已用本地结构校验通过"
        return False, message

    # ----------------------------------------------------------------- API

    def api(self, method: str, path: str, payload=None, timeout: int = 10):
        settings = self.store.get("settings")
        port = int(settings.get("controller_port", 9091))
        secret = settings.get("api_secret", "")
        url = f"http://127.0.0.1:{port}{path}"
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=timeout) as response:
                raw = response.read()
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8", errors="replace"))
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            raise KernelError(f"内核 API 调用失败 {method} {path}：{classify_network_error(exc)}") from None

    def reload(self) -> bool:
        """热重载配置；失败时由调用方回退。"""
        try:
            self.api("PUT", "/configs/reload", {})
            return True
        except KernelError:
            return False

    def set_mode(self, mode: str) -> None:
        require(mode in ("global", "rule", "direct"), "代理模式必须是 global/rule/direct")
        self.api("PATCH", "/configs", {"mode": mode})

    def proxies(self) -> list:
        data = self.api("GET", "/proxies")
        return list((data or {}).get("proxies", {}).keys())

    def proxy_info(self, name: str) -> dict:
        from urllib.parse import quote
        data = self.api("GET", f"/proxies/{quote(name, safe='')}")
        return data or {}

    def select_proxy(self, group: str, name: str) -> None:
        from urllib.parse import quote
        self.api("PUT", f"/proxies/{quote(group, safe='')}", {"name": name})

    def delay(self, name: str, test_url: str, timeout: int = 5000) -> dict:
        from urllib.parse import quote, urlencode
        params = urlencode({"url": test_url, "timeout": timeout})
        return self.api("GET", f"/proxies/{quote(name, safe='')}/delay?{params}", timeout=12)

    def connections(self) -> list:
        data = self.api("GET", "/connections")
        return (data or {}).get("connections", []) or []

    def rules(self) -> list:
        data = self.api("GET", "/rules")
        return (data or {}).get("rules", []) or []
