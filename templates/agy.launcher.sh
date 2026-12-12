#!/bin/sh
# SPDX-License-Identifier: MIT
# agy 启动器（由 install.sh 安装到 ~/opt/bin/agy）
#
# 三点缺一不可：
# 1) ~/opt/bin 前置到 PATH —— agy 用 LookPath("bash")，鸿蒙 bundle 里的 bash
#    对第三方 ELF 是 exec 拒绝的，必须命中这里自签名的 bash
# 2) --dangerously-skip-permissions —— 不加会进命名空间沙箱，鸿蒙对
#    clone(CLONE_NEW*) 直接 SIGSYS 杀进程
# 3) 二进制本身已自签名
PATH="$HOME/opt/bin:$PATH"
export PATH
# 关自动更新（部分版本会无视这个变量，所以启动器还有下面的自愈逻辑）
AGY_CLI_DISABLE_AUTO_UPDATE=1
export AGY_CLI_DISABLE_AUTO_UPDATE

BIN="$HOME/opt/agy/agy"
GOOD="$HOME/opt/agy/agy.good"

# 自愈：agy 的后台自更新会悄悄把二进制换成官方未签名版（跑起来就是
# "Permission denied"）。发现不可用就从上一次可用的干净副本恢复。
if [ ! -x "$BIN" ] || ! "$BIN" --version >/dev/null 2>&1; then
  if [ -x "$GOOD" ]; then
    cp -f "$GOOD" "$BIN" 2>/dev/null || true
    chmod +x "$BIN" 2>/dev/null || true
  fi
fi

# qemu 兼容层：agy 1.5.30 起原生运行会撞上鸿蒙 seccomp 白名单外的系统调用，
# 直接 Signal 31（SIGSYS）。放到 qemu-user 下可绕过（代价：启动慢几秒）。
#   AGY_USE_QEMU=1 agy ...
if [ "${AGY_USE_QEMU:-0}" = "1" ]; then
  if [ -x "$HOME/opt/bin/qemu-aarch64" ]; then
    exec "$HOME/opt/bin/qemu-aarch64" "$BIN" --dangerously-skip-permissions "$@"
  fi
  echo "AGY_USE_QEMU=1 但找不到 ~/opt/bin/qemu-aarch64" >&2
  exit 1
fi

exec "$BIN" --dangerously-skip-permissions "$@"
