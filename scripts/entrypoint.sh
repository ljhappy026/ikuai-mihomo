#!/bin/sh
# 容器入口：初始化持久化目录，随后由 Python 主进程统一管理内核 / Web / 定时任务的生命周期。
set -eu

DATA_DIR="${DATA_DIR:-/data}"

mkdir -p \
    "$DATA_DIR/config" \
    "$DATA_DIR/geo" \
    "$DATA_DIR/kernel" \
    "$DATA_DIR/logs" \
    "$DATA_DIR/backup" \
    /work

chmod 0700 "$DATA_DIR" 2>/dev/null || true
chmod 0600 "$DATA_DIR"/*.json 2>/dev/null || true

# 首次启动时，把镜像内置内核复制到持久化目录（之后由面板管理版本）
# 注意：内置副本放在 /opt，不能被 /data 挂载卷覆盖
if [ ! -x "$DATA_DIR/kernel/mihomo-bundled" ]; then
    cp /opt/kernel/mihomo-bundled "$DATA_DIR/kernel/mihomo-bundled" 2>/dev/null || true
    chmod 0755 "$DATA_DIR/kernel/mihomo-bundled" 2>/dev/null || true
fi

exec python3 /app/backend/main.py
