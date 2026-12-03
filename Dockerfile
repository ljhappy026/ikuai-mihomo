# syntax=docker/dockerfile:1
# 爱快 4.x mihomo 插件镜像
# 构建（兼容爱快内置 Docker 18.09）：DOCKER_BUILDKIT=0 docker build --build-arg TARGETPLATFORM=linux/amd64 -t ikuai-mihomo:ikuai .
# 参数：MIHOMO_VERSION=v1.19.34 或 latest；MIHOMO_AMD64_VARIANT=compatible|std

# 不使用 --platform=$BUILDPLATFORM：爱快内置 Docker 18.09 的 legacy builder
# 不支持自动注入 TARGETPLATFORM/TARGETARCH，这里显式给默认值并在构建脚本中传入。
FROM alpine:3.20 AS kernel

ARG TARGETARCH=amd64
ARG MIHOMO_VERSION=v1.19.34
ARG MIHOMO_AMD64_VARIANT=compatible

RUN apk add --no-cache curl jq gzip ca-certificates

WORKDIR /tmp/kernel

RUN set -eux; \
    VERSION="$MIHOMO_VERSION"; \
    if [ "$VERSION" = "latest" ] || [ -z "$VERSION" ]; then \
        VERSION="$(curl -fsSL --retry 5 --retry-delay 2 \
          https://api.github.com/repos/MetaCubeX/mihomo/releases/latest | jq -er .tag_name)"; \
    fi; \
    case "$TARGETARCH" in \
        amd64) \
            if [ "$MIHOMO_AMD64_VARIANT" = "compatible" ]; then SUFFIX=linux-amd64-compatible; \
            else SUFFIX=linux-amd64; fi ;; \
        arm64) SUFFIX=linux-arm64 ;; \
        arm)   SUFFIX=linux-armv7 ;; \
        *) echo "Unsupported architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    ASSET="mihomo-${SUFFIX}-${VERSION}.gz"; \
    URL="https://github.com/MetaCubeX/mihomo/releases/download/${VERSION}/${ASSET}"; \
    echo "Downloading $URL"; \
    curl -fL --retry 5 --retry-delay 2 --connect-timeout 20 "$URL" -o mihomo.gz; \
    gzip -dc mihomo.gz > mihomo; \
    chmod 0755 mihomo; \
    ./mihomo -v || true; \
    printf '%s' "$VERSION" > /tmp/kernel/version.txt

# ---------------------------------------------------------------------------

FROM alpine:3.20

ARG TARGETARCH=amd64

LABEL org.opencontainers.image.title="ikuai-mihomo" \
      org.opencontainers.image.description="Mihomo (Clash.Meta) plugin for iKuai 4.x" \
      org.opencontainers.image.vendor="ljhappy026" \
      org.opencontainers.image.licenses="MIT"

# 仅使用 Alpine 系统包，避免 pip 工具链进入软路由镜像
RUN apk add --no-cache \
        python3 \
        py3-yaml \
        tini \
        curl \
        tar \
        gzip \
        ca-certificates \
        tzdata \
        iproute2 \
        iptables \
        bash \
    && mkdir -p /app/backend /app/web /opt/kernel /data/config /data/geo /data/kernel /data/logs /data/backup /work \
    && chmod 0700 /data

COPY src/backend/ /app/backend/
COPY web/ /app/web/
COPY scripts/entrypoint.sh /entrypoint.sh
COPY --from=kernel /tmp/kernel/mihomo /opt/kernel/mihomo-bundled
COPY --from=kernel /tmp/kernel/version.txt /app/BUNDLED_VERSION

RUN chmod 0755 /entrypoint.sh /opt/kernel/mihomo-bundled

ENV PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    PANEL_PORT=9090 \
    PROXY_PORT=7890 \
    DATA_DIR=/data \
    PYTHONDONTWRITEBYTECODE=1

VOLUME ["/data"]

EXPOSE 9090 7890

ENTRYPOINT ["/sbin/tini", "--", "/entrypoint.sh"]
