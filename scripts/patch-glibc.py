#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""给 glibc (Debian arm64) 的 ld.so / libc.so.6 打「鸿蒙适配」补丁。

背景（2026-12，agy 1.6.4 起 Linux 构建改成动态链接 glibc）：
  鸿蒙应用沙箱不允许对「文件映射」做 PROT_EXEC 相关的操作：
    - mmap(file, PROT_EXEC, len>=256MB) -> EACCES
    - mprotect(file-backed -> X)        -> EPERM
    - MAP_FIXED 覆盖已有映射为 file X   -> EACCES
    - mprotect(anon -> X)               -> 允许
  glibc ld.so 加载程序/库时必然踩中上面几条 → 起不来。

本脚本做两件事：
  1) 把 ld.so 里唯一的 mmap 包装函数入口改成跳板（shim）：
       遇到「file + PROT_EXEC」就改走
           mmap(anon RW, 同地址/同长度) -> pread64 拷内容 -> mprotect(最终 prot)
       （匿名内存 mprotect 到 R|X 是被允许的）
     其它 mmap 原样放行。shim 拆成 5 段塞进 ld.so .text 里的 nop 填充。
  2) rseq(293) 在鸿蒙 seccomp 黑名单里（SECCOMP_RET_TRAP → SIGSYS 杀进程），
     glibc 非 ENOSYS 的 rseq 失败还会 __libc_fatal("rseq registration failed")。
     把 ld.so 与 libc 里各一处 `mov x8,#293; svc` 改成 `mov w0,#0`（假成功）。

用法：patch-glibc.py <ld.so> <libc.so.6> <out_ld.so> <out_libc.so.6>
退出码：0 成功  1 失败
"""
import base64
import struct
import sys

SVC = 0xD4000001
NOP = 0xD503201F
RET = 0xD65F03C0
MOVZ_X8_222 = 0xD2801BC8      # movz x8, #222  (mmap)
MOVZ_W8_222 = 0x52801BC8
MOVZ_X8_293 = 0xD28024A8      # movz x8, #293  (rseq)
MOVZ_W8_293 = 0x528024A8
MOV_W0_0 = 0x52800000         # mov w0, #0

# 240 字节的 shim（由 shim4.S 汇编而来，见 scripts/patch-glibc.shim.S）
SHIM_B64 = (
    "vyxA8iEEAFRfAH7ywAMAVH8Ae/KBAwBUnwAA8UsDAFT9e7up4AcBqeIPAqnkFwOp81MEqQEAABTgC0D54Q9A+WIAgNLjF0D5YwB8kkYEgFJjAAaqBACAkgUAgNIAAAAAHwRAsegDAFTzAwCq9BtA+QEAABTlH0D54QMAquIPQPkDAAAUAAAAAAAAAABiAQC04AMUquMDBapoCIDSAQAA1B8AAPGtAABUIQAAi0IAAMulAACL9v//F+ADE6oBAAAU4Q9A+eITQPlIHIDSAQAA1OADE6rzU0Sp/XvFqMADX9YAAICS81NEqf17xajAA1/W"
)
SHIM = base64.b64decode(SHIM_B64)
assert len(SHIM) == 240

# shim 的 5 个块（旧偏移区间）及各自需要的最小字节数
BLOCKS = [(0x0, 0x38), (0x38, 0x74), (0x74, 0x8C), (0x8C, 0xC0), (0xC0, 0xF0)]
CHUNK_SIZE = [b - a for a, b in BLOCKS]

# shim 里 3 个占位分支的旧偏移（需要按新地址重填）
P_BLBODY = 0x5C   # bl  <orig mmap body>
P_BBODY = 0x84    # b   <orig mmap body> (passthru)
P_ERR = 0x88      # b   <orig mmap error path>


def elfsections(d):
    e_shoff = struct.unpack_from("<Q", d, 0x28)[0]
    e_shentsize = struct.unpack_from("<H", d, 0x3A)[0]
    e_shnum = struct.unpack_from("<H", d, 0x3C)[0]
    e_shstrndx = struct.unpack_from("<H", d, 0x3E)[0]
    secs = []
    for i in range(e_shnum):
        o = e_shoff + i * e_shentsize
        secs.append(struct.unpack_from("<IIQQQQIIQQ", d, o))
    shstr = secs[e_shstrndx]
    names = d[shstr[4]:shstr[4] + shstr[5]]
    out = []
    for s in secs:
        n = s[0]
        e = names.find(b"\0", n)
        out.append(dict(name=names[n:e].decode("ascii", "replace"), typ=s[1], flags=s[2],
                        addr=s[3], off=s[4], size=s[5], entsize=s[9]))
    return out


def find_text(secs):
    for s in secs:
        if s["name"] == ".text" and s["typ"] == 1 and (s["flags"] & 4) and s["size"] > 0x1000:
            return s
    raise SystemExit("找不到 .text 节")


def find_mmap_wrapper(d, text):
    """找 ld.so 里的 mmap 包装函数：返回 (entry_va, body_va, err_va)"""
    n = text["size"] // 4
    w = struct.unpack_from("<%dI" % n, d, text["off"])
    for i, x in enumerate(w):
        if x != SVC:
            continue
        ok = False
        for k in range(1, 9):
            if i - k < 0:
                break
            if w[i - k] in (MOVZ_X8_222, MOVZ_W8_222):
                ok = True
                break
        if ok:
            # 往回找函数边界：遇到 ret 或无条件 b
            k = i
            while k > 0 and w[k - 1] != RET and (w[k - 1] & 0xFC000000) != 0x14000000:
                k -= 1
            while k < i and w[k] == NOP:
                k += 1
            entry = k
            # body = entry 之后第一个条件分支的下一条；err = 该分支目标
            for j in range(entry, i):
                if (w[j] & 0xFF000010) == 0x54000000:
                    imm19 = (w[j] >> 5) & 0x7FFFF
                    if imm19 & (1 << 18):
                        imm19 -= 1 << 19
                    err_va = text["addr"] + j * 4 + imm19 * 4
                    body_va = text["addr"] + (j + 1) * 4
                    return text["addr"] + entry * 4, body_va, err_va, i
            return text["addr"] + entry * 4, None, None, i
    raise SystemExit("ld.so 里找不到 mmap 包装")


def find_caves(d, text, sizes):
    """在 .text 里找 nop 填充，返回满足 sizes 的 (file_off, vaddr) 列表"""
    n = text["size"] // 4
    w = struct.unpack_from("<%dI" % n, d, text["off"])
    runs = []
    i = 0
    while i < n:
        if w[i] == NOP:
            j = i
            while j < n and w[j] == NOP:
                j += 1
            runs.append((text["off"] + i * 4, (j - i) * 4))
            i = j
        else:
            i += 1
    runs.sort(key=lambda r: -r[1])
    used = [False] * len(runs)
    out = []
    for need in sizes:
        got = None
        for idx, (off, ln) in enumerate(runs):
            if not used[idx] and ln >= need:
                used[idx] = True
                got = off
                break
        if got is None:
            raise SystemExit("ld.so 里找不到 %d 字节的 nop 填充" % need)
        out.append(got)
    return out


def enc_b(src, dst):
    return 0x14000000 | ((dst - src) >> 2 & 0x3FFFFFF)


def enc_bl(src, dst):
    return 0x94000000 | ((dst - src) >> 2 & 0x3FFFFFF)


def sext(v, bits):
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def patch_ld(d):
    secs = elfsections(d)
    text = find_text(secs)
    entry_va, body_va, err_va, svc_idx = find_mmap_wrapper(d, text)
    if body_va is None:
        raise SystemExit("找不到 mmap 包装的函数体/错误分支")

    caves_off = find_caves(d, text, CHUNK_SIZE)
    # 文件偏移 -> vaddr
    caves_va = [text["addr"] + (o - text["off"]) for o in caves_off]

    words = list(struct.unpack("<60I", SHIM))

    def new_addr(old):
        for bi, (a, e) in enumerate(BLOCKS):
            if a <= old < e:
                return caves_va[bi] + (old - a)
        raise KeyError(old)

    # 重定位 shim 内部的相对跳转
    for i, w in enumerate(words):
        old_pc = i * 4
        if (w & 0xFC000000) in (0x14000000, 0x94000000):
            imm = sext(w & 0x3FFFFFF, 26) * 4
            tgt = old_pc + imm
            if 0 <= tgt < 0xF0:
                words[i] = (w & 0xFC000000) | (((new_addr(tgt) - new_addr(old_pc)) >> 2) & 0x3FFFFFF)
        elif (w & 0xFF000010) == 0x54000000:
            imm = sext((w >> 5) & 0x7FFFF, 19) * 4
            tgt = old_pc + imm
            if 0 <= tgt < 0xF0:
                words[i] = (w & ~(((1 << 19) - 1) << 5)) | ((((new_addr(tgt) - new_addr(old_pc)) >> 2) & 0x7FFFF) << 5)

    # 写 5 个块
    for bi, (a, e) in enumerate(BLOCKS):
        o = caves_off[bi]
        for i in range((e - a) // 4):
            struct.pack_into("<I", d, o + i * 4, words[(a // 4) + i])

    # 补 3 个占位分支 + 入口跳转
    def put(va, word):
        off = text["off"] + (va - text["addr"])
        struct.pack_into("<I", d, off, word)

    pb = new_addr(P_BLBODY)
    bb = new_addr(P_BBODY)
    er = new_addr(P_ERR)
    put(pb, enc_bl(pb, body_va))
    put(bb, enc_b(bb, body_va))
    put(er, enc_b(er, err_va))
    put(entry_va, enc_b(entry_va, caves_va[0]))
    print("ld.so: mmap wrapper 0x%x -> shim 0x%x..（5 段 nop 填充）" %
          (entry_va, caves_va[0]))
    return d


def patch_rseq(d, label):
    """把 ld.so/libc 里 rseq 的 svc 改成 mov w0,#0"""
    secs = elfsections(d)
    text = find_text(secs)
    n = text["size"] // 4
    w = struct.unpack_from("<%dI" % n, d, text["off"])
    hits = 0
    for i, x in enumerate(w):
        if x != SVC:
            continue
        for k in range(1, 9):
            if i - k < 0:
                break
            if w[i - k] in (MOVZ_X8_293, MOVZ_W8_293):
                struct.pack_into("<I", d, text["off"] + i * 4, MOV_W0_0)
                hits += 1
                break
    print("%s: rseq -> mov w0,#0  (%d 处)" % (label, hits))
    return hits


def main():
    if len(sys.argv) != 5:
        print(__doc__)
        return 1
    ld_in, libc_in, ld_out, libc_out = sys.argv[1:5]

    d = bytearray(open(ld_in, "rb").read())
    d = patch_ld(d)
    patch_rseq(d, "ld.so")
    open(ld_out, "wb").write(d)

    c = bytearray(open(libc_in, "rb").read())
    patch_rseq(c, "libc.so.6")
    open(libc_out, "wb").write(c)
    print("wrote", ld_out, libc_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
