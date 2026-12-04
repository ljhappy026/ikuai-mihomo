"""应用入口：装配各模块、管理进程生命周期、对外提供状态聚合。"""
from __future__ import annotations

import concurrent.futures
import os
import shutil
import signal
import threading
import time
from pathlib import Path

import yaml

from api import WebServer, check_target
from auth import UserManager
from configgen import build_config
from geo import GeoManager
from kernel import KernelError, KernelManager
from nodes import NodeManager
from proxyfront import ProxyFront
from rules import RuleManager
from settings import Store
from subscriptions import SubscriptionManager
from tasks import TaskScheduler
from util import DownloadError, ValidationError, log_line, require

DATA_DIR = os.environ.get("DATA_DIR", "/data")


class Application:
    def __init__(self, data_dir: str = DATA_DIR):
        self.data_dir = data_dir
        self.store = Store(data_dir)
        self.system_log = str(Path(data_dir) / "logs" / "system.log")
        self.kernel = KernelManager(self.store, data_dir)
        self.front = ProxyFront(self.store, data_dir)
        self.rules = RuleManager(self.store, self.apply_config)
        self.users = UserManager(self.store, self.apply_config)
        self.geo = GeoManager(self.store, data_dir, self.download_proxy_url)
        self.subscriptions = SubscriptionManager(self.store, self.apply_config)
        self.nodes = NodeManager(self.store, self.kernel, self.apply_config)
        self.web: WebServer | None = None
        self._config_lock = threading.RLock()
        self._access_poller_stop = threading.Event()
        self._seen_connections: set[str] = set()
        self.scheduler = TaskScheduler(self.store, data_dir, {
            "subscription": self.subscriptions.fetch_all,
            "geoip": lambda: self.geo.update("geoip"),
            "geosite": lambda: self.geo.update("geosite"),
            "kernel_check": self.kernel.check_latest,
        })
        log_line(self.system_log, "应用初始化完成")

    # ------------------------------------------------------------- 下载代理

    def download_proxy_url(self) -> str | None:
        """内核运行时，用本机 mixed 端口作为公网下载的后备代理。"""
        settings = self.store.get("settings")
        if not self.kernel.is_running():
            return None
        return f"http://127.0.0.1:{int(settings.get('internal_proxy_port', 17890))}"

    def client_proxy_port(self) -> int:
        """客户端实际应填的宿主端口；容器内端口不一定等于对外端口。"""
        settings = self.store.get("settings")
        try:
            return int(os.environ.get("PUBLIC_PROXY_PORT") or settings.get("proxy_port", 7890))
        except (TypeError, ValueError):
            return int(settings.get("proxy_port", 7890))

    # ------------------------------------------------------------- 配置应用

    def apply_config(self) -> bool:
        """生成 → 内核校验 → 原子替换 → 热重载；任何失败都保留上一份有效配置。"""
        with self._config_lock:
            directory = Path(self.data_dir) / "config"
            directory.mkdir(parents=True, exist_ok=True)
            candidate = directory / "config.yaml.candidate"
            target = directory / "config.yaml"
            transparent_available = os.environ.get("TRANSPARENT_AVAILABLE") == "1"
            try:
                config = build_config(self.store, allow_transparent=transparent_available)
                candidate.write_text(
                    yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8"
                )
            except (ValidationError, ValueError) as exc:
                log_line(self.system_log, f"配置生成失败：{exc}", "ERROR")
                return False
            ok, error = self.kernel.validate_config(str(candidate))
            if not ok:
                log_line(self.system_log, f"配置校验失败，已保留旧配置：{error}", "ERROR")
                candidate.unlink(missing_ok=True)
                # 兜底：新配置不可用时，若旧配置存在且内核没起来，先用旧配置拉起内核，
                # 避免节点切换 / 测速等所有内核接口都报「连接被拒绝」。
                if target.exists() and not self.kernel.is_running():
                    try:
                        self.kernel.start(str(target))
                        log_line(self.system_log, "已使用上一份有效配置启动内核", "WARN")
                    except KernelError as exc:
                        log_line(self.system_log, f"旧配置启动内核失败：{exc}", "ERROR")
                return False
            if target.exists():
                shutil.copyfile(str(target), str(directory / "config.yaml.bak"))
            os.replace(str(candidate), str(target))
            log_line(self.system_log, f"配置已更新并通过校验{('，提示：' + error) if error else ''}",
                     "WARN" if error else "INFO")
            try:
                if self.kernel.is_running():
                    if not self.kernel.reload():
                        self.kernel.restart(str(target))
                else:
                    self.kernel.start(str(target))
            except KernelError as exc:
                log_line(self.system_log, f"热重载失败，正在重启内核：{exc}", "WARN")
                self.kernel.restart(str(target))
            return True

    # ------------------------------------------------------------- 生命周期

    def start(self) -> None:
        self.apply_config()
        self.front.start()
        settings = self.store.get("settings")
        self.web = WebServer(self, int(settings.get("panel_port", 9090)))
        self.web.start()
        self.scheduler.start()
        threading.Thread(target=self._access_log_loop, name="access-poller", daemon=True).start()

    def stop(self) -> None:
        self.scheduler.stop()
        self._access_poller_stop.set()
        if self.web:
            self.web.stop()
        self.front.stop()
        self.kernel.stop()
        log_line(self.system_log, "应用已退出")

    def _access_log_loop(self) -> None:
        """补充轮询内核连接表，记录认证前置代理之外的连接（例如 TUN 流量）。"""
        while not self._access_poller_stop.wait(10):
            if not self.kernel.is_running():
                continue
            try:
                connections = self.kernel.connections()
            except KernelError:
                continue
            current: set[str] = set()
            for connection in connections:
                metadata = connection.get("metadata", {}) or {}
                key = connection.get("id", "")
                current.add(key)
                if key in self._seen_connections:
                    continue
                source = metadata.get("sourceIP", "-")
                target = metadata.get("host") or metadata.get("destinationIP", "-")
                chains = connection.get("chains") or []
                rule = connection.get("rule", "")
                line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {source} | - | TUN/{rule} | {target} | {'/'.join(chains)}\n"
                with open(str(Path(self.data_dir) / "logs" / "access.log"), "a", encoding="utf-8") as stream:
                    stream.write(line)
            self._seen_connections = current if len(current) < 20000 else set()

    # ------------------------------------------------------------- 状态聚合

    def status(self) -> dict:
        settings = self.store.get("settings")
        selected = ""
        if self.kernel.is_running():
            try:
                selected = str(self.kernel.proxy_info("PROXY").get("now", ""))
            except KernelError:
                pass
        return {
            "running": self.kernel.is_running(),
            "version": self.kernel.version(),
            "mode": settings.get("mode", "rule"),
            "proxy_enabled": settings.get("proxy_enabled", True),
            "transparent_enabled": settings.get("transparent_enabled", False),
            "transparent_available": os.environ.get("TRANSPARENT_AVAILABLE") == "1",
            "panel_port": settings.get("panel_port", 9090),
            "proxy_port": settings.get("proxy_port", 7890),
            "client_proxy_port": self.client_proxy_port(),
            "node_count": len(self.nodes.list()),
            "selected_node": selected,
            "user_count": len(self.users.list()),
            "connectivity_targets": settings.get("connectivity_targets", []),
            "metadata": self.store.metadata(),
        }

    def connectivity(self) -> dict:
        """直连 + 代理双路探测，分别返回，避免无节点时把直连可用误判为失败。"""
        settings = self.store.get("settings")
        proxy_url = f"http://127.0.0.1:{settings.get('internal_proxy_port', 17890)}"
        targets = settings.get("connectivity_targets", [])
        if not targets:
            return {"via_proxy": False, "results": [], "error": "未配置检测目标"}
        use_proxy = bool(settings.get("proxy_enabled", True) and self.kernel.is_running())
        # 所有目标的两路探测一次性并发提交，整体耗时约等于单路超时（8 秒），
        # 而不是 目标数 × 8 秒。
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(4, len(targets) * 2)) as pool:
            futures = []
            for item in targets:
                url = item.get("url", "")
                futures.append((item, pool.submit(check_target, url, False, proxy_url),
                                pool.submit(check_target, url, True, proxy_url) if use_proxy else None))
            results = []
            for item, direct_future, proxy_future in futures:
                try:
                    direct = direct_future.result()
                    proxy = proxy_future.result() if proxy_future else None
                except Exception as exc:  # noqa: BLE001 - 探测失败也要返回结构化结果
                    from util import classify_network_error
                    failure = {"name": item.get("name", ""), "url": item.get("url", ""),
                               "ok": False, "error": classify_network_error(exc)}
                    direct, proxy = failure, None
                results.append({
                    "name": item.get("name", direct["name"]),
                    "url": item.get("url", ""),
                    "direct": direct,
                    "proxy": proxy,
                })
        return {"via_proxy": use_proxy, "results": results}

    def kernel_info(self) -> dict:
        metadata = self.store.metadata().get("kernel", {})
        return {
            "current": self.kernel.version(),
            "latest": metadata.get("version", ""),
            "last_check": metadata.get("last_success", ""),
        }

    def update_settings(self, patch: dict) -> dict:
        allowed = {"mode", "proxy_enabled", "transparent_enabled", "log_level",
                   "dns_listen", "dns_nameservers", "dns_fallback",
                   "health_check_url", "connectivity_targets"}
        update = {key: patch[key] for key in allowed if key in patch}
        if "mode" in update:
            require(update["mode"] in ("global", "rule", "direct"), "代理模式不合法")
        if "log_level" in update:
            require(update["log_level"] in ("debug", "info", "warning", "error", "silent"), "日志级别不合法")
        if "dns_listen" in update:
            from util import valid_port
            address = str(update["dns_listen"]).rsplit(":", 1)
            require(len(address) == 2 and valid_port(address[1]), "DNS 监听地址不合法")
        if update.get("transparent_enabled") and os.environ.get("TRANSPARENT_AVAILABLE") != "1":
            log_line(self.system_log, "尝试开启透明代理但容器未配置 host 网络 / TUN，已忽略", "WARN")
        self.store.update("settings", update)
        # 模式通过重新生成配置 + 热重载生效；不要再调用内核 set_mode，
        # 否则 global 模式会跳过规则，破坏直连最高优先级。
        self.apply_config()
        settings = dict(self.store.get("settings"))
        for key in ("session_secret", "admin_password_hash"):
            settings.pop(key, None)
        return settings

    # ------------------------------------------------------------- 日志

    def read_log(self, kind: str, lines: int = 300) -> list:
        path = Path(self.data_dir) / "logs" / ("system.log" if kind == "system" else "access.log")
        if not path.exists():
            return []
        try:
            content = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        return content[-max(1, min(int(lines), 5000)):]

    def clear_log(self, kind: str) -> None:
        path = Path(self.data_dir) / "logs" / ("system.log" if kind == "system" else "access.log")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    def install_ui(self) -> dict:
        """下载官方 metacubexd 面板到 /data/config/ui，供 /ui/ 访问。"""
        import io
        import tarfile
        from util import http_get

        url = self.store.get("sources").get("ui", {}).get(
            "url", "https://github.com/MetaCubeX/metacubexd/releases/latest/download/compressed-dist.tgz"
        )
        from util import valid_url, require
        require(valid_url(url), "节点面板下载地址不合法")
        try:
            data = http_get(url, timeout=90, retries=3, max_bytes=64 * 1024 * 1024)
        except DownloadError:
            proxy = self.download_proxy_url()
            if not proxy:
                raise
            data = http_get(url, timeout=90, retries=3, max_bytes=64 * 1024 * 1024,
                            proxy_url=proxy)
        target = Path(self.data_dir) / "config" / "ui"
        temp = target.with_suffix(".tmp")
        if temp.exists():
            shutil.rmtree(str(temp), ignore_errors=True)
        temp.mkdir(parents=True, exist_ok=True)
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                for member in archive.getmembers():
                    parts = Path(member.name).parts
                    # 去掉压缩包顶层 dist/ 目录，并把路径限制在目标目录内
                    if parts and parts[0] == "dist":
                        parts = parts[1:]
                    if not parts:
                        continue
                    safe = Path(*parts)
                    if ".." in safe.parts:
                        continue
                    member.name = str(safe)
                    archive.extract(member, str(temp))
        except (tarfile.TarError, OSError) as exc:
            shutil.rmtree(str(temp), ignore_errors=True)
            raise RuntimeError(f"面板资源解压失败：{exc}") from None
        if (target / "index.html").exists():
            shutil.rmtree(str(target), ignore_errors=True)
        os.replace(str(temp), str(target))
        log_line(self.system_log, "metacubexd 节点面板已安装")
        return {"ok": True, "path": "/ui/"}

    def current_config_text(self) -> str:
        path = Path(self.data_dir) / "config" / "config.yaml"
        if not path.exists():
            return ""
        text = path.read_text(encoding="utf-8", errors="replace")
        # 管理密钥不回显
        settings = self.store.get("settings")
        secret = settings.get("api_secret", "")
        return text.replace(secret, "***") if secret else text


def main() -> None:
    app = Application()
    app.start()

    def handle_signal(signum, _frame):
        log_line(app.system_log, f"收到信号 {signum}，准备退出", "WARN")
        threading.Thread(target=app.stop, daemon=True).start()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)
    stop = threading.Event()
    try:
        while not stop.wait(1):
            pass
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
