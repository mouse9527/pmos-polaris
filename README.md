# pmos-polaris

This repo builds a postmarketOS image for the Xiaomi Mi MIX 2S (`xiaomi-polaris`). The phone is a pilot arm64 worker for the mouse k8s cluster.

Part of mouse9527/k8s#425 (Multica M-526, under M-523).

## What the build does

The [build workflow](.github/workflows/build.yml) runs on GitHub Actions. Nothing is compiled locally.

- It uses pmbootstrap `3.13.0` with the pmaports **v26.06** branch. That is the only channel that still has binary packages for polaris; the device is archived on edge since 2026-07-19.
- Image settings: UI `console`, service manager **systemd** (to match the cluster's `cgroupDriver: systemd`), user `mouse`, hostname `mix2s`, timezone Asia/Shanghai.
- `openssh-server` is preinstalled. SSH access uses the public key in `keys/`.
- The kernel is `linux-postmarketos-qcom-sdm845`, rebuilt with the options in [`kernel/cilium.config`](kernel/cilium.config). Those options are what Cilium 1.20 needs for this cluster's settings: vxlan tunnel, L7 proxy, and iptables masquerade.
  - `scripts/patch-kernel.py` merges the options in `prepare()` and runs `olddefconfig`. If any option is missing afterwards, the build fails.
  - `pkgrel` is set in the workflow (`KERNEL_PKGREL`, currently `105`), so this local kernel wins over the r0 package in the binary repo.
  - Since r104 (M-577) the kernel has its own release suffix (`KERNEL_LOCALVERSION`, currently `-sdm845-r105`, so `uname -r` is `7.1.0-rc1-sdm845-r105`). Its modules go to their own `/lib/modules/<release>` directory, so the previous module tree *can* sit next to it. `apk` still deletes the previous package's tree on upgrade (it owns those files), so the tree has to be copied aside before `apk add` and copied back afterwards (see [Upgrading node4](#upgrading-node4-and-rolling-back)). Only then does the previous boot.img find matching modules if it has to be flashed back (`DEBUG_INFO_BTF_MODULES` makes a kernel reject modules from another build, and the USB NIC driver `r8152` is a module).
  - The workflow checks that the kernel package directory in pmaports is still the one r102/r103 were built from (`KERNEL_PKG_TREE`), so a pmaports update cannot silently change the kernel.
  - Every `kernel/*.patch` is added to the kernel package. `0001-arm64-dts-polaris-enable-charger-and-fuel-gauge.patch` enables the PMI8998 charger and fuel gauge in the polaris device tree (same as beryllium), so the battery shows up in `/sys/class/power_supply`.
    - `0002-arm64-dts-polaris-usb-host-mode.patch` sets dwc3 `dr_mode = "host"` so the phone can use the self-powered USB-C dock and its wired NIC (piloted in M-560, part of the package since M-577). It drops USB gadget networking. It has to be in the kernel package: `deviceinfo_flash_kernel_on_update="true"` makes boot-deploy build and flash a new boot.img on every kernel upgrade, from the DTB in the package.
    - `0003-drm-panel-nt35596s-set-prepare_prev_first.patch` makes the JDI panel driver power up the DSI host before it sends its init commands; without it the screen stays black (M-559).
    - r105 (M-597, mouse9527/k8s#507) adds USB PD charging for node4. Patches `0004`–`0008` backport David Heidelberg's RFC "Qualcomm Type-C support for 1st generation" (phone-devel, 2026-09-26, not merged upstream): a PMI8998 Type-C port backend for the existing `qcom_pmic_typec` TCPM driver, with the PD PHY shared with PM8150B; `0008` is our fix (unlock SEC_ACCESS before the PBS workaround write, as downstream does). `0009` makes `qcom_smbx` use max(BC1.2, Type-C Rp) for the USB input current limit; `0010` makes it follow what TCPM allows once the port driver is bound (PD contract, standby current, contract loss, Rp changes of a non-PD source; userspace writes to `current_max` are capped to that), and leaves the Type-C role register to the port driver only if that driver is already bound at charger probe; `0011` makes the port driver hand TCPM's limit to the charger synchronously (TCPM's `set_current_limit`/`set_vbus` callbacks, `qcom,charger` phandle), so a lower limit is in the charger before TCPM moves on; `0012` makes the battery fast charge current configurable (`qcom,fcc-max-microamp`, and `constant_charge_current_max` writable up to that value). `0013` enables the port in the polaris DT as a PD sink with `dr_mode = "host"` unchanged and no `usb-role-switch`, so the dock's hub and NIC stay on the host controller. PD capability sets: `caps-0` (default) 5V/3A only, `caps-1` adds 9V/1.5A, selectable at runtime through `/sys/class/typec/port0/usb_power_delivery`. Fast charge limit is 700 mA for node4's worn battery.
- `scripts/check-bootimg.py` (M-577) is a read-only check to run on the phone before rebooting into a new kernel: `python3 -I - /dev/disk/by-partlabel/boot /boot/dtbs/qcom/sdm845-xiaomi-polaris.dtb < check-bootimg.py`. It checks the boot image header and id, `dr_mode = host` in the appended DTB, node4's root/boot UUIDs in the cmdline, and that the DTB matches the packaged one. It prints the image sha256.
- `scripts/patch-firmware.py` adds `Xiaomi/polaris -> polaris` symlinks to `firmware-xiaomi-polaris` (pkgrel `100`). The kernel 7.x device tree asks for `qcom/sdm845/Xiaomi/polaris/*` and `qca/Xiaomi/polaris/*`, but the v26.06 package installs into `.../polaris/`.
- After the image is built, the workflow extracts the config embedded in the kernel (IKCONFIG). It checks every option again and records the results in `kernel-options.txt`. It also checks the kernel release, the firmware paths, and the charger, fuel gauge and USB `dr_mode` nodes in the compiled DTB (since r105 also: no `usb-role-switch`, the Type-C node, its `qcom,charger` link, its sink PDOs, the fast charge limit, and the `qcom,pmi8998-typec` module alias), and records the results in `firmware-check.txt`.
- Each run publishes a GitHub release `build-<run>`, tagged on the commit that was built, with these files:
  - `linux-postmarketos-qcom-sdm845-<ver>-r<pkgrel>.apk` (kernel + modules + DTBs, for `apk add --allow-untrusted` on an installed phone)
  - `kernel.config`, `kernel-options.txt`, `firmware-check.txt`, `polaris.dtb` and `polaris.dts` (decompiled), `build-info.txt`
  - `compile-warnings.txt` (since r105): the compile lines and any compiler warnings/errors for `qcom_smbx`, `qcom_pmic_typec*` and the polaris DTB, taken from pmbootstrap's log
  - `SHA256SUMS`
- The rootfs image (`xiaomi-polaris.img`) and `boot.img` are built and checked on every run but **not published** (M-613): the rootfs contains the user's password hash, and both contain proprietary Xiaomi/Qualcomm firmware. Their sha256 is recorded as `unpublished ...` lines in `build-info.txt`. The workflow refuses to publish if any `*.img*` file ends up in the release directory. For a fresh flash, build the image locally with the same workflow steps.

The workflow uses no repository secret (M-613). Since the image is never published, CI sets a random throwaway user password (masked in the log). A local build meant for flashing sets the password through the `PMOS_IMAGE_PASSWORD` environment variable. Older versions of the workflow read a `PMOS_PASSWORD` repository secret and stop before building the image when it is absent. That secret must not exist while the repository is public; without it, old commits and re-runs of old runs cannot publish an image.

## Upgrading node4 and rolling back

Kernel upgrades on the running phone are `apk add --allow-untrusted <apk>`; boot-deploy then writes a new boot.img to the `boot` partition. node4 has no network except the dock NIC (`r8152`, a module), so a kernel that boots without matching modules is offline. Before every upgrade (the r104 → r105 run is in mouse9527/k8s#507):

1. Keep the running kernel's boot image: copy `/boot/boot.img` aside and check that it equals the start of the `boot` partition (`cmp -n <size> /boot/boot.img /dev/disk/by-partlabel/boot`); copy it to the fastboot host too.
2. Keep its modules: `cp -a /usr/lib/modules/<old release>` aside with a `sha256sum` manifest. After `apk add`, copy the tree back to `/usr/lib/modules/` and check the manifest and the file count. It is then no longer owned by a package; that is intended.
3. Keep the old apk, so `apk add` can bring the package records back.

Rollback layers, cheapest first:

- **Type-C/PD misbehaves, phone still online**: `blacklist qcom_pmic_tcpm` (alias autoload) plus `install qcom_pmic_tcpm /bin/false` (explicit and dependency loads) in `/etc/modprobe.d/`, reboot. The initramfs module lists (`/usr/share/mkinitfs/modules/`) don't pull in Type-C modules, so this holds from the first boot; check the regenerated initramfs with `zcat /boot/initramfs | cpio -t | grep -i -E 'tcpm|typec'` (expect nothing). Effect: the Type-C node stays enabled in the DT but no driver binds it, so no PD and nothing drives the PD PHY. `qcom_smbx` sees the port driver unbound at probe and programs the Type-C role register as before; the ICL is max(BC1.2, Type-C Rp registers) from `0009`; the fast charge limit from `0012` stays. The phone keeps running r105.
- **New kernel does not come back**: fastboot (Volume Down + Power, cable from the fastboot host instead of the dock), flash the saved boot.img, reboot, put the dock back. The old kernel loads the restored old module tree.
- **Package records**: `apk add` the old apk; boot-deploy writes its boot.img again.

## Flashing (pilot steps 1–3, see M-526)

The phone is not an A/B device. pmOS only writes the `boot` and `userdata` partitions.

1. Connect the phone over USB to the always-on Linux host. Boot it into fastboot by holding Volume Down + Power.
2. Run `fastboot oem device-info` and confirm the bootloader is unlocked.
3. Back up the `persist`, `modemst1`, `modemst2` and `fsg` partitions. Use `fastboot boot` with a TWRP image; this boots TWRP temporarily without flashing it.
4. Flash and reboot (`boot.img` and `xiaomi-polaris.img` from a local build, see above; they are not in the releases):

   ```sh
   fastboot flash boot boot.img
   fastboot flash userdata xiaomi-polaris.img
   fastboot reboot
   ```

5. Log in over USB networking with `ssh mouse@172.16.42.1`.

To roll back to Android, flash the official MIUI fastboot ROM. Do **not** choose "clean all and lock". If needed, restore the backed-up partitions afterwards.
