#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""从 Debian bookworm 的 libc6 (arm64) .deb 里解出 agy 1.6.4 需要的 glibc 运行时。

用法：fetch-glibc.py <libc6.deb> <outdir>
退出码：0 成功  1 校验失败/解包失败

只取 7 个文件（平铺到 outdir）：
  ld-linux-aarch64.so.1  libc.so.6  libm.so.6  libpthread.so.0
  libdl.so.2  librt.so.1  libresolv.so.2
"""
import hashlib
import io
import os
import sys
import tarfile

# libc6_2.36-9+deb12u14_arm64.deb
EXPECT_SHA256 = "01f4330719fd4f65580e16ea5a0527f372fca750e8f588d26deaf09f2d3b1cf4"

WANT = {
    "ld-linux-aarch64.so.1",
    "libc.so.6", "libm.so.6", "libpthread.so.0",
    "libdl.so.2", "librt.so.1", "libresolv.so.2",
}


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 1
    deb, outdir = sys.argv[1], sys.argv[2]

    h = hashlib.sha256()
    with open(deb, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    if h.hexdigest() != EXPECT_SHA256:
        print("libc6.deb sha256 不符：%s" % h.hexdigest(), file=sys.stderr)
        return 1

    data = open(deb, "rb").read()
    if data[:8] != b"!<arch>\n":
        print("不是 ar 归档", file=sys.stderr)
        return 1
    pos = 8
    body = None
    while pos + 60 <= len(data):
        hdr = data[pos:pos + 60]
        name = hdr[:16].decode("ascii", "replace").strip().rstrip("/")
        size = int(hdr[48:58].decode("ascii").strip())
        pos += 60
        chunk = data[pos:pos + size]
        pos += size + (size & 1)
        if name.startswith("data.tar"):
            body = chunk
            break
    if body is None:
        print("deb 里找不到 data.tar.*", file=sys.stderr)
        return 1

    os.makedirs(outdir, exist_ok=True)
    tf = tarfile.open(fileobj=io.BytesIO(body), mode="r:*")
    got = set()
    for m in tf.getmembers():
        base = os.path.basename(m.name)
        if base in WANT and m.isfile():
            with open(os.path.join(outdir, base), "wb") as f:
                f.write(tf.extractfile(m).read())
            got.add(base)
    missing = WANT - got
    if missing:
        print("deb 里缺：%s" % ", ".join(sorted(missing)), file=sys.stderr)
        return 1
    print("glibc -> %s  (%s)" % (outdir, ", ".join(sorted(got))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
