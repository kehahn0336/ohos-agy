#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""按 Go 函数名打补丁：关掉终端沙箱探测 + 自更新。

思路来自 github.com/arch7th/hmos-agy 的 agy_loader.c（patch_go_functions）。
它是在 loader 里改内存，我们直接改文件（这样 ET_EXEC 与 PIE 都能用）。

改两个 Go 函数（Go ARM64 寄存器 ABI）：
  google3/devtools/ai/sandbox/exebox.Availability        -> return (false, "")
      → agy 直接认为终端沙箱不可用，不再发 clone(CLONE_NEW*)（否则鸿蒙 seccomp
        以 SECCOMP_RET_KILL_PROCESS 杀进程，rc=159）
  google3/third_party/jetski/cli/updater/updater.triggerUpdateShared -> return (1, nil)
      → 关掉自更新触发

定位方法（不写死地址）：
  - 扫 pcHeader 魔数 0xFFFFFFF1 找到 Go pclntab；
  - 取 text 基址：pcHeader.textStart 非 0 就用它；否则读 .go.module（moduledata）
    的 text 字段（偏移 0xb0）—— 静态链接时值就在文件里；PIE 时该字段是 0，
    到 .rela.dyn 里找 r_offset==moduledata+0xb0 的 R_AARCH64_RELATIVE，取 addend。
  - 遍历 functab：entryoff + text 基址 = 函数 vaddr → 转文件偏移 → 改 4 条指令。

用法：patch-go-func.py <in> <out>
退出码：0=已打  3=没找到目标函数（该版本可能改名/不需要）  1=出错
"""
import struct
import sys

# 目标函数 → 替换成的 4 条指令（Go ARM64 寄存器 ABI 返回值放 x0/x1/x2）
#   exebox.Availability: (found bool, reason string) -> (false, "")
#   updater.triggerUpdateShared: (status int, err error) -> (1, nil)
TARGETS = [
    ("google3/devtools/ai/sandbox/exebox.Availability",
     [0xAA1F03E0, 0xAA1F03E1, 0xAA1F03E2, 0xD65F03C0]),   # mov x0,xzr; mov x1,xzr; mov x2,xzr; ret
    ("google3/third_party/jetski/cli/updater/updater.triggerUpdateShared",
     [0xD2800020, 0xAA1F03E1, 0xAA1F03E2, 0xD65F03C0]),   # mov x0,#1; mov x1,xzr; mov x2,xzr; ret
]

PCHEADER_MAGIC = b"\xf1\xff\xff\xff\x00\x00\x04\x08"   # Go 1.20+ pclntab header
MODULEDATA_TEXT_OFF = 0xB0


def load_elf(d):
    if d[:4] != b"\x7fELF" or d[4] != 2 or d[5] != 1:
        raise ValueError("not a 64-bit LE ELF")
    e_type = struct.unpack_from("<H", d, 0x10)[0]
    e_machine = struct.unpack_from("<H", d, 0x12)[0]
    e_entry = struct.unpack_from("<Q", d, 0x18)[0]
    e_phoff = struct.unpack_from("<Q", d, 0x20)[0]
    e_shoff = struct.unpack_from("<Q", d, 0x28)[0]
    e_phentsize = struct.unpack_from("<H", d, 0x36)[0]
    e_phnum = struct.unpack_from("<H", d, 0x38)[0]
    e_shentsize = struct.unpack_from("<H", d, 0x3A)[0]
    e_shnum = struct.unpack_from("<H", d, 0x3C)[0]
    e_shstrndx = struct.unpack_from("<H", d, 0x3E)[0]

    phdrs = []
    for i in range(e_phnum):
        o = e_phoff + i * e_phentsize
        t, fl, off, va, pa, fsz, msz, al = struct.unpack_from("<IIQQQQQQ", d, o)
        phdrs.append(dict(type=t, flags=fl, off=off, vaddr=va, filesz=fsz, memsz=msz))

    shdrs = []
    for i in range(e_shnum):
        o = e_shoff + i * e_shentsize
        name, typ, flags, addr, off, size, link, info, align, entsize = \
            struct.unpack_from("<IIQQQQIIQQ", d, o)
        shdrs.append(dict(name=name, type=typ, flags=flags, addr=addr, off=off, size=size))

    names = b""
    if e_shstrndx < len(shdrs):
        s = shdrs[e_shstrndx]
        names = d[s["off"]:s["off"] + s["size"]]
    for s in shdrs:
        n = s["name"]
        e = names.find(b"\0", n)
        s["sname"] = names[n:e].decode("ascii", "replace") if e >= 0 else ""

    return dict(e_type=e_type, e_entry=e_entry, phdrs=phdrs, shdrs=shdrs)


def v2o(elf, va):
    """vaddr -> file offset（按 PT_LOAD）"""
    for p in elf["phdrs"]:
        if p["type"] == 1 and p["vaddr"] <= va < p["vaddr"] + p["filesz"]:
            return p["off"] + (va - p["vaddr"])
    return None


def find_pc_header(d):
    """返回 (file_off, nfunc, textStart, funcnameOffset, pclnOffset)"""
    i = 0
    while True:
        i = d.find(PCHEADER_MAGIC, i)
        if i < 0:
            return None
        if i + 72 <= len(d):
            nfunc, nfiles, textStart, fnoff, cuoff, ftoff, pctoff, pclnoff = \
                struct.unpack_from("<QQQQQQQQ", d, i + 8)
            if 1000 < nfunc < 5_000_000 and nfiles < 1_000_000 and fnoff < len(d):
                return i, nfunc, textStart, fnoff, pclnoff
        i += 1


def find_text_base(d, elf, pc_off, textStart):
    if textStart:
        return textStart
    mod = next((s for s in elf["shdrs"] if s["sname"] == ".go.module"), None)
    if mod is None:
        return None
    mod_va = mod["addr"]
    o = v2o(elf, mod_va + MODULEDATA_TEXT_OFF)
    if o is None:
        return None
    v = struct.unpack_from("<Q", d, o)[0]
    if v:
        return v
    # PIE：字段是 0，到 .rela.dyn 里找该地址的 R_AARCH64_RELATIVE，取 addend
    target = mod_va + MODULEDATA_TEXT_OFF
    for s in elf["shdrs"]:
        if s["type"] != 4:          # SHT_RELA
            continue
        n = s["size"] // 24
        for k in range(n):
            o2 = s["off"] + k * 24
            r_off = struct.unpack_from("<Q", d, o2)[0]
            if r_off == target:
                return struct.unpack_from("<q", d, o2 + 16)[0]
    return None


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 1
    src, dst = sys.argv[1], sys.argv[2]
    d = bytearray(open(src, "rb").read())
    try:
        elf = load_elf(d)
    except ValueError as e:
        print("不是 ELF：%s" % e, file=sys.stderr)
        return 1

    ph = find_pc_header(d)
    if ph is None:
        print("没找到 Go pclntab（pcHeader magic 0xFFFFFFF1）", file=sys.stderr)
        open(dst, "wb").write(d)
        return 3
    pc_off, nfunc, textStart, fnoff, pclnoff = ph
    base = find_text_base(d, elf, pc_off, textStart)
    if base is None:
        print("解析不到 Go text 基址（textStart=0 且 .go.module 不可用）", file=sys.stderr)
        open(dst, "wb").write(d)
        return 3
    print("pcHeader@file 0x%x  nfunc=%d  textBase=0x%x" % (pc_off, nfunc, base))

    names_off = pc_off + fnoff
    funcs = pc_off + pclnoff

    remain = {t[0]: t for t in TARGETS}
    done = []
    for k in range(nfunc):
        eo, fo = struct.unpack_from("<II", d, funcs + k * 8)
        no = struct.unpack_from("<i", d, funcs + fo + 4)[0]
        if no < 0:
            continue
        p = names_off + no
        if p >= len(d):
            continue
        e = d.find(b"\0", p)
        if e < 0:
            continue
        nm = bytes(d[p:e]).decode("utf-8", "replace")
        if nm in remain:
            tname, insns = remain[nm]
            va = base + eo
            off = v2o(elf, va)
            if off is None:
                print("  %s: vaddr %#x 不在任何 PT_LOAD 里" % (tname, va), file=sys.stderr)
                continue
            for i, w in enumerate(insns):
                struct.pack_into("<I", d, off + i * 4, w)
            done.append(tname)
            print("  已改 %-64s va=0x%x" % (tname, va))
            del remain[nm]
            if not remain:
                break

    open(dst, "wb").write(d)
    if not done:
        print("没找到目标 Go 函数（可能改名了）")
        return 3
    if remain:
        print("警告：还有 %d 个目标函数没找到：%s" % (len(remain), ", ".join(remain)))
        return 0
    print("已按 Go 函数名打补丁：%d 个" % len(done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
