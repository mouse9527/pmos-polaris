#!/usr/bin/env python3
"""Patch the pmaports kernel package so the build enables extra options.

Usage: patch-kernel.py <kernel-package-dir> <fragment> <pkgrel> [<localversion>]

- Copies the fragment into the package as cilium.config and adds it to source=.
- Fragment lines are either `CONFIG_X=y|m` (must end up enabled) or
  `# CONFIG_X is not set` (must end up disabled).
- In prepare(): merges the fragment into .config, then runs olddefconfig.
- Adds a check after olddefconfig that fails the build if any line is not honored.
- Adds makedepends needed for BTF (pahole, elfutils-dev) if missing.
- Sets pkgrel so the local build wins over the binary repo package.
- With <localversion> (M-577), sets CONFIG_LOCALVERSION so the kernel release
  (uname -r, /lib/modules/<release>) differs from the installed kernel. The
  old module tree can then stay next to the new one, and the old boot.img
  still finds matching modules (DEBUG_INFO_BTF_MODULES rejects modules from
  another build) if it has to be flashed back.
Checksums are updated afterwards with `pmbootstrap checksum`.
"""
import re
import shutil
import sys
from pathlib import Path

pkgdir, fragment, pkgrel = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
localversion = sys.argv[4] if len(sys.argv) > 4 else None
if localversion is not None:
    assert re.fullmatch(r"-[a-z0-9.-]+", localversion), f"bad localversion {localversion!r}"
apkbuild = pkgdir / "APKBUILD"
text = apkbuild.read_text()

shutil.copy(fragment, pkgdir / "cilium.config")

text, n = re.subn(r"^pkgrel=\d+$", f"pkgrel={pkgrel}", text, flags=re.M)
assert n == 1, "pkgrel line not found"

# extra kernel patches next to the fragment (e.g. backported from pmaports main);
# abuild's default_prepare applies every *.patch listed in source=
patches = sorted(fragment.parent.glob("*.patch"))
for patch in patches:
    shutil.copy(patch, pkgdir / patch.name)
src_add = "\tcilium.config\n" + "".join(f"\t{x.name}\n" for x in patches)
text, n = re.subn(r'(\nsource="\n)', lambda m: m.group(1) + src_add, text, count=1)
assert n == 1, "source= block not found"

m = re.search(r'\nmakedepends="\n(.*?)"\n', text, flags=re.S)
assert m, "makedepends block not found"
have = set(m.group(1).split())
extra = [d for d in ("pahole", "elfutils-dev", "linux-headers") if d not in have]
if extra:
    text = text.replace('\nmakedepends="\n', '\nmakedepends="\n' + "".join(f"\t{d}\n" for d in extra), 1)

old = '\tcp "$srcdir/config-$_flavor.$CARCH" .config\n'
assert old in text, "prepare() config copy line not found"
new = old + (
    '\t# M-526: apply cilium.config (CONFIG_X=y|m to enable, "# CONFIG_X is not set" to disable)\n'
    '\tgrep -oE \'^(# )?CONFIG_[A-Z0-9_]+\' "$srcdir/cilium.config" | sed \'s/^# //\' | while read -r key; do\n'
    '\t\tsed -i -e "/^$key=/d" -e "/^# $key is not set/d" .config\n'
    '\tdone\n'
    '\tgrep -E \'^CONFIG_[A-Z0-9_]+=|^# CONFIG_[A-Z0-9_]+ is not set$\' "$srcdir/cilium.config" >> .config\n'
    + ((
        '\t# M-577: own kernel release, so old and new module trees can coexist\n'
        f'\tsed -i -e "/^CONFIG_LOCALVERSION=/d" .config\n'
        f'\techo \'CONFIG_LOCALVERSION="{localversion}"\' >> .config\n'
    ) if localversion else '')
    + '\tmake ARCH="$_carch" LLVM=1 olddefconfig\n'
    '\tmissing=0\n'
    '\tfor key in $(grep -oE \'^CONFIG_[A-Z0-9_]+\' "$srcdir/cilium.config"); do\n'
    '\t\tif ! grep -qE "^$key=(y|m)$" .config; then\n'
    '\t\t\techo "M-526: $key missing after olddefconfig"; missing=1\n'
    '\t\tfi\n'
    '\tdone\n'
    '\tfor key in $(grep -oE \'^# CONFIG_[A-Z0-9_]+ is not set$\' "$srcdir/cilium.config" | cut -d" " -f2); do\n'
    '\t\tif grep -qE "^$key=" .config; then\n'
    '\t\t\techo "M-526: $key still enabled after olddefconfig"; missing=1\n'
    '\t\tfi\n'
    '\tdone\n'
    + ((
        f'\tgrep -qx \'CONFIG_LOCALVERSION="{localversion}"\' .config || {{ echo "M-577: CONFIG_LOCALVERSION is not {localversion}"; missing=1; }}\n'
    ) if localversion else '')
    + '\t[ "$missing" = 0 ] || return 1\n'
)
text = text.replace(old, new, 1)
apkbuild.write_text(text)
print(f"patched {apkbuild}: pkgrel={pkgrel}, localversion={localversion}, fragment={fragment.name}, patches={[x.name for x in patches]}, extra makedepends={extra}")
