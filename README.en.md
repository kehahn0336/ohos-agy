# ohos-agy

![license](assets/badges/license.svg) ![platform](assets/badges/platform.svg) ![agy](assets/badges/agy-version.svg)

[简体中文](README.md) | **English**

> **Unofficial port that makes Google Antigravity CLI (`agy`) run on HarmonyOS PC (aarch64).**
> It patches the glibc kernel-version check inside the static Linux build, self-signs the binary, and works around HarmonyOS's seccomp ban on namespace clones. Verified on HarmonyOS PC with agy 1.5.14 — chat, file I/O, shell commands and a full HAP build all work.
> Not affiliated with Google. Ships no Google binaries; `install.sh` downloads them from Google's own release endpoint.

> **Status: working.** Tested 2026-11-22 on HarmonyOS PC / aarch64 / HongMeng Kernel 1.13.0 with agy **1.5.14** (1.5.13 also verified).
>
> Re-tested 2026-12-13 with **1.5.30**: **runs natively** once `patch-ns-clone.py` is applied
> (`--version` / `-p ping` / `-p 1+1` / `models` / `usage` all rc=0). 1.5.30 made the terminal-sandbox
> availability probe unconditional at startup, so `--dangerously-skip-permissions` no longer avoids it —
> see [02](docs/port/02-seccomp-namespace.md).

```sh
cd ~/project/ohos-agy
bash scripts/install.sh
exec zsh
agy --version      # 1.5.14
```

---

## What this is — and what it is not

**It is** a recipe of **binary patches plus environment fixes**. `agy` ships for macOS / Windows / Linux / Googlebook only, and its installer gives up at `uname -s` returning `HarmonyOS`. The binary itself runs fine; three things block it, and all three can be worked around.

**It is not** a reimplementation, and it does not port the Antigravity App / IDE. The desktop product (Electron shell plus a 203 MB `language_server` dynamically linked against glibc) genuinely cannot be moved — see the [feasibility report](docs/antigravity-harmonyos-feasibility.md). That conclusion still holds; it just **does not apply to the CLI**.

> Correction: the earlier "agy cannot run locally" conclusion came from experiments on the **dynamically linked glibc build**, without the kernel-version patch. The `linux-arm64-musl` CLI build is **statically** linked and runs once glibc's startup check is patched out.

---

## The three blockers

| # | Blocker | Symptom | Fix |
|---|---|---|---|
| 1 | glibc kernel-version check | `FATAL: kernel too old`, exit code 134 (SIGABRT) | NOP two conditional branches → [01](docs/port/01-kernel-too-old.md) |
| 2 | Terminal sandbox uses namespaces | SIGSYS (rc=159) at startup; process killed | `patch-ns-clone.py` neutralises that `clone(CLONE_NEW*)` into ENOSYS so agy takes its own fallback branch → [02](docs/port/02-seccomp-namespace.md) |
| 3 | Default shell lives inside the HAP bundle | `fork/exec .../bundle/.../bash: permission denied` | Self-signed bash in `~/opt/bin`, prepended to PATH → [03](docs/port/03-bash-exec-denied.md) |

All three are required. Once installed:

```sh
$ agy -p "run echo hello"
Command exited with code 0.
Command output:
hello
```

---

## What it looks like

A real session (agy 1.5.14, HarmonyOS PC, nextPDF project) — not a mock-up:

```console
$ agy -p "build the app with assembleHap and tell me the result"

> ohpm install done (0s 120ms)
> hvigor Finished :entry:assembleHap... after 1 ms
> hvigor BUILD SUCCESSFUL in 3 s 244 ms
  33 tasks: 14 executed, 19 up-to-date

artifact: app/entry/build/default/outputs/default/entry-default-signed.hap (261 KB)
```

---

## Install

```sh
bash scripts/install.sh             # idempotent; skips download if already installed
bash scripts/check-update.sh        # check for a newer build only (touches nothing)
bash scripts/install.sh --force     # upgrade: download, patch, sign again
bash scripts/verify.sh              # six local self-checks
```

`install.sh` does the following:

1. Downloads the `linux_arm64` build via its manifest (the old platform name `linux_arm64_musl` now 404s; the script tries both) and verifies SHA-512
2. Runs `scripts/repatch.py` to locate and NOP the kernel-version checks (no hard-coded offsets)
3. Runs `scripts/patch-ns-clone.py` to neutralise the terminal-sandbox probe's `clone(CLONE_NEW*)` (also offset-free)
4. Self-signs with `binary-sign-tool -selfSign 1` (HarmonyOS requires a signature on every ELF)
5. Runs a quota-free smoke test; rolls back automatically if it fails
6. Copies and signs a `bash` into `~/opt/bin/bash`
7. Generates the launcher `~/opt/bin/agy` and appends the PATH entry to `~/.zshrc` (skipped if already present)

Dependencies: `curl`, `tar`, `python3`, `binary-sign-tool` (the last two ship with HarmonyOS PC).
Both patchers are **pure Python** (no NDK needed) and locate their patch sites by string / instruction
pattern rather than fixed offsets.

### Upgrades: built-in smoke test and rollback

After installing, `install.sh` runs a **quota-free** smoke test
(`-p ping --model __ohos_smoke__` — an invalid model, so the session initializes but no request is sent):

| rc | Meaning | Action |
|---|---|---|
| 159 | SIGSYS — hit HarmonyOS' seccomp allowlist | auto-rollback to the previous build, exit 1 |
| 126 | unsigned / not executable | same |
| other | OK | keep the new build, refresh `agy.good` |

A broken release can never replace a working one in `~/opt/agy/agy`.

### About binary-sign-tool

HarmonyOS requires every ELF to be signed. `install.sh` looks for the signer in this order:

```
~/command-line-tools/sdk/default/openharmony/toolchains/lib/binary-sign-tool   ← preferred
~/opt/bin/binary-sign-tool
/data/service/hnp/hmos-clt.org/*/sdk/default/openharmony/toolchains/lib/binary-sign-tool
/data/service/hnp/bin/binary-sign-tool
```

**The 2026-11-26 OTA removed the tool from the last path.** The first two are therefore preferred now. You can also point at it explicitly:

```sh
BINARY_SIGN_TOOL=/path/to/binary-sign-tool bash scripts/install.sh --force
```

Note: the copy under `/data/service/hnp` only runs because that directory is trusted — copying it elsewhere fails with `Operation not permitted`. The `command-line-tools` build is properly signed and can live in `~/opt/bin`. Both produce byte-identical signatures.

`check-update.sh` exit codes: `0` up to date, `10` newer version available, `2` query failed — safe to run from cron.

> ⚠️ Do **not** upgrade with `agy update`: it installs the official **unpatched, unsigned** binary and the CLI will not start afterwards. Upgrade only through `install.sh --force`.

---

## Costs and limitations

| Item | Status |
|---|---|
| Sandbox isolation | **Unavailable.** HarmonyOS answers `clone(CLONE_NEW*)` with `SECCOMP_RET_KILL_PROCESS` — it kills the process instead of returning an error, so agy's fallback never runs. `patch-ns-clone.py` makes it receive ENOSYS, and agy then takes its "this host has no OS sandbox" path |
| Tool confirmation | **Fully auto-approved** (`--dangerously-skip-permissions`; same switch controls both, you cannot keep confirmations and drop the sandbox) |
| Auto-update | **Must stay off** (the launcher sets `AGY_CLI_DISABLE_AUTO_UPDATE=1`). The background updater ships an **unsigned, dynamically linked** binary: unsigned → `Permission denied` (126); dynamically linked → `ld-musl-aarch64.so.1` is unreachable inside the app sandbox, so `exec` fails with `No such file or directory` (127) |
| Platform detection | Not an issue. `agy` is a static Go binary; `GOOS=linux` is already correct |
| Network | Requires reachability of `*.googleapis.com`; occasional `EOF` on some networks, just retry |
| Architecture | aarch64 only (HarmonyOS PC / 2in1) |

---

## Layout

```
ohos-agy/
├── README.md                                  # Chinese (default)
├── README.en.md                               # this file
├── NOTICE.md                                  # third-party / trademark notices
├── docs/                                      # Chinese only
│   ├── port/                                  # how the port works (core)
│   │   ├── 01-kernel-too-old.md
│   │   ├── 02-seccomp-namespace.md
│   │   ├── 03-bash-exec-denied.md
│   │   └── 04-troubleshooting.md
│   ├── antigravity-harmonyos-feasibility.md   # feasibility study (App/IDE perspective)
│   ├── feasibility-summary.md                 # summary of the above
│   ├── evidence-antigravity-package.md        # evidence from the official package
│   ├── gate0-experiments.md                   # Gate 0 experiment list
│   ├── hmskills-findings.md                   # skill-format compatibility
│   └── agy-on-harmonyos.md                    # earlier approach: Linux host + SSH (historical)
├── scripts/
│   ├── install.sh
│   ├── check-update.sh
│   ├── verify.sh
│   ├── repatch.py            # locates patch points by string search: NOP the kernel-version check
│   ├── patch-ns-clone.py     # locates patch points by instruction pattern: neutralise clone(CLONE_NEW*)
│   └── probe_seccomp.py      # enumerates syscalls blocked by seccomp
├── templates/
│   ├── agy.launcher.sh
│   └── zshrc.snippet
└── assets/badges/                             # local SVG badges (no shields.io)
```

> Detailed docs are written in Chinese. If you need any of them in English, open an issue.

> The research cache (about 1.8 GB of official packages and extracted artifacts) is **not** committed. Reproduction steps are in the [evidence doc](docs/evidence-antigravity-package.md).

---

## Version compatibility

Both patchers locate their patch points by string / instruction pattern rather than fixed offsets, so new builds usually just work. Only combinations actually exercised are listed.

> From 1.5.30 agy probes OS terminal-sandbox availability **unconditionally at startup** (1.5.28 has no such path). On Linux that means unprivileged user namespaces → `clone(CLONE_NEWUSER|CLONE_NEWPID|CLONE_NEWNS|CLONE_NEWUTS|…)`, which HarmonyOS answers with `SECCOMP_RET_KILL_PROCESS` (rc=159; `--dangerously-skip-permissions` / `--sandbox=false` / `enableTerminalSandbox:false` all fail to prevent it). This is **not an upstream bug** — the call is perfectly legal on Linux; the policy here is simply narrower. `patch-ns-clone.py` absorbs it: it swaps that clone's syscall number for an unknown one so the kernel returns ENOSYS, and agy takes its own "Terminal sandbox unavailable" fallback branch.

| agy version | Auto-located patch | Chat / file I/O | Shell commands | HAP build |
|---|---|---|---|---|
| **1.6.4** | ✅ (Go func patches) | ✅ glibc mode (bundled glibc + ld.so shim) | ✅ | not re-tested |
| **1.6.1** | ✅ (10 sites) | ✅ native (installed) | not re-tested | not re-tested |
| **1.5.30** | ✅ (13 sites) | ✅ native | ✅ | not re-tested |
| **1.5.28** | ✅ (13 sites) | ✅ | ✅ | not re-tested |
| **1.5.18** | ✅ | ✅ | ✅ | not re-tested |
| **1.5.14** | ✅ | ✅ | ✅ | not re-tested (commands verified) |
| **1.5.13** | ✅ | ✅ | ✅ | ✅ `clean` 5.6s + `build` 18.1s |
| others | expected | — | — | — |

> ⚠️ **2026-12: upstream switched the Linux build to a dynamically linked glibc binary**
> (1.6.x, and the platform name changed from `linux_arm64_musl` to `linux_arm64`).
> That build needs `/lib/ld-linux-aarch64.so.1` plus `libc.so.6` and friends; HarmonyOS
> only ships the musl loader (`/lib/ld-musl-aarch64.so.1`), so plain `exec` fails with
> `required file not found` (rc=126/127).
>
> **`install.sh` now handles it**: on a dynamic build it switches to "glibc mode" —
> downloads the Debian arm64 `libc6`, extracts 7 libs, patches ld.so with an **mmap
> shim** (the sandbox rejects PROT_EXEC on file mappings, so "map file -> mprotect"
> becomes "anonymous map -> pread copy -> mprotect"; anonymous mprotect to R|X is
> allowed) and makes `rseq` fake-succeed in ld.so/libc. The launcher then runs
> `ld.so --library-path <glibc dir> agy` natively, no qemu involved.
> **The last static build is 1.6.1** (still uses the old static path).

Verified in detail (1.5.13 / nextPDF):

- Code reading: correctly identified Hvigor + ohpm, the Stage model, the `entry` module and `EntryAbility`
- Command execution: `git status`, `ls`, build scripts
- Full build: `CompileArkTS` 7.3s, 33 tasks with 32 executed → signed HAP produced

---

## FAQ

**Does it work on HarmonyOS phones / tablets?**
Untested. The sandbox restriction is the same as on PC, so it should in principle — but no device was tried. Don't treat it as a promise.

**Why must the sandbox be disabled?**
HarmonyOS answers `clone(CLONE_NEW*)` with `SECCOMP_RET_KILL_PROCESS` — it kills the process instead of returning an error code, so `agy`'s fallback logic never gets anything to react to. `patch-ns-clone.py` swaps that clone's syscall number for an unknown one so the kernel returns ENOSYS, and agy then takes its "this host has no OS sandbox" branch (it logs `Terminal sandbox unavailable` and keeps running).

**Can Google ban my account for this?**
No. You use your own account, Google's own endpoints and the official CLI. Behaviour is identical to an unpatched install; only the binary is patched.

**Will an upgrade break it?**
Yes. Upgrading requires re-patching and re-signing. `check-update.sh` tells you when a new build exists; upgrade with `install.sh --force`, never with `agy update`.

**How does it differ from the official CLI?**
No sandbox isolation, no tool-call confirmation, no auto-update. Functionality is otherwise the same.

**Why not fork and maintain it yourself?**
`agy` is a closed-source binary — there is no source to fork. Binary patching is the only option.

---

## Disclaimer

- `agy` is a **closed-source** Google binary (`github.com/google-antigravity/antigravity-cli` contains only a README and issue templates — no source, no LICENSE file).
- This project only performs **binary patching, self-signing and launcher setup**. It does not reimplement anything, does not alter functionality, and does not circumvent licensing.
- No Google binaries are distributed here; `install.sh` downloads them from Google's official release endpoint.
- Antigravity is a trademark of Google LLC. This project is not affiliated with Google; the name only identifies the ported target.
- Disabling the sandbox gives the agent full control over your filesystem. Evaluate the risk yourself; use it on your own machine only.
- Self-signing weakens system integrity guarantees; intended for development machines.

## License

Code and documentation: MIT, see [LICENSE](LICENSE) (© 2026 kehahn). Third-party and trademark notices: [NOTICE](NOTICE.md).
