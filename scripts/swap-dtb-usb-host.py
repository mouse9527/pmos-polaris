#!/usr/bin/env python3
"""M-560 pilot: make a boot.img whose only change is dwc3 dr_mode = "host".

Usage: swap-dtb-usb-host.py <in boot.img> <out boot.img> <work dir>

Takes an existing pmOS xiaomi-polaris boot.img (Android boot image header v0,
kernel = Image.gz with one appended DTB), sets
/soc@0/usb@a6f8800/usb@a600000 dr_mode to "host" with fdtput, and repacks.
The kernel (Image.gz) and the initramfs stay byte-identical, so the result
matches the kernel modules already installed on the phone. This is the same
change as kernel/0002-arm64-dts-polaris-usb-host-mode.patch, without
rebuilding the kernel (a rebuilt kernel may not load the installed modules
because of DEBUG_INFO_BTF_MODULES).

Needs python3, dtc, fdtput, fdtget (Debian/Ubuntu: device-tree-compiler).
The output is for `fastboot boot` only; it disables USB gadget networking.
"""
import difflib
import hashlib
import struct
import subprocess
import sys
import zlib
from pathlib import Path

NODE = "/soc@0/usb@a6f8800/usb@a600000"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"


def pad(n, page):
    return (page - n % page) % page


def parse(data):
    assert data[:8] == b"ANDROID!", "not an Android boot image"
    ks, ka, rs, ra, ss, sa, ta, ps, hv = struct.unpack_from("<9I", data, 8)
    assert hv == 0, f"header version {hv}, expected 0"
    off_k = ps
    off_r = off_k + ks + pad(ks, ps)
    off_s = off_r + rs + pad(rs, ps)
    end = off_s + ss + pad(ss, ps)
    return {
        "kernel_size": ks, "ramdisk_size": rs, "second_size": ss, "page": ps,
        "kernel": data[off_k:off_k + ks],
        "ramdisk": data[off_r:off_r + rs],
        "second": data[off_s:off_s + ss],
        "end": end,
        "id": data[576:576 + 32],
        "header": data[:ps],
    }


def image_id(kernel, ramdisk, second):
    # same as mkbootimg for header v0
    sha = hashlib.sha1()
    for blob in (kernel, ramdisk, second):
        sha.update(blob)
        sha.update(struct.pack("I", len(blob)))
    return sha.digest().ljust(32, b"\0")


def split_kernel(kernel):
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    d.decompress(kernel)
    assert d.eof, "kernel is not a complete gzip stream"
    dtb = d.unused_data
    gz = kernel[:len(kernel) - len(dtb)]
    assert dtb[:4] == FDT_MAGIC, "no DTB right after Image.gz"
    total = struct.unpack(">I", dtb[4:8])[0]
    assert total == len(dtb), f"expected exactly one DTB ({total} != {len(dtb)})"
    return gz, dtb


def run(*cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def main():
    src, dst, work = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    work.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes()
    img = parse(data)
    assert img["end"] == len(data), f"{len(data) - img['end']} trailing bytes after the image"
    assert image_id(img["kernel"], img["ramdisk"], img["second"]) == img["id"], "id check failed on input"

    gz, dtb = split_kernel(img["kernel"])
    old_dtb, new_dtb = work / "orig.dtb", work / "host.dtb"
    old_dtb.write_bytes(dtb)
    new_dtb.write_bytes(dtb)
    before = run("fdtget", "-t", "s", str(old_dtb), NODE, "dr_mode").strip()
    assert before == "peripheral", f"dr_mode is {before!r}, expected 'peripheral'"
    run("fdtput", "-t", "s", str(new_dtb), NODE, "dr_mode", "host")
    after = run("fdtget", "-t", "s", str(new_dtb), NODE, "dr_mode").strip()
    assert after == "host", after

    old_dts = run("dtc", "-q", "-I", "dtb", "-O", "dts", str(old_dtb)).splitlines()
    new_dts = run("dtc", "-q", "-I", "dtb", "-O", "dts", str(new_dtb)).splitlines()
    changed = [l for l in difflib.unified_diff(old_dts, new_dts, lineterm="", n=0)
               if l[:1] in "+-" and not l.startswith(("---", "+++"))]
    print("dts diff:", *changed, sep="\n  ")
    assert [l[0] + l[1:].strip() for l in changed] == [
        '-dr_mode = "peripheral";', '+dr_mode = "host";'], "unexpected DTS diff"

    kernel = gz + new_dtb.read_bytes()
    ps = img["page"]
    header = bytearray(img["header"])
    struct.pack_into("<I", header, 8, len(kernel))
    header[576:576 + 32] = image_id(kernel, img["ramdisk"], img["second"])
    out = bytes(header) + kernel + b"\0" * pad(len(kernel), ps)
    out += img["ramdisk"] + b"\0" * pad(len(img["ramdisk"]), ps)
    out += img["second"] + b"\0" * pad(len(img["second"]), ps)
    dst.write_bytes(out)

    chk = parse(out)
    assert chk["end"] == len(out)
    assert chk["ramdisk"] == img["ramdisk"] and chk["second"] == img["second"]
    gz2, dtb2 = split_kernel(chk["kernel"])
    assert gz2 == gz and dtb2 == new_dtb.read_bytes()
    hdr_a, hdr_b = bytearray(img["header"]), bytearray(chk["header"])
    for h in (hdr_a, hdr_b):
        h[8:12] = b"\0" * 4
        h[576:608] = b"\0" * 32
    assert hdr_a == hdr_b, "header differs beyond kernel_size and id"
    assert image_id(chk["kernel"], chk["ramdisk"], chk["second"]) == chk["id"]

    print(f"in      {sha256(data)}  {src}")
    print(f"out     {sha256(out)}  {dst}")
    print(f"Image.gz {sha256(gz)} (unchanged)")
    print(f"ramdisk {sha256(img['ramdisk'])} (unchanged)")
    print(f"dtb     {sha256(dtb)} -> {sha256(dtb2)}")
    print(f"cmdline {img['header'][64:64 + 512].rstrip(bytes(1)).decode()}")
    print("OK: only dr_mode changed (peripheral -> host)")


if __name__ == "__main__":
    main()
