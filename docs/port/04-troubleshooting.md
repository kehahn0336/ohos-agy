# 04 · 故障对照表

## 按症状查

| 症状 | 退出码 | 原因 | 处理 |
|---|---|---|---|
| `FATAL: kernel too old` | 134 | 补丁没打上 / 被自动更新覆盖 | 重跑 `scripts/repatch.py` 再签名 |
| 突然 `Permission denied`（126），版本号还变了 | 126 | **agy 后台自更新**把二进制换成了官方未签名版（部分版本无视 `AGY_CLI_DISABLE_AUTO_UPDATE`） | 启动器已带自愈：检测到不可用即从 `~/opt/agy/agy.good` 复制回来；也可 `bash scripts/install.sh --force` 重装 |
| `zsh: invalid system call (core dumped)` | 159 | 进了命名空间沙箱 | 用启动器（内含 `--dangerously-skip-permissions`） |
| `run bash: fork/exec .../bundle/.../bash: permission denied` | 0（工具内失败） | PATH 里的 bash 在 HAP bundle 里 | 自签名 bash 放 `~/opt/bin` 并前置 PATH |
| `Permission denied` 直接执行任何 ELF | 126 | 该 ELF 没签名 | `binary-sign-tool sign -selfSign 1` |
| `缺少 binary-sign-tool`（安装脚本直接退出） | 1 | **系统 OTA 后 `/data/service/hnp/bin` 被重写**，工具被移除（2026-11-26 实测） | **工具没消失，搬到了 SDK 里**：`/data/service/hnp/hmos-clt.org/*/sdk/default/openharmony/toolchains/lib/binary-sign-tool`（脚本已自动发现）；也可 `BINARY_SIGN_TOOL=/path bash scripts/install.sh --force`。注意别拷到 `~/opt/bin`，该工具自身未签名，出了 SDK 目录就 `Operation not permitted` |
| `timeout: exec ...: Operation not permitted` | 126 | 二进制放在 `/tmp` 下 | 移到 `$HOME/**` 再执行 |
| `exec format error` | 126 | 架构不对（下了 x86 版） | 用 `linux_arm64` manifest（2026-12 起；旧名 `linux_arm64_musl` 已 404） |
| `cannot execute: required file not found` | 126 / 127 | 上游 2026-12（1.6.x 起）把 Linux 构建从**静态 musl 换成动态 glibc**，需要 `/lib/ld-linux-aarch64.so.1`（以及 `libc.so.6`/`libm.so.6`/`libpthread.so.0`/`libdl.so.2`/`librt.so.1`/`libresolv.so.2`），鸿蒙只有 musl loader | `install.sh` 已支持：检测到动态构建自动走 **glibc 模式**（`fetch-glibc.py` 下 Debian libc6 → `patch-glibc.py` 给 ld.so 打 mmap 垫片 + rseq 假成功 → 启动器用 `ld.so --library-path` 拉起）。仍想留静态版就用 1.6.1 |
| `check-update.sh` 报 `HTTP 404` | 2 | 上游改了 platform 名（2026-12：`linux_arm64_musl` → `linux_arm64`） | 脚本已按 `linux_arm64` → `linux_arm64_musl` 顺序都试；两个都 404 说明上游又改名了 |
| `Signal 31 (core dumped)` / 退出码 159，**且 `--version` 正常** | 159 | agy ≥ **1.5.30** 启动时无条件探测 OS 终端沙箱，Linux 上靠 unprivileged user namespace → `clone(CLONE_NEWUSER\|CLONE_NEWPID\|CLONE_NEWNS\|CLONE_NEWUTS\|…)` 被鸿蒙沙箱 `SECCOMP_RET_KILL_PROCESS` 直接杀掉（不投递信号，agy 的降级分支没机会跑）。这在标准 Linux 上完全合法，是移植层的兼容缺口，不是上游 bug | 重跑 `bash scripts/install.sh --force`（会打 `patch-ns-clone.py`）。手动验证：`python3 -c "print('OHOS-AGY-NS-CLONE-NEUTRAL' in open('$HOME/opt/agy/agy','rb').read())"` 应为 `True`。兜底：`AGY_USE_QEMU=1 agy ...`（需 `~/opt/bin/qemu-aarch64`，启动慢几秒） |
| `Eligibility check failed ... EOF` | 1 | 网络到 `*.googleapis.com` 抖动 | 直接重试，与移植无关 |
| 命令“执行了”但无输出 | 0 | headless 下工具被软拒绝 | 确认带了 `--dangerously-skip-permissions` |
| `No auth type is selected` / `Please sign in` | 1 | 未登录 | 跑一次 `agy`（不加参数），浏览器授权后把 code 粘回终端 |

## 升级 agy

只用仓库里的脚本，别用 `agy update`（会装回官方未签名版）：

```sh
bash scripts/check-update.sh        # 0=最新 10=有新版 2=查询失败
bash scripts/install.sh --force     # 真正升级：下载→补丁→签名→启动器
```

## 升级 agy 之后

自动更新会覆盖补丁并破坏签名。稳妥做法：

```sh
# 1. 关掉自动更新（可选，改 settings）
#    ~/.gemini/antigravity-cli/settings.json

# 2. 重新下载 + 打补丁 + 签名
bash scripts/install.sh

# 3. 验证
agy --version && agy -p "运行 echo ok"
```

## 排查手法

**要看工具的真实报错**，别只看模型转述：

```sh
agy -p "..." --output-format stream-json | grep -o '"output":"[^"]*"'
```

**要看 agy 自己的日志**：

```sh
ls -t ~/.gemini/antigravity-cli/log/*.log | head -1
```

**要确认某个系统调用是否被拦**：

```sh
python3 scripts/probe_seccomp.py
```

**要确认补丁是否在**：

```sh
# 内核版本补丁（1.5.13 偏移）：那两条分支是否已变 NOP
~/.harmonybrew/opt/llvm@22/bin/llvm-objdump -d --start-address=0xafc0b78 \
  --stop-address=0xafc0b84 ~/opt/agy/agy | tail -4
# 期望看到  d503201f  nop

# 命名空间 clone 中和（1.5.30+）：找 marker
python3 -c "print('OHOS-AGY-NS-CLONE-NEUTRAL' in open('$HOME/opt/agy/agy','rb').read())"
# 期望 True；或者直接跑 bash scripts/verify.sh
```

**要确认 agy 为什么降级**（它自己会写日志）：

```sh
ls -t ~/.gemini/antigravity-cli/log/*.log | head -1 | xargs grep -n "Terminal sandbox unavailable"
# 期望：cannot create the sandbox's user namespace: fork/exec ...: function not implemented (ENOSYS)
```

## 已知环境事实（供以后排查参考）

- `uname -a` → `HarmonyOS localhost HongMeng Kernel 1.13.0 ... aarch64 Toybox`
- libc 是 **musl**（`/lib/ld-musl-aarch64.so.1`），没有 glibc
- `/bin/sh` 是 Toybox 的 sh，可用；`/bin/bash` 不存在
- `ptrace` 被禁（`PTRACE_TRACEME` → EACCES），不能用 strace/gdb
- `hilog` 在应用沙箱里读不到内容（输出 0 行）
- 用户区 `$HOME` 是 hmdfs：**不支持 symlink**（npm 需 `--no-bin-links`）
- agy 的**后台自更新产物是动态链接**的，且 2026-12 起官方 manifest 的 linux 构建
  （`linux_arm64`，1.6.2+）也变成动态链接 glibc —— 在应用沙箱里找不到
  `ld-linux-aarch64.so.1`（只有 `/lib/ld-musl-aarch64.so.1`），`exec` 直接
  `required file not found`（rc=126/127）。`install.sh` 的构建类型守卫会拦下这种包。
  升级只能走 `install.sh --force`，别用 `agy update` / 后台自更新。
- manifest platform 名：2026-12 之前是 `linux_arm64_musl`，之后是 `linux_arm64`
  （旧名 404）。脚本两个都试。
- 执行段是 **R+E 不可写**：往里塞探针/跳板时不能用固定 scratch buffer（会 SEGV_ACCERR，
  `sigcode=2`）。要写东西只能找 `.bss`（如 `__libc_freeres_ptrs`）或用栈。
