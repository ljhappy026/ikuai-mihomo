"""GeoIP / Geosite 资源管理：多备选源、手动更新、定时更新、成功时间记录。"""
from __future__ import annotations

import threading
from pathlib import Path

from settings import Store
from util import DownloadError, ValidationError, atomic_write_bytes, http_get, require, valid_url

_LOCK = threading.RLock()
_MIN_SIZE = 64 * 1024


class GeoManager:
    def __init__(self, store: Store, data_dir: str, proxy_url_fn=None):
        self.store = store
        self._proxy_url_fn = proxy_url_fn
        self.geo_dir = Path(data_dir) / "geo"
        self.geo_dir.mkdir(parents=True, exist_ok=True)

    def _fetch(self, url: str) -> bytes:
        """优先直连；内核可用时，直连失败改为经本机 mihomo 代理下载。"""
        proxy = self._proxy_url_fn() if self._proxy_url_fn else None
        if proxy:
            try:
                return http_get(url, timeout=20, retries=1, max_bytes=128 * 1024 * 1024)
            except DownloadError:
                return http_get(url, timeout=90, retries=2, proxy_url=proxy,
                                max_bytes=128 * 1024 * 1024)
        return http_get(url, timeout=90, retries=2, max_bytes=128 * 1024 * 1024)

    def sources(self) -> dict:
        return self.store.get("sources")

    def add_source(self, category: str, name: str, url: str) -> dict:
        require(category in ("geoip", "geosite"), "资源类别不合法")
        require(bool(name.strip()) and len(name.strip()) <= 60, "源名称不合法")
        require(valid_url(url), "资源地址必须是合法 http/https URL")
        with _LOCK:
            sources = self.store.get("sources")
            config = sources[category]
            if any(option["name"] == name.strip() for option in config["options"]):
                raise ValidationError("源名称已存在")
            config["options"].append({"name": name.strip(), "url": url.strip()})
            self.store.set("sources", sources)
            return sources

    def remove_source(self, category: str, name: str) -> dict:
        require(category in ("geoip", "geosite"), "资源类别不合法")
        with _LOCK:
            sources = self.store.get("sources")
            config = sources[category]
            config["options"] = [option for option in config["options"] if option["name"] != name]
            require(bool(config["options"]), "不能删除最后一个源")
            if config.get("active") == name:
                config["active"] = config["options"][0]["name"]
            self.store.set("sources", sources)
            return sources

    def set_active(self, category: str, name: str) -> dict:
        require(category in ("geoip", "geosite"), "资源类别不合法")
        with _LOCK:
            sources = self.store.get("sources")
            config = sources[category]
            require(any(option["name"] == name for option in config["options"]), "源不存在")
            config["active"] = name
            self.store.set("sources", sources)
            return sources

    def _filename(self, category: str, url: str) -> str:
        if category == "geosite":
            return "geosite.dat"
        return "geoip.metadb" if url.lower().split("?")[0].endswith(".metadb") else "geoip.dat"

    def update(self, category: str) -> dict:
        require(category in ("geoip", "geosite"), "资源类别不合法")
        sources = self.store.get("sources")[category]
        active = sources.get("active")
        option = next((item for item in sources["options"] if item["name"] == active), None)
        require(option is not None, "未选择有效的资源源")
        url = option["url"]
        errors = []
        ordered = [option] + [item for item in sources["options"] if item["name"] != active]
        for candidate in ordered:
            try:
                data = self._fetch(candidate["url"])
                if len(data) < _MIN_SIZE:
                    raise DownloadError("文件内容过小，疑似下载失败")
                filename = self._filename(category, candidate["url"])
                target = self.geo_dir / filename
                atomic_write_bytes(str(target), data, 0o644)
                # 切换源类型时清理旧文件，避免内核加载到过期数据
                stale = self.geo_dir / ("geoip.dat" if filename == "geoip.metadb" else "geoip.metadb")
                if category == "geoip" and stale.exists():
                    stale.unlink(missing_ok=True)
                self.store.mark_updated(category, {"source": candidate["name"], "bytes": len(data), "file": filename})
                return {
                    "category": category, "source": candidate["name"],
                    "file": filename, "bytes": len(data),
                    "last_success": self.store.metadata().get(category, {}).get("last_success", ""),
                }
            except (DownloadError, OSError, ValidationError) as exc:
                errors.append(f"{candidate['name']}: {exc}")
        raise DownloadError("全部资源源均更新失败：" + "；".join(errors[:3]))

    def update_all(self) -> dict:
        results = {}
        for category in ("geoip", "geosite"):
            try:
                results[category] = {"ok": True, "detail": self.update(category)}
            except (DownloadError, ValidationError) as exc:
                results[category] = {"ok": False, "error": str(exc)}
        return results

    def status(self) -> dict:
        metadata = self.store.metadata()
        sources = self.store.get("sources")
        result = {}
        for category in ("geoip", "geosite"):
            config = sources.get(category, {})
            files = [
                {"name": path.name, "bytes": path.stat().st_size}
                for path in sorted(self.geo_dir.glob("*")) if path.is_file()
            ]
            result[category] = {
                "active": config.get("active"),
                "options": config.get("options", []),
                "last_success": metadata.get(category, {}).get("last_success", ""),
                "source": metadata.get(category, {}).get("source", ""),
                "files": files,
            }
        return result
