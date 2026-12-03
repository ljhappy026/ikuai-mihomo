#!/usr/bin/env bash
# 统一构建入口：构建镜像并生成爱快 ipkg 离线安装包
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:-1.0.0}"
MIHOMO_VERSION="${MIHOMO_VERSION:-v1.19.34}"

echo "构建 ikuai-mihomo ${VERSION}（内核 ${MIHOMO_VERSION}）"

chmod +x "$ROOT/packaging/ikuai-ipkg/build-ipkg.sh" "$ROOT/packaging/ikuai-ipkg/render-manifest.sh"
MIHOMO_VERSION="$MIHOMO_VERSION" bash "$ROOT/packaging/ikuai-ipkg/build-ipkg.sh" "$VERSION"

echo ""
echo "产物："
echo "  Docker 镜像：ikuai-mihomo:ikuai"
echo "  安装包：packaging/ikuai-ipkg/ikuai-mihomo-x86_64.ipkg"
