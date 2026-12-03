"""定时任务调度：订阅更新、GeoIP/Geosite 更新、内核版本检查。

每个任务都可单独开启/关闭并设置周期（小时），状态写入 tasks.json。
"""
from __future__ import annotations

import threading
import time

from settings import Store
from util import log_line

_TASKS = ("subscription", "geoip", "geosite", "kernel_check")


class TaskScheduler:
    def __init__(self, store: Store, data_dir: str, handlers: dict):
        self.store = store
        self.log_path = str(__import__("pathlib").Path(data_dir) / "logs" / "system.log")
        self.handlers = handlers
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_run: dict[str, float] = {}

    def config(self) -> dict:
        config = self.store.get("tasks")
        for key in _TASKS:
            config.setdefault(key, {"enabled": False, "interval_hours": 24})
        return config

    def set(self, key: str, enabled: bool, interval_hours: float) -> dict:
        if key not in _TASKS:
            raise ValueError("未知任务")
        try:
            hours = float(interval_hours)
        except (TypeError, ValueError):
            raise ValueError("更新周期必须是数字") from None
        if not 0.1 <= hours <= 720:
            raise ValueError("更新周期必须在 0.1 到 720 小时之间")
        config = self.config()
        config[key] = {"enabled": bool(enabled), "interval_hours": hours}
        self.store.set("tasks", config)
        return config

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="task-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def _loop(self) -> None:
        # 启动后先等 60 秒，避免刚开机就触发多个下载任务
        if self._stop.wait(60):
            return
        while not self._stop.is_set():
            now = time.time()
            config = self.config()
            for key in _TASKS:
                item = config.get(key, {})
                if not item.get("enabled"):
                    continue
                interval = float(item.get("interval_hours", 24)) * 3600
                last = self._last_run.get(key, 0)
                if now - last < interval:
                    continue
                self._last_run[key] = now
                handler = self.handlers.get(key)
                if not handler:
                    continue
                try:
                    result = handler()
                    log_line(self.log_path, f"定时任务 {key} 完成：{result}", "INFO")
                except Exception as exc:  # noqa: BLE001 - 定时任务失败不能影响主循环
                    log_line(self.log_path, f"定时任务 {key} 失败：{exc}", "ERROR")
            self._stop.wait(60)

    def run_now(self, key: str):
        handler = self.handlers.get(key)
        if not handler:
            raise ValueError("未知任务")
        self._last_run[key] = time.time()
        return handler()
