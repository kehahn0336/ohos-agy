#!/bin/sh
# SPDX-License-Identifier: MIT
# ohos-agy 一键安装（HarmonyOS PC / aarch64）
# 用法: bash scripts/install.sh [--force]
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
OPT="$HOME/opt"
AGY_DIR="$OPT/agy"
BIN_DIR="$OPT/bin"
FORCE=${1:-}

PY=$(command -v python3 2>/dev/null || true)
[ -n "$PY" ] || PY=/data/storage/el1/bundle/libs/arm64/python/bin/python3
# 签名器：鸿蒙 PC 自带，但 2026-11 的 OTA 之后可能消失（/data/service/hnp/bin 被重写）
# 允许用 BINARY_SIGN_TOOL 覆盖；否则按候选路径依次找
find_signer() {
  if [ -n "${BINARY_SIGN_TOOL:-}" ]; then
    [ -x "$BINARY_SIGN_TOOL" ] && { printf '%s' "$BINARY_SIGN_TOOL"; return 0; }
    return 1
  fi
  for c in \
    "$HOME/command-line-tools/sdk/default/openharmony/toolchains/lib/binary-sign-tool" \
    "$HOME/command-line-tools/sdk/default/openharmony/toolchains/binary-sign-tool" \
    "$HOME/opt/bin/binary-sign-tool" \
    /data/service/hnp/hmos-clt.org/*/sdk/default/openharmony/toolchains/lib/binary-sign-tool \
    /data/service/hnp/bin/binary-sign-tool \
    "$HOME/deveco_tools/sdk/default/openharmony/toolchains/lib/binary-sign-tool" \
    /system/bin/binary-sign-tool \
    /vendor/bin/binary-sign-tool
  do
    [ -x "$c" ] && { printf '%s' "$c"; return 0; }
  done
  return 1
}

SIGN=$(find_signer || true)
# 鸿蒙上 PATH 里可能有 rm 的 shim（#!/bin/bash，鸿蒙没有 /bin/bash），优先用 toybox 的
RM=/usr/bin/rm
[ -x "$RM" ] || RM=rm
BASE="https://antigravity-cli-auto-updater-974169037036.us-central1.run.app"
# 2026-12 上游把 Linux 构建的 platform 名从 linux_arm64_musl 改成 linux_arm64
# （同时把构建从静态 musl 换成了动态 glibc，见 docs/port/04）。两个都试，优先新的。
PLATFORMS="linux_arm64 linux_arm64_musl"
PLATFORM=""
# 动态链接（1.6.4+）时的 glibc 运行时来源：Debian bookworm arm64 libc6
GLIBC_URL="http://deb.debian.org/debian/pool/main/g/glibc/libc6_2.36-9+deb12u14_arm64.deb"

say() { printf '\033[1m==> %s\033[0m\n' "$1"; }

# 跑 agy：glibc 模式走自带的 ld.so；静态模式直接 exec
run_agy() {
  if [ -x "$AGY_DIR/glibc/ld-linux.so" ]; then
    "$AGY_DIR/glibc/ld-linux.so" --library-path "$AGY_DIR/glibc" "$AGY_DIR/agy" "$@"
  else
    "$AGY_DIR/agy" "$@"
  fi
}

if [ -z "$SIGN" ]; then
  cat >&2 <<'EOF'
缺少 binary-sign-tool（鸿蒙需要它给 ELF 自签名，缺了就无法安装/更新）。

系统 OTA 之后 /data/service/hnp/bin 被重写，这个工具可能被移除。三种恢复方式：

  1) 从 DevEco Studio 的 SDK 拷一份到设备（推荐）：
       PC 上路径：<DevEco>/sdk/default/openharmony/toolchains/binary-sign-tool
       hdc file send binary-sign-tool /data/local/tmp/
       hdc shell "mkdir -p /storage/Users/currentUser/opt/bin && \
                  cp /data/local/tmp/binary-sign-tool /storage/Users/currentUser/opt/bin/ && \
                  chmod +x /storage/Users/currentUser/opt/bin/binary-sign-tool"
     本脚本会自动在 ~/opt/bin 里找。

  2) 手动指定路径：
       BINARY_SIGN_TOOL=/path/to/binary-sign-tool bash scripts/install.sh --force

  3) 从另一台还没升级的鸿蒙 PC 上拷同路径文件过来。

注意：已有安装（$HOME/opt/agy/agy）不受影响，仍可正常使用；本脚本只是拒绝在无法签名时覆盖它。
EOF
  exit 1
fi
[ -x "$PY" ]   || { echo "缺少 python3" >&2; exit 1; }

if [ -x "$AGY_DIR/agy" ] && [ "$FORCE" != "--force" ]; then
  say "已存在 $AGY_DIR/agy（$(run_agy --version 2>/dev/null || echo '?')）"
  echo "要覆盖重装请加 --force"
else
  say "1/7 查询最新版本"
  TMP=$(mktemp -d 2>/dev/null || echo "$HOME/.cache/agy-install")
  mkdir -p "$TMP"
  LAST_CODE=""
  for P in $PLATFORMS; do
    CODE=""
    TRY=1
    while [ "$TRY" -le 3 ]; do
      CODE=$(curl -sS -o "$TMP/manifest.json" -w '%{http_code}' --max-time 20 \
          "$BASE/manifests/$P.json" 2>/dev/null) && break
      CODE=""
      [ "$TRY" -lt 3 ] && sleep 2
      TRY=$((TRY + 1))
    done
    if [ -z "$CODE" ]; then
      echo "    连不上发布端点（网络问题，已重试 3 次）" >&2; exit 1; fi
    LAST_CODE=$CODE
    if [ "$CODE" = "200" ]; then PLATFORM=$P; break; fi
  done
  [ -n "$PLATFORM" ] || {
    echo "    拉不到 manifest：HTTP $LAST_CODE（试过 $PLATFORMS）—— 上游可能又改了 platform 名" >&2
    exit 1; }
  VERSION=$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["version"])' "$TMP/manifest.json")
  URL=$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["url"])' "$TMP/manifest.json")
  SHA=$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["sha512"])' "$TMP/manifest.json")
  echo "    version=$VERSION  platform=$PLATFORM"

  say "2/7 下载并校验"
  curl -fL --retry 4 --retry-all-errors --retry-delay 2 -o "$TMP/agy.tar.gz" "$URL"
  ACTUAL=$("$PY" - "$TMP/agy.tar.gz" <<'PYEOF'
import hashlib,sys
h=hashlib.sha512()
with open(sys.argv[1],'rb') as f:
    for chunk in iter(lambda: f.read(1<<20), b''):
        h.update(chunk)
print(h.hexdigest())
PYEOF
)
  [ "$ACTUAL" = "$SHA" ] || { echo "校验失败，放弃安装" >&2; exit 1; }
  tar -xzf "$TMP/agy.tar.gz" -C "$TMP" antigravity

  # 2.5/7 构建类型检查 —— 上游 1.6.x 起 Linux 构建改成动态链接 glibc，需要
  # /lib/ld-linux-aarch64.so.1；鸿蒙只有 musl loader，装了也跑不起来（exec 报
  # "cannot execute: required file not found"，rc=126/127）。提前拦住，别等冒烟失败再回滚。
  say "2.5/7 检查构建能否在本机执行"
  set +e
  "$PY" - "$TMP/antigravity" <<'PYEOF'
import os, struct, sys
with open(sys.argv[1], 'rb') as f:
    hdr = f.read(64)
    if hdr[:4] != b'\x7fELF' or hdr[4] != 2:
        sys.exit(1)
    phoff = struct.unpack_from('<Q', hdr, 0x20)[0]
    phentsize = struct.unpack_from('<H', hdr, 0x36)[0]
    phnum = struct.unpack_from('<H', hdr, 0x38)[0]
    f.seek(phoff)
    interp = None
    for _ in range(phnum):
        ph = f.read(phentsize)
        if len(ph) < 40 or struct.unpack_from('<I', ph, 0)[0] != 3:
            continue
        off = struct.unpack_from('<Q', ph, 8)[0]
        size = struct.unpack_from('<Q', ph, 32)[0]
        f.seek(off)
        interp = f.read(size).split(b'\0')[0].decode('utf-8', 'replace')
        break
if interp is None:
    print("    静态链接")
    sys.exit(0)
print("    动态链接（PT_INTERP=%s）" % interp)
sys.exit(2)
PYEOF
  HRC=$?
  set -e
  case "$HRC" in
    0) MODE=static ;;
    2) MODE=glibc ;;
    *)
      echo "    ✗ 无法识别构建类型（rc=$HRC），放弃升级" >&2
      "$RM" -rf "$TMP"
      exit 1 ;;
  esac

  if [ "$MODE" = glibc ]; then
    # 上游 1.6.x 起 Linux 构建是动态链接 glibc；鸿蒙只有 musl loader。
    # 自带一份 Debian glibc（libc6 个把 MB），并打两个补丁让 ld.so 能在鸿蒙沙箱里干活：
    #   - patch-glibc.py：ld.so 的 mmap 包装改成「匿名内存 + 拷贝 + mprotect」垫片；
    #                     rseq(293)（seccomp 黑名单）假成功
    say "2.6/7 取 glibc 运行时（Debian bookworm arm64）"
    curl -fsSL --retry 4 --retry-all-errors --retry-delay 2 -o "$TMP/libc6.deb" "$GLIBC_URL"
    "$PY" "$HERE/fetch-glibc.py" "$TMP/libc6.deb" "$TMP/glibc"
    "$PY" "$HERE/patch-glibc.py" \
      "$TMP/glibc/ld-linux-aarch64.so.1" "$TMP/glibc/libc.so.6" \
      "$TMP/glibc/ld.patched" "$TMP/glibc/libc.patched"
    mv -f "$TMP/glibc/ld.patched" "$TMP/glibc/ld-linux-aarch64.so.1"
    mv -f "$TMP/glibc/libc.patched" "$TMP/glibc/libc.so.6"
    "$SIGN" sign -inFile "$TMP/glibc/ld-linux-aarch64.so.1" \
      -outFile "$TMP/glibc/ld-linux.so" -selfSign "1" >/dev/null
    chmod +x "$TMP/glibc/ld-linux.so"
    "$RM" -f "$TMP/glibc/ld-linux-aarch64.so.1"
  fi

  say "3/7 打内核版本补丁"
  "$PY" "$HERE/repatch.py" "$TMP/antigravity" "$TMP/agy.patched"

  # 终端沙箱探测（agy >= 1.5.30 起无条件执行）：Linux 上靠 unprivileged user
  # namespace → clone(CLONE_NEWUSER|NEWPID|NEWNS|NEWUTS|...)，鸿蒙沙箱对此是
  # SECCOMP_RET_KILL_PROCESS（直接杀进程 → rc=159，降级分支没机会跑）。
  # 首选「Go 函数级补丁」：把 exebox.Availability 改成 return false（沙箱直接判不可用，
  # 不再发 clone），顺带把 updater.triggerUpdateShared 改成 return 1 关自更新。
  # 名字找不到时退回 svc 站点方式（patch-ns-clone.py）。
  say "4/7 关掉终端沙箱探测 + 自更新（Go 函数级补丁）"
  set +e
  "$PY" "$HERE/patch-go-func.py" "$TMP/agy.patched" "$TMP/agy.final"
  GF_RC=$?
  set -e
  if [ "$GF_RC" != 0 ]; then
    if [ "$GF_RC" = 3 ]; then
      echo "    函数名对不上，退回 svc 站点方式…"
    else
      echo "    patch-go-func.py 出错（rc=$GF_RC），放弃安装" >&2; exit 1
    fi
    set +e
    "$PY" "$HERE/patch-ns-clone.py" "$TMP/agy.patched" "$TMP/agy.final"
    NS_RC=$?
    set -e
    case "$NS_RC" in
      0) ;;
      3) echo "    警告：两种补丁都没打上（该版本可能不需要）；冒烟失败会自动回滚" >&2 ;;
      *) echo "    patch-ns-clone.py 出错（rc=$NS_RC），放弃安装" >&2; exit 1 ;;
    esac
  fi

  say "5/7 自签名"
  "$SIGN" sign -inFile "$TMP/agy.final" -outFile "$TMP/agy.signed" -selfSign "1" >/dev/null
  mkdir -p "$AGY_DIR"
  # 备份当前可用版本（agy + glibc 目录），冒烟失败时回滚
  [ -x "$AGY_DIR/agy" ] && cp -f "$AGY_DIR/agy" "$AGY_DIR/agy.prev"
  "$RM" -rf "$AGY_DIR/glibc.prev"
  [ -d "$AGY_DIR/glibc" ] && cp -rf "$AGY_DIR/glibc" "$AGY_DIR/glibc.prev"
  # 切换模式：glibc 模式铺 glibc 目录；static 模式清掉它（launcher 按目录是否存在判断）
  if [ "$MODE" = glibc ]; then
    "$RM" -rf "$AGY_DIR/glibc"
    mkdir -p "$AGY_DIR/glibc"
    cp -f "$TMP/glibc/"* "$AGY_DIR/glibc/"
    chmod +x "$AGY_DIR/glibc/ld-linux.so"
  else
    "$RM" -rf "$AGY_DIR/glibc"
  fi
  cp "$TMP/agy.signed" "$AGY_DIR/agy.new"
  chmod +x "$AGY_DIR/agy.new"
  mv "$AGY_DIR/agy.new" "$AGY_DIR/agy"

  # 冒烟测试：用不存在的模型走一遍会话初始化 —— 不会真的调模型（不耗额度），
  # 但足以触发"遇到 seccomp 白名单外调用就 SIGSYS"这类平台兼容问题。
  #   rc 159 = SIGSYS，rc 126 = 没签名/不可执行 → 判定新版本不可用
  # 假模型会让 agy 以 rc=1 报 "invalid model selection"，那属于正常。
  say "5.5/7 冒烟测试（不耗额度）"
  set +e
  run_agy -p "ping" --model __ohos_smoke__ >/dev/null 2>&1
  RC=$?
  set -e
  case "$RC" in
    159|126|127)
      echo "    冒烟失败：rc=$RC（159=SIGSYS 撞 seccomp，126/127=未签名或缺少动态加载器）" >&2
      if [ -f "$AGY_DIR/agy.prev" ]; then
        mv -f "$AGY_DIR/agy.prev" "$AGY_DIR/agy"
        "$RM" -rf "$AGY_DIR/glibc"
        [ -d "$AGY_DIR/glibc.prev" ] && cp -rf "$AGY_DIR/glibc.prev" "$AGY_DIR/glibc"
        echo "    已回滚到上一个可用版本：$(run_agy --version 2>/dev/null || echo '?')" >&2
      else
        echo "    没有可回滚的旧版本" >&2
      fi
      "$RM" -rf "$TMP"
      exit 1
      ;;
    *)
      cp -f "$AGY_DIR/agy" "$AGY_DIR/agy.good"
      [ -f "$AGY_DIR/agy.prev" ] && "$RM" -f "$AGY_DIR/agy.prev"
      "$RM" -rf "$AGY_DIR/glibc.prev"
      echo "    OK（rc=$RC）"
      ;;
  esac
  "$RM" -rf "$TMP"
fi

say "6/7 准备自签名 bash"
mkdir -p "$BIN_DIR"
BASH_SRC=""
for c in /data/service/hnp/bin/bash "$HOME/.harmonybrew/bin/bash" /bin/bash /usr/bin/bash; do
  [ -x "$c" ] && BASH_SRC=$c && break
done
if [ -z "$BASH_SRC" ]; then
  echo "找不到可用的 bash，请先安装（brew install bash）" >&2
else
  # 已经是签名过、且能跑的就不重复处理
  if [ -x "$BIN_DIR/bash" ] && "$BIN_DIR/bash" -c 'exit 0' 2>/dev/null; then
    echo "    $BIN_DIR/bash 已就绪"
  else
    cp "$BASH_SRC" "$BIN_DIR/bash.raw"
    "$SIGN" sign -inFile "$BIN_DIR/bash.raw" -outFile "$BIN_DIR/bash" -selfSign "1" >/dev/null
    chmod +x "$BIN_DIR/bash"
    "$RM" -f "$BIN_DIR/bash.raw"
    "$BIN_DIR/bash" -c 'exit 0' || { echo "自签名 bash 无法执行，PATH 修复会失败" >&2; }
    echo "    $BIN_DIR/bash <- $BASH_SRC"
  fi
fi

say "7/7 安装启动器"
cp "$ROOT/templates/agy.launcher.sh" "$BIN_DIR/agy"
chmod +x "$BIN_DIR/agy"

MARK="# >>> ohos-agy >>>"
if [ -f "$HOME/.zshrc" ] && ! grep -q 'opt/bin' "$HOME/.zshrc" 2>/dev/null; then
  {
    echo ""
    echo "$MARK"
    echo 'export PATH="$HOME/opt/bin:$PATH"'
    echo "# <<< ohos-agy <<<"
  } >> "$HOME/.zshrc"
  echo "    已写入 ~/.zshrc"
elif [ ! -f "$HOME/.zshrc" ]; then
  echo "    未发现 ~/.zshrc，跳过 PATH 写入；请手动把 $HOME/opt/bin 加入 PATH"
else
  echo "    ~/.zshrc 已有 opt/bin，跳过"
fi

say "完成：$(run_agy --version 2>/dev/null || echo '版本读取失败')"
echo "新开终端或执行 'exec zsh'，然后直接敲 agy"
echo "冒烟测试：agy -p \"运行 echo ok 并告诉我输出\""
