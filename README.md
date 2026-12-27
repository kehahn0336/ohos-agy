# ohos-agy

![license](assets/badges/license.svg) ![platform](assets/badges/platform.svg) ![agy](assets/badges/agy-version.svg)

**简体中文** | [English](README.en.md)

> 非官方移植。对 Google Antigravity CLI（`agy`）的静态 Linux 构建打补丁、自签名，绕过鸿蒙对命名空间克隆的 seccomp 封锁。
> 与 Google 无关联；不随仓库分发任何 Google 二进制，`install.sh` 从官方发布端点下载。

在 **HarmonyOS / OpenHarmony PC** 上运行 **Google Antigravity CLI（`agy`）** 的非官方移植工程。

> **状态：可用。** 2026-11-22 实测（HarmonyOS PC / aarch64 / HongMeng Kernel 1.13.0 / agy **1.5.14**；1.5.13 亦验证过）：
> 对话、读写文件、执行 shell、全量构建 HAP 全部通过。
>
> 2026-12-13 补测 **1.5.30**：打完 `patch-ns-clone.py` 后**原生可用**（`--version` / `-p ping` / `-p 1+1` /
> `models` / `usage` 全部 rc=0）。1.5.30 的终端沙箱探测改成启动时无条件执行，`--dangerously-skip-permissions`
> 不再能绕开 —— 详见 [02](docs/port/02-seccomp-namespace.md)。

```sh
cd ~/project/ohos-agy
bash scripts/install.sh
exec zsh
agy --version      # 1.5.14
```

---

## 这是什么，不是什么

**是**：一份**二进制补丁 + 运行环境修复**配方。官方 `agy` 只发 macOS / Windows / Linux / Googlebook，安装脚本 `uname -s` 认不出 `HarmonyOS` 就直接退出；但二进制本身能跑，卡点有三处，全部可绕过。

**不是**：不是重实现，也不是把 Antigravity App / IDE 搬到鸿蒙。桌面端那套（Electron 壳 + 203 MB 动态链接 glibc 的 `language_server`）确实搬不动，见 [可行性报告](docs/antigravity-harmonyos-feasibility.md) —— 那份结论仍然成立，只是**不适用于 CLI**。

> 修正说明：早期「本机跑 agy 不可行」的结论，基于 **glibc 动态构建** 且未打内核版本补丁的实验。CLI 的 `linux-arm64-musl` 构建是**静态**链接，补掉 glibc 的启动检查后可以正常运行。

---

## 三个阻塞点

| # | 阻塞点 | 现象 | 解法 |
|---|---|---|---|
| 1 | glibc 内核版本检查 | `FATAL: kernel too old`，退出码 134（SIGABRT） | NOP 掉两处条件分支 → [01](docs/port/01-kernel-too-old.md) |
| 2 | 终端沙箱用命名空间 | 启动即 SIGSYS（rc=159），进程被杀 | `patch-ns-clone.py` 把那次 `clone(CLONE_NEW*)` 中和成 ENOSYS，让 agy 走自带的降级分支 → [02](docs/port/02-seccomp-namespace.md) |
| 3 | 默认 shell 在 HAP bundle 里 | `fork/exec .../bundle/.../bash: permission denied` | 自签名 bash 放 `~/opt/bin` 并前置 PATH → [03](docs/port/03-bash-exec-denied.md) |

三条缺一不可。装完之后：

```sh
$ agy -p "运行 echo hello"
Command exited with code 0.
Command output:
hello
```

---

## 实测输出

真实终端记录（agy 1.5.14 / 鸿蒙 PC / nextPDF 工程），不是示意：

```console
$ agy -p "在 app 目录执行一次构建（assembleHap），把结果告诉我"

> ohpm install 完成（0s 120ms）
> hvigor Finished :entry:assembleHap... after 1 ms
> hvigor BUILD SUCCESSFUL in 3 s 244 ms
  33 个任务：14 executed, 19 up-to-date

产物：app/entry/build/default/outputs/default/entry-default-signed.hap (261 KB)
```

---

## 安装

```sh
bash scripts/install.sh             # 幂等；已安装会跳过下载
bash scripts/check-update.sh        # 只查有没有新版（不改动任何文件）
bash scripts/install.sh --force     # 升级：下载最新版并重新打补丁+签名
bash scripts/verify.sh           # 六项本地自检
```

`install.sh` 依次做：

1. 按 manifest 拉 `linux_arm64` 版 agy（旧 platform 名 `linux_arm64_musl` 已 404，脚本两个都试），校验 SHA-512
2. `scripts/repatch.py` 定位并 NOP 掉内核版本检查（不写死偏移，换版本可用）
3. `scripts/patch-ns-clone.py` 中和终端沙箱探测里的 `clone(CLONE_NEW*)`（同样不写死偏移）
4. `binary-sign-tool -selfSign 1` 自签名（鸿蒙要求所有 ELF 带签名）
5. 冒烟测试（不耗额度），失败自动回滚到上一版
6. 复制并签名一份 bash 到 `~/opt/bin/bash`
7. 生成启动器 `~/opt/bin/agy`，往 `~/.zshrc` 追加 PATH（已有则跳过）

依赖：`curl`、`tar`、`python3`、`binary-sign-tool`（后两个鸿蒙 PC 自带）。
两个补丁器都是**纯 Python**（连 NDK 都不需要），按指令模式/字符串定位，不写死偏移。

### 升级：自带冒烟测试与回滚

`install.sh` 装完会立刻做一次**不耗额度**的冒烟测试（`-p ping --model __ohos_smoke__`，
用不存在的模型走一遍会话初始化，不会真的请求模型）：

| rc | 含义 | 处理 |
|---|---|---|
| 159 | SIGSYS，撞上鸿蒙 seccomp 白名单 | 自动回滚到上一版并退出 1 |
| 126 | 未签名 / 不可执行 | 同上 |
| 其他 | 正常 | 保留新版本，刷新 `agy.good` |

所以升级不会把能用的版本弄坏：坏版本进不了 `~/opt/agy/agy`。

### 关于 binary-sign-tool

鸿蒙要求所有 ELF 带签名，`install.sh` 会自动在下列位置查找签名器：

```
~/command-line-tools/sdk/default/openharmony/toolchains/lib/binary-sign-tool   ← 推荐
~/opt/bin/binary-sign-tool
/data/service/hnp/hmos-clt.org/*/sdk/default/openharmony/toolchains/lib/binary-sign-tool
/data/service/hnp/bin/binary-sign-tool
```

**2026-11-26 的 OTA 把最后一条路径下的工具删掉了**，所以现在优先用前两条。也可以显式指定：

```sh
BINARY_SIGN_TOOL=/path/to/binary-sign-tool bash scripts/install.sh --force
```

注意：系统目录里那份**依赖路径信任**，拷出来会 `Operation not permitted`；`command-line-tools` 那份自带签名，可以放 `~/opt/bin` 长期使用。两者签名结果逐字节一致。

`check-update.sh` 的退出码：`0` 已最新，`10` 有新版本，`2` 查询失败 —— 可以直接写进定时脚本。

> ⚠️ 不要用 `agy update` 升级：它下载的是**官方未打补丁、未签名**的二进制，装完就起不来。升级只走 `install.sh --force`。

---

## 代价与限制

| 项 | 状态 |
|---|---|
| 沙箱隔离 | **不可用**。鸿蒙对 `clone(CLONE_NEW*)` 是 `SECCOMP_RET_KILL_PROCESS`（杀进程，不返回错误），agy 的降级分支拿不到错误码。`patch-ns-clone.py` 让它拿到 ENOSYS，agy 就走"本机没有 OS 沙箱"的降级路径 |
| 工具确认 | **全部免确认**（`--dangerously-skip-permissions`，同一个开关控制，无法只关沙箱、保留确认） |
| 自动更新 | **必须关闭**（启动器已设 `AGY_CLI_DISABLE_AUTO_UPDATE=1`）。否则后台更新会替换成**未签名且动态链接**的二进制：未签名 → `Permission denied`（126）；动态链接 → 沙箱里找不到 `ld-musl-aarch64.so.1`，`exec` 直接 `No such file or directory`（127） |
| 平台判定 | 不影响。agy 是 Go 静态二进制，`GOOS=linux` 本来就对 |
| 网络 | 需能连 `*.googleapis.com`；国内网络偶发 `EOF`，重试即可 |
| 架构 | 仅 aarch64（鸿蒙 PC / 2in1） |

---

## 目录

```
ohos-agy/
├── README.md                                  # 中文（默认）
├── README.en.md                               # English
├── docs/
│   ├── port/                                  # 移植实现文档（本工程核心）
│   │   ├── 01-kernel-too-old.md
│   │   ├── 02-seccomp-namespace.md
│   │   ├── 03-bash-exec-denied.md
│   │   └── 04-troubleshooting.md
│   ├── antigravity-harmonyos-feasibility.md   # 可行性研究（App/IDE 视角）
│   ├── feasibility-summary.md                 # 上述研究的摘要版
│   ├── evidence-antigravity-package.md        # 官方包体实测证据
│   ├── gate0-experiments.md                   # Gate 0 实验清单
│   ├── hmskills-findings.md                   # 技能格式兼容性
│   └── agy-on-harmonyos.md                    # 早期方案：Linux 主机 + SSH（历史）
├── scripts/
│   ├── install.sh
│   ├── check-update.sh
│   ├── verify.sh
│   ├── repatch.py            # 按字符串自动定位：NOP 掉内核版本检查
│   ├── patch-ns-clone.py     # 按指令模式自动定位：中和 clone(CLONE_NEW*)（回退方案）
│   ├── patch-go-func.py      # 按 Go 函数名打补丁：exebox.Availability / updater
│   ├── fetch-glibc.py        # 从 Debian libc6 deb 解出 glibc 运行时
│   ├── patch-glibc.py        # 给 ld.so 打 mmap 垫片 + rseq 假成功（glibc 模式）
│   └── probe_seccomp.py      # 枚举本机被 seccomp 拦截的 syscall
├── templates/
│   ├── agy.launcher.sh
│   └── zshrc.snippet
└── assets/badges/            # 本地 SVG 徽章（不依赖 shields.io）
```

> 研究缓存（约 1.8 GB 的官方包体与解包产物）**不入库**，复现方法见 [evidence 文档](docs/evidence-antigravity-package.md)。

---

## 版本兼容性

两个补丁器都按字符串/指令模式定位补丁点，不依赖固定偏移，因此新版通常能直接适配；
下表只记录**实际跑过**的组合。

> 1.5.30 起 agy 会在启动时**无条件**探测 OS 终端沙箱（1.5.28 没有这条路径），Linux 上靠
> unprivileged user namespace → `clone(CLONE_NEWUSER|CLONE_NEWPID|CLONE_NEWNS|CLONE_NEWUTS|…)`
> 被鸿蒙沙箱 `SECCOMP_RET_KILL_PROCESS` 直接杀掉（rc=159，`--dangerously-skip-permissions`
> / `--sandbox=false` / `enableTerminalSandbox:false` 都拦不住）。这**不是上游的 bug**——
> 它在正常 Linux 上完全合法，是鸿蒙这边的策略更窄，属于移植层的兼容缺口，由
> `patch-ns-clone.py` 兜住：把那次 clone 的 syscall 号换成未知号，让内核返回 ENOSYS，
> agy 就能走它自带的 "Terminal sandbox unavailable" 降级分支。

| agy 版本 | 补丁自动定位 | 对话 / 读写 | 执行命令 | 构建 HAP |
|---|---|---|---|---|
| **1.6.4** | ✅（Go 函数级补丁） | ✅ glibc 模式（自带 glibc + ld.so 垫片） | ✅ | 未复测 |
| **1.6.1** | ✅（10 个站点） | ✅ 原生（已装） | 未复测 | 未复测 |
| **1.5.30** | ✅（13 个站点） | ✅ 原生 | ✅ | 未复测 |
| **1.5.28** | ✅（13 个站点） | ✅ | ✅ | 未复测 |
| **1.5.18** | ✅ | ✅ | ✅ | 未复测 |
| **1.5.14** | ✅ | ✅ | ✅ | 未复测（命令执行已测） |
| **1.5.13** | ✅ | ✅ | ✅ | ✅ `clean` 5.6s + `build` 18.1s |
| 其他版本 | 预期可用 | — | — | — |

> ⚠️ **2026-12 上游把 Linux 构建换成了动态链接 glibc**（1.6.x 起，platform 也从
> `linux_arm64_musl` 改成 `linux_arm64`）。该构建需要 `/lib/ld-linux-aarch64.so.1` +
> `libc.so.6` 等一整套 glibc；鸿蒙只有 musl loader（`/lib/ld-musl-aarch64.so.1`），
> 直接 `exec` 会 `required file not found`（rc=126/127）。
>
> **`install.sh` 已支持**：检测到动态构建时自动走「glibc 模式」——
> 下载 Debian arm64 的 `libc6` 解出 7 个库，给 ld.so 打 **mmap 垫片**（沙箱不允许对文件映射
> 做 PROT_EXEC，就把「map 文件→mprotect」换成「匿名内存→pread 拷贝→mprotect」，匿名内存
> mprotect 到 R|X 是允许的）、给 ld.so/libc 的 `rseq` 打「假成功」，启动器改用
> `ld.so --library-path <glibc 目录> agy`。原生运行、不用 qemu。
> **最后一个静态版是 1.6.1**（仍走原来的静态路径）。

已验证的具体能力（1.5.13 / nextPDF）：

- 读代码：正确识别 Hvigor + ohpm、Stage 模型、`entry` 模块、`EntryAbility`
- 执行命令：`git status`、`ls`、构建脚本
- 全量构建：`CompileArkTS` 7.3s，33 个任务 32 executed → 产出签名 HAP

---

## FAQ

**能装在鸿蒙手机 / 平板上吗？**
未测试。沙箱限制和 PC 一致，理论上可行，但没有设备验过，别当承诺。

**为什么必须关掉沙箱？**
鸿蒙对 `clone(CLONE_NEW*)` 是 `SECCOMP_RET_KILL_PROCESS` —— 直接杀进程，不返回错误码，
agy 的降级逻辑拿不到错误码。`patch-ns-clone.py` 把那次 clone 的 syscall 号换成未知号，
让内核返回 ENOSYS，agy 就能正常走"本机没有 OS 沙箱"的降级分支（它自己会打
`Terminal sandbox unavailable` 日志然后继续跑）。

**会被 Google 封号吗？**
不会。用的是你本人账号、官方端点和官方 CLI，行为与官方版本一致，只是二进制被打了补丁。

**升级会不会坏？**
会。升级必须重新打补丁并签名，`check-update.sh` 能提前告诉你有没有新版；升级用 `install.sh --force`，不要用 `agy update`。

**和官方 CLI 有什么差别？**
没有沙箱隔离、没有工具调用确认、不能自动更新。功能本身一致。

**为什么不 fork 一份自己维护？**
agy 是闭源二进制，没有源码可 fork；只能做二进制补丁。

---

## 免责

- `agy` 是 Google 的**闭源**二进制（`github.com/google-antigravity/antigravity-cli` 只有 README 与 issue 模板，无源码、无 LICENSE 文件）。
- 本工程只做**二进制补丁 + 自签名 + 启动器**，不重新实现、不修改功能逻辑、不规避授权。
- 不随仓库分发任何 Google 二进制；`install.sh` 从 Google 官方发布端点下载。
- Antigravity 是 Google LLC 的商标。本工程与 Google 无关联，名称仅用于说明移植对象。
- 关掉沙箱意味着 agent 对本机文件系统有完全控制权，请自行评估风险，仅限个人在本机使用。
- 自签名会降低系统完整性保证，仅建议在开发机上使用。

## 许可

代码与文档：MIT，见 [LICENSE](LICENSE)（© 2026 kehahn）。第三方软件与商标说明见 [NOTICE](NOTICE.md)。
