# 02 · 执行命令为什么 SIGSYS（命名空间被内核拒绝）

## 现象

TUI 里让它执行任何命令：

```
> 读取这个项目
○ Running (ls -la && find . ...)
zsh: invalid system call (core dumped)  ~/opt/bin/agy
```

headless 下更清楚：

```
$ agy -p "执行 shell 命令 echo hello"
$ echo $?      # 159
```

159 = 128 + 31 = **SIGSYS**。

## 先分清三件事

| 层 | 报错形态 | 程序能否挽救 |
|---|---|---|
| 文件权限 / uid | `EACCES` | 能，捕获后降级 |
| 特权 / capability | `EPERM` | 能，捕获后降级 |
| **seccomp 白名单** | **SIGSYS，进程当场死** | **不能，代码根本没机会跑** |

agy 碰到的是第三种。

## 实测：哪些调用会被杀

`scripts/probe_seccomp.py` 用 fork 逐号探测（不 exec，秒级完成）：

```sh
python3 scripts/probe_seccomp.py
# BLOCKED: [18, 39, 40, 41, 42, 51, 58, 89, 97, 100, 104, ... 460]
```

几个关键的：

| 调用号 | 名称 | 结果 |
|---|---|---|
| 97 | `unshare` | 杀 |
| 268 | `setns` | 杀 |
| 40 | `mount` | 杀 |
| 41 | `pivot_root` | 杀 |
| 51 | `chroot` | 杀 |
| 89 | `readlinkat` | 杀 |
| 435 | `clone3` | 杀 |
| 436 | `close_range` | 杀 |
| 437 | `openat2` | 杀 |
| 444~446 | `landlock_*` | 杀 |
| 317 / 321 | `seccomp` / `bpf` | 杀 |
| 400+ | 绝大多数新调用 | 杀 |

## 真正的凶手：带命名空间标志的 clone

`clone` 本身**没有被禁**，但带 `CLONE_NEW*` 就死。实测：

```
clone(CLONE_VM|CLONE_VFORK)         → 正常（子进程能跑）
clone(CLONE_NEWNS)                  → SIGSYS
clone(CLONE_NEWUSER)                → SIGSYS
clone(CLONE_NEWPID / NEWNET /
      NEWIPC / NEWUTS / NEWCGROUP)  → SIGSYS
```

agy 执行命令前要创建隔离环境（namespace + landlock 那套），第一步 `clone(CLONE_NEW*)` 就被杀。

## 为什么“改返回值”这招不灵

标准 Linux 上，这类能力缺失会返回 `EPERM`，CLI 会走“沙箱不可用，直接执行”的降级分支。鸿蒙直接发信号，**降级逻辑永远轮不到执行**。

我试过把它们全部改成返回 `ENOSYS`（`mov x0, #-38` + `nop` 替换 `bl`）：

- 单独改 landlock(444) → 照崩
- 改 clone3 / close_range / openat2 → 照崩
- 改 unshare / mount / chroot / setns → 照崩
- 改 readlinkat / seccomp / bpf / 全部 prctl 选项 → 照崩
- **把 226 个被禁调用、2149 个调用点一次性全改** → **还是崩**

原因：这一版的 `clone` 是 Go 运行时用内联汇编发的（`MOVD trap+0(FP), R8; SVC`），trap 号和 flags 都在运行时决定，静态扫描找不到可改的字面量。`ptrace` 也被禁（`TRACEME → EACCES`），没法 strace。

## 实际解法：中和那次 clone（`scripts/patch-ns-clone.py`）

标准 Linux 上这类能力缺失会返回 `EPERM`，CLI 会走"沙箱不可用，直接执行"的降级分支。
鸿蒙是**发信号**（准确说是 `SECCOMP_RET_KILL_PROCESS`），降级逻辑永远轮不到执行。

但只要让那次 `clone` **拿不到 KILL**，降级分支就能跑。所以 `install.sh` 在打内核补丁之后
多打一个 `patch-ns-clone.py`：

- 在可执行段里找三类 `svc #0` 站点：Go 通用 syscall 包装（`ldr x8,[sp,#8]`）、
  直接装填 clone 号（`movz x8/w8,#220`）、glibc `syscall()` 包装（`ubfx x8,x0,#0,#32`）；
- 把站点的 `svc #0` 换成 `b <trampoline>`，trampoline 在运行时按 flags 决定：

  ```asm
  cmp  x8, #220                  ; 不是 clone 就原样放行
  b.ne 2f
  movz x9, #0
  movk x9, #0x3402, lsl #16      ; NEWNS|NEWUTS|NEWUSER|NEWPID
  tst  x0, x9                    ; x0 = clone flags
  b.ne 1f
  2:  svc  #0
  b    3f
  1:  mov  x8, #1000             ; 未知号 → 内核返回 ENOSYS，不触发 seccomp KILL
  svc  #0
  3:  movz x16, #<ret> / movk ×2 / br x16
  ```

- trampoline 放在 `__libc_freeres_fn`（只给 valgrind 用，运行时不会执行）。
  **执行段是 R+E 不可写**，所以 trampoline 里不能用固定 scratch buffer，只能用
  x9 / x16 两个 scratch 寄存器（不碰栈、不改 x0-x8，对 Go 和 glibc 调用方都安全）。
- 站点被误判也没关系 —— trampoline 会在运行时重新校验 `x8`。
- 动态链接版没有 `__libc_freeres_fn`，补丁器会退到"可执行段里找一段全 nop/全 0 的填充"。

agy 收到 ENOSYS 后自己打日志并继续：

```
store.go:34] Terminal sandbox unavailable: cannot create the sandbox's user namespace:
  fork/exec .../agy: function not implemented (ENOSYS)
```

行为等价于"这台机器没有 OS 沙箱"：命令照跑、模型调用/登录/网络都正常。

### 1.5.30 的变化：探测变成无条件

1.5.28 起 `--dangerously-skip-permissions` 能顺带跳过沙箱；**1.5.30 不行了** ——
沙箱可用性探测改成了启动时无条件执行（`store.go`，静默登录之后），跟这些都无关：

| 方式 | 1.5.28 | 1.5.30 |
|---|---|---|
| `--dangerously-skip-permissions` | 有效 | **无效**（rc=159） |
| `--sandbox=false` | — | 无效 |
| `--mode plan` / `--mode accept-edits` | — | 无效 |
| `--settings '{"enableTerminalSandbox":false}'` | — | 键合法，但仍探测 |
| `AGY_CLI_ALLOW_AUTO_AGENT_MODE_WITHOUT_SANDBOX=1` | — | 无效 |
| `settings.json` 的 `permission_mode: "turbo"` | 无效 | 无效 |
| `--no-sandbox` | 不是合法参数 | 不是合法参数 |

判定依据：错误串 `cannot create the sandbox's user namespace` 在 1.5.28 里出现 **0** 次，
1.5.30 与更新的自更新版各 1 次。agy 的预检只看 Debian/Ubuntu 那套 sysctl
（`kernel.unprivileged_userns_clone`、`kernel.apparmor_restrict_unprivileged_userns`），
鸿蒙上这些不存在 → 预检通过 → 真去 clone → 被杀。

### 精确定位手法（可复用）

1. **ELF 注入探针**：把 stub 写进 `__libc_freeres_fn`（`e_entry` 指向它），装一个
   `SA_SIGINFO` 的 SIGSYS handler 并用 `rt_sigaction` 读回校验。
   handler 装了却从不触发 ⇒ 不是 TRAP 而是 KILL。
2. **全量 syscall 追踪**：每个 `svc #0` 站点打 12 字节表项
   （`str x30,[sp,#-16]!` / `bl shared` / `b <site+4>`），shared 把
   `(site, nr, a0, a1, a2)` 写出去。**记录必须写独立 fd** —— agy 会 `dup3` 把
   stderr 重定向到自己的日志文件，写 fd 2 的 trace 会被致盲（qemu 的 `-strace`
   也是在 `dup3(10,2,0)` 处"截断"的，同一个坑）。
3. 记录的**最后一条**就是 killer：

   ```
   clone(0x134021011, NULL, 0x7ece8c3000)
     = CLONE_PIDFD | CLONE_NEWNS | CLONE_NEWUTS | CLONE_NEWUSER
     | CLONE_NEWPID | CLONE_CLEAR_SIGHAND | 0x11
   ```

   同一个 trace 里更早还有一条 `clone(CLONE_VM|CLONE_PIDFD|CLONE_VFORK)`，那是普通
   子进程，正常返回 —— 所以不是"clone 被禁"，是"带 namespace 标志的 clone 被禁"。

## 结论

鸿蒙把“创建命名空间”这个能力从第三方应用进程树里彻底拿掉了，而且剥夺方式是**杀死进程**而不是返回错误。这不是权限问题，是内核策略问题——改 `process.platform` 之类的运行时伪装对它无效（这也解释了为什么 dsh 那种 Node 系移植经验在这里用不上：纯 JS 程序不需要内核特性）。
