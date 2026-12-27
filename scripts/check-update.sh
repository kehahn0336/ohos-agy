#!/bin/sh
# SPDX-License-Identifier: MIT
# 检查 agy 是否有新版本（只查询 manifest，不下载、不改动任何文件）
set -u
# 直接跑 $AGY 时别忘了禁自更新（否则 1.6.1 的后台更新器会把二进制换成未签名 1.6.4）
AGY_CLI_DISABLE_AUTO_UPDATE=1
export AGY_CLI_DISABLE_AUTO_UPDATE

PY=$(command -v python3 2>/dev/null || true)
[ -n "$PY" ] || PY=/data/storage/el1/bundle/libs/arm64/python/bin/python3
AGY="$HOME/opt/agy/agy"
RM=/usr/bin/rm
[ -x "$RM" ] || RM=rm
BASE="https://antigravity-cli-auto-updater-974169037036.us-central1.run.app"
# 2026-12 上游把 Linux 构建的 platform 名从 linux_arm64_musl 改成 linux_arm64
# （同时把构建从静态 musl 换成了动态 glibc，见 docs/port/04）。两个都试，优先新的。
PLATFORMS="linux_arm64 linux_arm64_musl"

[ -x "$AGY" ] || { echo "未安装：$AGY（先跑 scripts/install.sh）" >&2; exit 1; }

GLIBC="$HOME/opt/agy/glibc"
LDSO="$GLIBC/ld-linux.so"
if [ -x "$LDSO" ]; then
  LOCAL=$("$LDSO" --library-path "$GLIBC" "$AGY" --version 2>/dev/null | tail -1)
else
  LOCAL=$("$AGY" --version 2>/dev/null | tail -1)
fi

TMP=$(mktemp -d 2>/dev/null || echo "$HOME/.cache/agy-check")
mkdir -p "$TMP"
PLAT_USED=""
LAST_CODE=""
for plat in $PLATFORMS; do
  CODE=""
  TRY=1
  while [ "$TRY" -le 3 ]; do
    CODE=$(curl -sS -o "$TMP/manifest.json" -w '%{http_code}' --max-time 20 \
        "$BASE/manifests/$plat.json" 2>/dev/null) && break
    CODE=""
    [ "$TRY" -lt 3 ] && sleep 2
    TRY=$((TRY + 1))
  done
  if [ -z "$CODE" ]; then
    echo "查询失败：连不上发布端点（网络问题，已重试 3 次）" >&2
    "$RM" -rf "$TMP" 2>/dev/null
    exit 2
  fi
  LAST_CODE=$CODE
  if [ "$CODE" = "200" ]; then
    PLAT_USED=$plat
    break
  fi
done

if [ -z "$PLAT_USED" ]; then
  echo "查询失败：发布端点返回 HTTP $LAST_CODE（试过 $PLATFORMS）—— 平台清单不存在，上游可能又改了 platform 名" >&2
  "$RM" -rf "$TMP" 2>/dev/null
  exit 2
fi

LATEST=$("$PY" - "$TMP/manifest.json" <<'PYEOF' 2>/dev/null
import json, sys
print(json.load(open(sys.argv[1]))["version"])
PYEOF
) || {
  echo "查询失败：manifest 解析异常" >&2
  "$RM" -rf "$TMP" 2>/dev/null
  exit 2
}
"$RM" -rf "$TMP" 2>/dev/null

echo "本地版本: $LOCAL"
echo "最新版本: $LATEST  (platform=$PLAT_USED)"

"$PY" - "$LOCAL" "$LATEST" "$PLAT_USED" <<'PYEOF'
import sys

def key(v):
    out = []
    for part in v.split("."):
        num = "".join(ch for ch in part if ch.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out)

local, latest, plat = sys.argv[1], sys.argv[2], sys.argv[3]
if key(latest) > key(local):
    print("\n→ 有新版本。")
    if plat != "linux_arm64_musl":
        print("  注意：%s 是动态链接 glibc 构建（1.6.x 起）。install.sh 会自动带上" % plat)
        print("        glibc 运行时 + ld.so 垫片来跑它（原生、不用 qemu）。")
    print("  升级：bash scripts/install.sh --force")
    sys.exit(10)
print("\n→ 已是最新。")
PYEOF
