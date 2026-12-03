#!/usr/bin/env bash
# 从模板渲染 ipkg manifest，避免仓库里留下被改写的成品文件。
set -euo pipefail

if [ "$#" -ne 3 ]; then
  printf 'Usage: %s <template> <output> <version>\n' "$0" >&2
  exit 1
fi

template="$1"
output="$2"
version="$3"
placeholder='__IKM_IPKG_VERSION__'

if [ ! -f "$template" ]; then
  printf 'Template not found: %s\n' "$template" >&2
  exit 1
fi

if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  printf 'Invalid ipkg version: %s (expected X.Y.Z)\n' "$version" >&2
  exit 1
fi

if ! grep -q "$placeholder" "$template"; then
  printf 'Placeholder %s not found in template\n' "$placeholder" >&2
  exit 1
fi

mkdir -p "$(dirname "$output")"
sed "s/${placeholder}/${version}/g" "$template" > "$output"
