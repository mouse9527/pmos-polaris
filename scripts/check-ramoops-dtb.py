#!/usr/bin/env python3
"""Check the ramoops region in a compiled polaris DTB (M-912, read-only).

Usage: check-ramoops-dtb.py <dtb>

Prints one "ok ..." or "MISSING ..." line per check, like the other image
checks in the build workflow (which fails on any MISSING line):

- /reserved-memory/ramoops@ac300000 (kernel/0018) has compatible "ramoops",
  the expected reg and the expected zone sizes.
- /reserved-memory uses 2 address cells and 2 size cells, so reg is read as
  (address hi, address lo, size hi, size lo).
- No other /reserved-memory child with a reg overlaps the ramoops range.
  Children without reg (size + alloc-ranges, e.g. mpss-metadata, fastrpc) are
  allocated by the kernel after all static regions, so they cannot land on it.

Every fdtget failure is reported as MISSING, never as ok. Needs fdtget
(device-tree-compiler).
"""
import subprocess
import sys

DTB = sys.argv[1]
RESMEM = "/reserved-memory"
NAME = "ramoops@ac300000"
NODE = f"{RESMEM}/{NAME}"
BASE, SIZE = 0xAC300000, 0x400000


def fdtget(*args):
    """fdtget output split into words, or None if fdtget fails."""
    r = subprocess.run(["fdtget", *args], capture_output=True, text=True)
    return r.stdout.split() if r.returncode == 0 else None


def check(name, have, want):
    have = " ".join(have) if have is not None else "<none>"
    if have == want:
        print(f"ok dtb {name} = {have}")
    else:
        print(f"MISSING dtb {name} = {have} (want {want})")


check(f"{NODE} compatible", fdtget("-t", "s", DTB, NODE, "compatible"), "ramoops")
check(f"{NODE} reg", fdtget("-t", "x", DTB, NODE, "reg"), "0 ac300000 0 400000")
check(f"{NODE} record-size", fdtget("-t", "x", DTB, NODE, "record-size"), "40000")
check(f"{NODE} console-size", fdtget("-t", "x", DTB, NODE, "console-size"), "40000")
check(f"{NODE} pmsg-size", fdtget("-t", "x", DTB, NODE, "pmsg-size"), "200000")
check(f"{NODE} ecc-size", fdtget("-t", "u", DTB, NODE, "ecc-size"), "16")
check(f"{RESMEM} #address-cells", fdtget("-t", "u", DTB, RESMEM, "#address-cells"), "2")
check(f"{RESMEM} #size-cells", fdtget("-t", "u", DTB, RESMEM, "#size-cells"), "2")

children = fdtget("-l", DTB, RESMEM)
if not children or NAME not in children:
    print(f"MISSING dtb {RESMEM} children: {children} (want a list with {NAME})")
    children = []
for child in children:
    if child == NAME:
        continue
    path = f"{RESMEM}/{child}"
    props = fdtget("-p", DTB, path)
    if props is None:
        print(f"MISSING dtb {path} properties unreadable")
        continue
    if "reg" not in props:
        print(f"ok dtb {path} has no reg (allocated after the static regions)")
        continue
    cells = fdtget("-t", "x", DTB, path, "reg")
    if not cells or len(cells) % 4:
        print(f"MISSING dtb {path} reg = {cells} (want 4 cells per range)")
        continue
    hits = []
    for i in range(0, len(cells), 4):
        hi, lo, shi, slo = (int(c, 16) for c in cells[i:i + 4])
        addr, size = (hi << 32) | lo, (shi << 32) | slo
        if addr < BASE + SIZE and addr + size > BASE:
            hits.append(f"{addr:#x}+{size:#x}")
    if hits:
        print(f"MISSING dtb {path} overlaps ramoops {BASE:#x}+{SIZE:#x}: {' '.join(hits)}")
    else:
        print(f"ok dtb {path} does not overlap ramoops")
