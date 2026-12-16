#!/usr/bin/env python3
"""M-577: read-only check of a polaris boot image before rebooting into it.

Usage: [WANT_RELEASE=<uname -r>] [WANT_CMDLINE="arg ..."] [NO_CMDLINE="arg ..."]
       check-bootimg.py <boot.img or boot partition> [<expected dtb>]

Runs on the phone (python3 only, no dtc/fdtget there) or on a PC. Opens the
input read-only. Exit code 0 only if every check passes; any read or parse
error counts as a failed check.

Checks:
- Android boot image header v0, image id (SHA1) matches the payload.
- kernel = Image.gz + exactly one appended DTB.
- DTB /soc@0/usb@a6f8800/usb@a600000 dr_mode == "host".
- cmdline has pmos_boot_uuid / pmos_root_uuid of node4's install.
- (M-905) with $WANT_RELEASE: the kernel in the image is that release
  (its "Linux version <release> " banner), e.g.
  WANT_RELEASE=7.1.0-rc1-sdm845-r110 before rebooting into r110.
- (M-905) cmdline has every argument listed in $WANT_CMDLINE and none of
  those in $NO_CMDLINE, e.g. WANT_CMDLINE="irqchip.gicv3_pseudo_nmi=1".
- With <expected dtb>: the appended DTB is byte-identical to it
  (e.g. /boot/dtbs/qcom/sdm845-xiaomi-polaris.dtb or polaris.dtb from CI).
Prints sha256 of the image part (header .. end of payload), which is what a
boot partition read-back has to match.
"""
import hashlib
import os
import struct
import sys
import zlib

NODE = "/soc@0/usb@a6f8800/usb@a600000"
UUIDS = ("pmos_boot_uuid=dba41fd2-0f63-4be7-a55d-1c57d54d4f8f",
         "pmos_root_uuid=1352feea-1afe-4eb6-a25c-5b65d06ffd8f")


def pad(n, page):
    return (page - n % page) % page


def fdt_prop(dtb, path, name):
    """Return the raw value of property <name> in node <path>, or None."""
    magic, total, off_struct, off_strings = struct.unpack_from(">4I", dtb, 0)
    assert magic == 0xD00DFEED and total == len(dtb), "bad FDT header"
    want = [p for p in path.split("/") if p]
    stack, pos = [], off_struct
    while True:
        tag = struct.unpack_from(">I", dtb, pos)[0]
        pos += 4
        if tag == 1:  # BEGIN_NODE
            end = dtb.index(b"\0", pos)
            stack.append(dtb[pos:end].decode())
            pos = (end + 4) & ~3
        elif tag == 2:  # END_NODE
            stack.pop()
        elif tag == 3:  # PROP
            ln, nameoff = struct.unpack_from(">II", dtb, pos)
            pos += 8
            val = dtb[pos:pos + ln]
            pos = (pos + ln + 3) & ~3
            pname = dtb[off_strings + nameoff:dtb.index(b"\0", off_strings + nameoff)].decode()
            if stack[1:] == want and pname == name:
                return val
        elif tag == 4:  # NOP
            continue
        elif tag == 9:  # END
            return None
        else:
            raise ValueError(f"bad FDT tag {tag}")


def main():
    src = sys.argv[1]
    with open(src, "rb") as f:
        head = f.read(4096)
        assert head[:8] == b"ANDROID!", "not an Android boot image"
        ks, ka, rs, ra, ss, sa, ta, ps, hv = struct.unpack_from("<9I", head, 8)
        assert hv == 0, f"header version {hv}, expected 0"
        f.seek(0)
        end = ps + ks + pad(ks, ps) + rs + pad(rs, ps) + ss + pad(ss, ps)
        data = f.read(end)
    assert len(data) == end, "image shorter than its header says"
    off_k, off_r = ps, ps + ks + pad(ks, ps)
    off_s = off_r + rs + pad(rs, ps)
    kernel, ramdisk, second = data[off_k:off_k + ks], data[off_r:off_r + rs], data[off_s:off_s + ss]
    sha = hashlib.sha1()
    for blob in (kernel, ramdisk, second):
        sha.update(blob)
        sha.update(struct.pack("I", len(blob)))
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        print(("ok      " if cond else "FAILED  ") + name + (f" ({detail})" if detail else ""))
        ok = ok and cond

    check("image id", sha.digest().ljust(32, b"\0") == data[576:608])
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    image = d.decompress(kernel)
    dtb = d.unused_data
    check("Image.gz complete", d.eof)
    rel = os.environ.get("WANT_RELEASE", "")
    if rel:
        check(f"kernel release {rel}", b"Linux version " + rel.encode() + b" " in image)
    single = dtb[:4] == b"\xd0\x0d\xfe\xed" and struct.unpack(">I", dtb[4:8])[0] == len(dtb)
    check("exactly one appended DTB", single)
    if single:
        val = fdt_prop(dtb, NODE, "dr_mode")
        mode = val.rstrip(b"\0").decode() if val is not None else "<none>"
        check(f"{NODE} dr_mode = host", mode == "host", mode)
        print(f"dtb sha256 {hashlib.sha256(dtb).hexdigest()}")
        if len(sys.argv) > 2:
            with open(sys.argv[2], "rb") as f:
                check(f"dtb identical to {sys.argv[2]}", f.read() == dtb)
    cmdline = data[64:64 + 512].rstrip(b"\0").decode(errors="replace")
    for u in UUIDS:
        check(f"cmdline {u}", u in cmdline.split())
    for a in os.environ.get("WANT_CMDLINE", "").split():
        check(f"cmdline {a}", a in cmdline.split())
    for a in os.environ.get("NO_CMDLINE", "").split():
        check(f"cmdline without {a}", a not in cmdline.split())
    print(f"image size {end}")
    print(f"image sha256 {hashlib.sha256(data).hexdigest()}")
    print("RESULT " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # any read/parse problem is a failed check
        print(f"FAILED  {type(e).__name__}: {e}")
        print("RESULT FAIL")
        sys.exit(2)
