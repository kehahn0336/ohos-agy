#!/bin/sh
# SPDX-License-Identifier: MIT
# agy 启动器（由 install.sh 安装到 ~/opt/bin/agy）
#
# 三点缺一不可：
# 1) ~/opt/bin 前置到 PATH —— agy 用 LookPath("bash")，鸿蒙 bundle 里的 bash
#    对第三方 ELF 是 exec 拒绝的，必须命中这里自签名的 bash
# 2) --dangerously-skip-permissions —— 不加的话 headless 下工具调用会被软拒绝。
#    注意：1.5.28 起它还能顺带跳过命名空间沙箱，1.5.30 起不行了 —— 沙箱可用性
#    探测改成启动时无条件执行（store.go），得靠 install.sh 打的
#    patch-ns-clone.py 中和，否则原生 -p 直接 rc=159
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

# qemu 兼容层：兜底用。装好 patch-ns-clone.py 之后 1.5.30 原生就能跑，一般用不到；
# 万一新版换了个我们没覆盖的沙箱路径、原生又撞上 SIGSYS，可以临时走这里
# （qemu-user 不把 namespace clone 转发给宿主内核，所以绕得过去）。
#   AGY_USE_QEMU=1 agy ...
if [ "${AGY_USE_QEMU:-0}" = "1" ]; then
  if [ -x "$HOME/opt/bin/qemu-aarch64" ]; then
    exec "$HOME/opt/bin/qemu-aarch64" "$BIN" --dangerously-skip-permissions "$@"
  fi
  echo "AGY_USE_QEMU=1 但找不到 ~/opt/bin/qemu-aarch64" >&2
  exit 1
fi

exec "$BIN" --dangerously-skip-permissions "$@"
