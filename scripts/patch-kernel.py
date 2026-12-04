#!/usr/bin/env python3
"""Patch the pmaports kernel package so the build enables extra options.

Usage: patch-kernel.py <kernel-package-dir> <fragment> <pkgrel>

- Copies the fragment into the package as cilium.config and adds it to source=.
- In prepare(): merges the fragment into .config, then runs olddefconfig.
- Adds a check after olddefconfig that fails the build if an option is missing.
- Sets pkgrel so the local build wins over the binary repo package.
Checksums are updated afterwards with `pmbootstrap checksum`.
"""
import re
import shutil
import sys
from pathlib import Path

pkgdir, fragment, pkgrel = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
apkbuild = pkgdir / "APKBUILD"
text = apkbuild.read_text()

shutil.copy(fragment, pkgdir / "cilium.config")

text, n = re.subn(r"^pkgrel=\d+$", f"pkgrel={pkgrel}", text, flags=re.M)
assert n == 1, "pkgrel line not found"

text, n = re.subn(r'(\nsource="\n)', r'\1\tcilium.config\n', text, count=1)
assert n == 1, "source= block not found"

old = '\tcp "$srcdir/config-$_flavor.$CARCH" .config\n'
assert old in text, "prepare() config copy line not found"
new = old + (
    '\t# M-526: enable options needed by Cilium (see cilium.config)\n'
    '\tgrep -E \'^CONFIG_[A-Z0-9_]+=\' "$srcdir/cilium.config" | while IFS== read -r key val; do\n'
    '\t\tsed -i -e "/^$key=/d" -e "/^# $key is not set/d" .config\n'
    '\t\techo "$key=$val" >> .config\n'
    '\tdone\n'
    '\tmake ARCH="$_carch" LLVM=1 olddefconfig\n'
    '\tmissing=0\n'
    '\tfor line in $(grep -E \'^CONFIG_[A-Z0-9_]+=\' "$srcdir/cilium.config"); do\n'
    '\t\tkey="${line%%=*}"\n'
    '\t\tif ! grep -qE "^$key=(y|m)$" .config; then\n'
    '\t\t\techo "M-526: $key missing after olddefconfig"; missing=1\n'
    '\t\tfi\n'
    '\tdone\n'
    '\t[ "$missing" = 0 ] || return 1\n'
)
text = text.replace(old, new, 1)
apkbuild.write_text(text)
print(f"patched {apkbuild}: pkgrel={pkgrel}, fragment={fragment.name}")
