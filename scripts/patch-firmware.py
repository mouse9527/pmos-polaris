#!/usr/bin/env python3
"""Patch firmware-xiaomi-polaris so the files are found where the 7.x kernel DT looks.

Usage: patch-firmware.py <firmware-package-dir> <pkgrel>

The v26.06 package installs into lib/firmware/qcom/sdm845/polaris/ and
lib/firmware/qca/polaris/, but sdm845-xiaomi-polaris.dts (kernel 7.1) asks for
qcom/sdm845/Xiaomi/polaris/* and qca/Xiaomi/polaris/crnv21.bin. Add the two
directory symlinks Xiaomi/polaris -> ../polaris and set pkgrel so the local
build wins over the binary repo package. Source files are unchanged, so the
checksums stay valid.
"""
import re
import sys
from pathlib import Path

pkgdir, pkgrel = Path(sys.argv[1]), sys.argv[2]
apkbuild = pkgdir / "APKBUILD"
text = apkbuild.read_text()

text, n = re.subn(r"^pkgrel=\d+$", f"pkgrel={pkgrel}", text, flags=re.M)
assert n == 1, "pkgrel line not found"

old = '\t\tinstall -Dm644 "$i" "$pkgdir/$i"\n\tdone\n'
assert old in text, "package() install loop not found"
new = old + (
    '\t# M-526: kernel 7.x DT uses the Xiaomi/polaris firmware paths\n'
    '\tfor d in qcom/sdm845 qca; do\n'
    '\t\ttest -d "$pkgdir/lib/firmware/$d/polaris" || return 1\n'
    '\t\tmkdir -p "$pkgdir/lib/firmware/$d/Xiaomi"\n'
    '\t\tln -s ../polaris "$pkgdir/lib/firmware/$d/Xiaomi/polaris"\n'
    '\tdone\n'
)
text = text.replace(old, new, 1)
apkbuild.write_text(text)
print(f"patched {apkbuild}: pkgrel={pkgrel}, symlinks qcom/sdm845/Xiaomi/polaris and qca/Xiaomi/polaris")
