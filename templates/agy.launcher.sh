#!/bin/sh
# SPDX-License-Identifier: MIT
# agy 启动器（由 install.sh 安装到 ~/opt/bin/agy）
#
# 两种模式，看 ~/opt/agy/glibc/ 是否存在：
#   - 静态版（agy <= 1.6.1）：直接 exec agy
#   - glibc 动态版（1.6.4+）：exec 自带的 ld.so --library-path <glibc 目录> agy
#     （ld.so 与 libc 已被 install.sh 打过「鸿蒙适配」补丁）
#
# 要点：
# 1) ~/opt/bin 前置到 PATH —— agy 用 LookPath("bash")，鸿蒙 bundle 里的 bash
#    对第三方 ELF 是 exec 拒绝的，必须命中这里自签名的 bash
# 2) --dangerously-skip-permissions —— 不加的话 headless 下工具调用会被软拒绝。
#    1.5.30 起终端沙箱探测改成启动时无条件执行，得靠 install.sh 的
#    patch-go-func.py（exebox.Availability -> false）或 patch-ns-clone.py 兜住
# 3) 二进制本身已自签名
PATH="$HOME/opt/bin:$PATH"
export PATH
# 关自动更新（部分版本会无视这个变量，所以启动器还有下面的自愈逻辑）
AGY_CLI_DISABLE_AUTO_UPDATE=1
export AGY_CLI_DISABLE_AUTO_UPDATE
# 别把内嵌的 ripgrep 解出来（会写文件/占空间，且解出来也未必能跑）
ANTIGRAVITY_DISABLE_EMBEDDED_RIPGREP=1
export ANTIGRAVITY_DISABLE_EMBEDDED_RIPGREP

AGY_DIR="$HOME/opt/agy"
BIN="$AGY_DIR/agy"
GOOD="$AGY_DIR/agy.good"
GLIBC="$AGY_DIR/glibc"

# 运行 agy（不 exec，用于自愈探测）
run_agy() {
  if [ -x "$GLIBC/ld-linux.so" ]; then
    "$GLIBC/ld-linux.so" --library-path "$GLIBC" "$BIN" "$@"
  else
    "$BIN" "$@"
  fi
}

# 自愈：agy 的后台自更新会悄悄把二进制换成官方未签名版（跑起来就是
# "Permission denied"）。发现不可用就从上一次可用的干净副本恢复。
if [ ! -x "$BIN" ] || ! run_agy --version >/dev/null 2>&1; then
  if [ -x "$GOOD" ]; then
    cp -f "$GOOD" "$BIN" 2>/dev/null || true
    chmod +x "$BIN" 2>/dev/null || true
  fi
fi

if [ -x "$GLIBC/ld-linux.so" ]; then
  exec "$GLIBC/ld-linux.so" --library-path "$GLIBC" "$BIN" --dangerously-skip-permissions "$@"
fi
exec "$BIN" --dangerously-skip-permissions "$@"
