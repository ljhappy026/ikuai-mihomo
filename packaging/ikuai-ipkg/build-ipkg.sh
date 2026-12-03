#!/usr/bin/env bash
# 构建爱快 4.x 应用市场可本地安装的 .ipkg 包
#
# 用法：
#   bash packaging/ikuai-ipkg/build-ipkg.sh [version]
#
# 产物：packaging/ikuai-ipkg/ikuai-mihomo-x86_64.ipkg
# 前置：可用 docker；爱快内置 Docker 18.09 需要 DOCKER_BUILDKIT=0 才能构建。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
STAGE_DIR="$SCRIPT_DIR/.stage"
TEMPLATE_DIR="$SCRIPT_DIR/ikuai-mihomo"
PACKAGE_DIR="$STAGE_DIR/package/ikuai-mihomo"
VERSION="${1:-1.0.0}"

if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "版本号必须是 X.Y.Z，收到：$VERSION" >&2
  exit 1
fi

echo "=== 构建 ikuai-mihomo v${VERSION} ipkg ==="

# 0. 生成插件图标（仓库不跟踪二进制文件）
ICON_PATH="$TEMPLATE_DIR/ui/ico/icon.png"
if [[ ! -f "$ICON_PATH" ]]; then
  echo "[0/3] 生成插件图标..."
  python3 "$PROJECT_DIR/scripts/gen-icon.py" "$ICON_PATH" \
    || python "$PROJECT_DIR/scripts/gen-icon.py" "$ICON_PATH"
fi

# 1. 准备暂存目录与 manifest
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR" "$PACKAGE_DIR"
cp -R "$TEMPLATE_DIR/." "$PACKAGE_DIR/"
rm -f "$PACKAGE_DIR/manifest.template.json"
bash "$SCRIPT_DIR/render-manifest.sh" "$TEMPLATE_DIR/manifest.template.json" "$PACKAGE_DIR/manifest.json" "$VERSION"

# 2. 构建镜像（兼容爱快内置 Docker 18.09）
echo "[1/3] 构建 Docker 镜像..."
cp "$PROJECT_DIR/Dockerfile" "$STAGE_DIR/Dockerfile"
DOCKER_BUILDKIT=0 docker build \
  --build-arg TARGETPLATFORM=linux/amd64 \
  --build-arg TARGETARCH=amd64 \
  --build-arg MIHOMO_VERSION="${MIHOMO_VERSION:-v1.19.34}" \
  -t ikuai-mihomo:ikuai \
  -f "$STAGE_DIR/Dockerfile" \
  "$PROJECT_DIR"

# 3. 导出离线镜像
echo "[2/3] 导出离线镜像..."
docker save ikuai-mihomo:ikuai | gzip -9 > "$PACKAGE_DIR/docker_image.tar.gz"
echo "    镜像体积：$(du -h "$PACKAGE_DIR/docker_image.tar.gz" | cut -f1)"

# 4. 打包 ipkg（tar.gz，根目录为插件名）
echo "[3/3] 打包 ipkg..."
tar -czf "$SCRIPT_DIR/ikuai-mihomo-x86_64.ipkg" -C "$STAGE_DIR/package" ikuai-mihomo/
echo "完成：$SCRIPT_DIR/ikuai-mihomo-x86_64.ipkg ($(du -h "$SCRIPT_DIR/ikuai-mihomo-x86_64.ipkg" | cut -f1))"
echo ""
echo "安装：爱快 4.x → 高级应用 → 应用市场 → 本地安装 → 上传该文件"
rm -rf "$STAGE_DIR"
