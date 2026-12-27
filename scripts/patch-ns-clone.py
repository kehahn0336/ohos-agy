#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""中和 agy 的「终端沙箱可用性探测」里的命名空间 clone。

背景
----
agy >= 1.5.30 在启动（静默登录之后）会**无条件**探测 OS 终端沙箱是否可用。
Linux 上靠 unprivileged user namespace，于是发：

    clone(CLONE_PIDFD | CLONE_NEWNS | CLONE_NEWUTS | CLONE_NEWUSER
          | CLONE_NEWPID | CLONE_CLEAR_SIGHAND | 0x11, NULL, <ptid>, ...)

鸿蒙应用沙箱的 seccomp 策略对「创建 namespace」返回 SECCOMP_RET_KILL_PROCESS，
内核**直接杀进程**（rc=159 / Signal 31），不投递信号处理器 —— agy 自带的降级分支
（`Terminal sandbox unavailable: ...`）根本没机会跑。

1.5.28 没有这条探测路径，所以原生能跑；1.5.30 起 `--dangerously-skip-permissions`、
`--sandbox=false`、`enableTerminalSandbox:false` 都拦不住它（探测无条件执行）。

做法
----
不改 agy 的判断逻辑，只让那次 clone 拿不到 KILL：把 clone 的 syscall 号从 220
改成未知号 1000，内核返回 -ENOSYS。agy 收到 ENOSYS 后走它本来就有的降级路径
（打日志、继续以无沙箱方式运行），行为等价于「这台机器没有 OS 沙箱」。

实现：在 ELF 的可执行段里找三类 `svc #0` 站点
  a) Go 通用 syscall 包装：前 12 条指令内有 `ldr x8, [sp, #8]`
  b) 直接装填 clone 号：前 12 条指令内有 `movz x8/w8, #220`
  c) glibc `syscall()` 包装：前 12 条指令内有 `ubfx x8, x0, #0, #32`
把站点的 `svc #0` 换成 `b <trampoline>`，trampoline 在运行时按 flags 决定是否中和：

    cmp  x8, #220                  ; 不是 clone 就原样放行
    b.ne 2f
    movz x9, #0
    movk x9, #0x3402, lsl #16      ; NEWNS|NEWUTS|NEWUSER|NEWPID
    tst  x0, x9                    ; x0 = clone flags
    b.ne 1f
2:  svc  #0
    b    3f
1:  mov  x8, #1000                 ; 未知号 -> 内核返回 ENOSYS，不触发 seccomp KILL
    svc  #0
3:  movz x16, #<ret>              ; 跳回站点之后一条
    movk x16, ...
    movk x16, ...
    br   x16

trampoline 放在 `__libc_freeres_fn` 之类的冷段（只给 valgrind 用，运行时不会执行）。
它**不碰栈、不改 x0-x8**，只用 x9 / x16 两个 scratch 寄存器，对 Go 与 glibc 调用方都安全。
站点被误判也没关系 —— trampoline 会在运行时重新校验 x8。

注意：执行段是 R+E **不可写**，所以 trampoline 里不能用固定 scratch buffer。

用法：patch-ns-clone.py <in> <out>
退出码：0=已打补丁  3=没找到站点（该版本可能不需要）  1=出错
"""
import struct
import sys

SVC = 0xD4000001
LDR_X8_SP8 = 0xF94007E8            # ldr  x8, [sp, #8]        Go syscall.Syscall / Syscall6
MOVZ_X8_CLONE = 0xD2801B88         # movz x8, #220
MOVZ_W8_CLONE = 0x52801B88         # movz w8, #220
UBFX_X8_X0 = 0xD3407C08            # ubfx x8, x0, #0, #32     glibc syscall()
NOP = 0xD503201F

NR_CLONE = 220
NR_BOGUS = 1000
NS_MASK = 0x34020000               # CLONE_NEWNS|CLONE_NEWUTS|CLONE_NEWUSER|CLONE_NEWPID
MARKER = b"OHOS-AGY-NS-CLONE-NEUTRAL\x00"

TRAMP_LEN = 44
TRAMP_HEAD = [
    0xF103711F,                    # cmp  x8, #220
    0x540000A1,                    # b.ne 2f            (+20)
    0xD2800009,                    # movz x9, #0
    0xF2A68049,                    # movk x9, #0x3402, lsl #16
    0xEA09001F,                    # tst  x0, x9
    0x54000061,                    # b.ne 1f            (+12)
    0xD4000001,                    # 2: svc #0
    0x14000003,                    # b    3f            (+12)
    0xD2807D08,                    # 1: mov  x8, #1000
    0xD4000001,                    # svc  #0
]
# 第 11 个字（+40）是回跳指令：b <site+4>（相对，PIE 安全）


def load_sections(buf):
    shoff = struct.unpack_from("<Q", buf, 0x28)[0]
    shentsize = struct.unpack_from("<H", buf, 0x3A)[0]
    shnum = struct.unpack_from("<H", buf, 0x3C)[0]
    shstrndx = struct.unpack_from("<H", buf, 0x3E)[0]
    raw = []
    for i in range(shnum):
        name, typ, flags, addr, off, size, link, info, align, entsize = \
            struct.unpack_from("<IIQQQQIIQQ", buf, shoff + i * shentsize)
        raw.append(dict(name=name, typ=typ, flags=flags, addr=addr, off=off, size=size))
    if shstrndx < shnum:
        stroff = raw[shstrndx]["off"]
        for s in raw:
            end = buf.index(b"\0", stroff + s["name"])
            s["sname"] = buf[stroff + s["name"]:end].decode("ascii", "replace")
    else:
        for s in raw:
            s["sname"] = ""
    return raw


def exec_sections(secs):
    """SHT_PROGBITS(1) + SHF_EXECINSTR(4)"""
    return [s for s in secs if s["typ"] == 1 and (s["flags"] & 4) and s["size"] >= 16]


def find_sites(buf, secs, skip_lo, skip_hi):
    """返回 [(vaddr, file_off, kind)]，已排除落在冷段区间内的站点。"""
    out = []
    for s in exec_sections(secs):
        blob = bytes(buf[s["off"]:s["off"] + s["size"]])
        n = len(blob) // 4
        if n < 16:
            continue
        words = struct.unpack("<%dI" % n, blob[:n * 4])
        for i, w in enumerate(words):
            if w != SVC:
                continue
            foff = s["off"] + i * 4
            if skip_lo <= foff < skip_hi:
                continue
            kind = None
            for k in range(1, 13):
                j = i - k
                if j < 0:
                    break
                v = words[j]
                if v == LDR_X8_SP8:
                    kind = "go-syscall"
                    break
                if v in (MOVZ_X8_CLONE, MOVZ_W8_CLONE):
                    kind = "clone-direct"
                    break
                if v == UBFX_X8_X0:
                    kind = "glibc-syscall"
                    break
            if kind:
                out.append((s["addr"] + i * 4, foff, kind))
    return sorted(set(out))


def pick_cave(buf, secs, need):
    """挑一块可执行、运行时不会被执行的空地放 trampoline。"""
    for pref in ("__libc_freeres_fn", "__libc_thread_freeres_fn"):
        for s in secs:
            if s["sname"] == pref and s["typ"] == 1 and (s["flags"] & 4) and s["size"] >= need:
                return s["off"], s["addr"], s["size"], pref
    # 兜底：可执行段里找一段全 nop / 全 0 的填充
    for s in exec_sections(secs):
        blob = bytes(buf[s["off"]:s["off"] + s["size"]])
        run = 0
        start = None
        for i in range(0, len(blob) - 3, 4):
            v = struct.unpack_from("<I", blob, i)[0]
            if v in (NOP, 0):
                if run == 0:
                    start = i
                run += 4
                if run >= need:
                    return s["off"] + start, s["addr"] + start, run, s["sname"] + " (padding)"
            else:
                run = 0
                start = None
    return None


def mov_imm64(rd, val):
    return [0xD2800000 | ((val & 0xFFFF) << 5) | rd,
            0xF2A00000 | (((val >> 16) & 0xFFFF) << 5) | rd,
            0xF2C00000 | (((val >> 32) & 0xFFFF) << 5) | rd]


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 1
    src, dst = sys.argv[1], sys.argv[2]
    buf = bytearray(open(src, "rb").read())

    if buf[:4] != b"\x7fELF":
        print("不是 ELF：%s" % src, file=sys.stderr)
        return 1
    if MARKER in buf:
        print("已打过补丁（找到 marker），原样复制 -> %s" % dst)
        open(dst, "wb").write(buf)
        return 0

    secs = load_sections(buf)
    sites = find_sites(buf, secs, 0, 0)
    if not sites:
        print("没找到可中和的 clone 站点（该版本可能不需要）")
        open(dst, "wb").write(buf)
        return 3

    need = len(sites) * TRAMP_LEN + len(MARKER)
    cave = pick_cave(buf, secs, need)
    if cave is None:
        # 放不下就退一步：只打能放下的数量
        for s in secs:
            if s["sname"] == "__libc_freeres_fn" and s["typ"] == 1 and (s["flags"] & 4):
                cap = (s["size"] - len(MARKER)) // TRAMP_LEN
                if cap > 0:
                    sites = sites[:cap]
                    need = len(sites) * TRAMP_LEN + len(MARKER)
                    cave = pick_cave(buf, secs, need)
                    print("警告：冷段放不下全部站点，只打前 %d 个" % len(sites),
                          file=sys.stderr)
                break
    if cave is None:
        print("找不到可用的冷段放 trampoline（需要 %d 字节）" % need, file=sys.stderr)
        open(dst, "wb").write(buf)
        return 3

    cave_off, cave_va, cave_size, cave_name = cave
    print("冷段：%s  file=0x%x va=0x%x size=%d" % (cave_name, cave_off, cave_va, cave_size))

    patched = 0
    for i, (sv, soff, kind) in enumerate(sites):
        t_off = cave_off + i * TRAMP_LEN
        t_va = cave_va + i * TRAMP_LEN
        delta = t_va - sv
        if not (-0x8000000 <= delta < 0x8000000):
            print("  跳过 vaddr=0x%x（b 跳不到冷段，超 ±128MB）" % sv, file=sys.stderr)
            continue
        back = (sv + 4) - (t_va + 40)
        assert -0x8000000 <= back < 0x8000000, "b 回跳越界 %s" % hex(sv)
        words = TRAMP_HEAD + [0x14000000 | ((back >> 2) & 0x3FFFFFF)]
        assert len(words) * 4 == TRAMP_LEN
        buf[t_off:t_off + TRAMP_LEN] = b"".join(struct.pack("<I", w) for w in words)
        buf[soff:soff + 4] = struct.pack("<I", 0x14000000 | ((delta >> 2) & 0x3FFFFFF))
        print("  %-14s vaddr=0x%-10x file=0x%-9x -> tramp 0x%x" % (kind, sv, soff, t_va))
        patched += 1

    if patched == 0:
        print("一个站点都没打上", file=sys.stderr)
        open(dst, "wb").write(buf)
        return 3

    m_off = cave_off + len(sites) * TRAMP_LEN
    buf[m_off:m_off + len(MARKER)] = MARKER
    open(dst, "wb").write(buf)
    print("已中和 %d/%d 个站点 -> %s" % (patched, len(sites), dst))
    return 0


if __name__ == "__main__":
    sys.exit(main())
