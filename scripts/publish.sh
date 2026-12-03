#!/usr/bin/env bash
# GitHub 发布兜底脚本：当连接器无建仓权限时使用。
#
# 用法：
#   GITHUB_TOKEN=ghp_xxx bash scripts/publish.sh [repo-name]
#
# 需要本机安装 git 与 curl。脚本会：
#   1. 创建公开仓库（已存在则跳过）
#   2. 初始化本地 git 并提交全部文件
#   3. 推送到 main 分支
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="${1:-ikuai-mihomo}"
OWNER="${GITHUB_OWNER:-ljhappy026}"
TOKEN="${GITHUB_TOKEN:-}"

if [ -z "$TOKEN" ]; then
  echo "请先设置 GITHUB_TOKEN 环境变量" >&2
  exit 1
fi

if ! curl -fsS -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/user/repos" \
  -d "{\"name\":\"$REPO\",\"description\":\"基于 mihomo 内核的爱快 4.x Docker 代理插件\",\"private\":false}" \
  >/dev/null 2>&1; then
  echo "仓库创建失败（可能已存在，继续推送）"
fi

cd "$ROOT"
if [ ! -d .git ]; then
  git init -b main
fi
git add -A
git -c user.name="$OWNER" -c user.email="$OWNER@users.noreply.github.com" \
  commit -m "feat: initial iKuai mihomo plugin release" || true
git remote remove origin 2>/dev/null || true
git remote add origin "https://x-access-token:${TOKEN}@github.com/${OWNER}/${REPO}.git"
git push -u origin main
echo "已发布：https://github.com/${OWNER}/${REPO}"
