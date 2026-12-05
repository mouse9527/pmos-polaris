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
  - `pkgrel` is set in the workflow (`KERNEL_PKGREL`, currently `102`), so this local kernel wins over the r0 package in the binary repo.
  - Every `kernel/*.patch` is added to the kernel package. `0001-arm64-dts-polaris-enable-charger-and-fuel-gauge.patch` enables the PMI8998 charger and fuel gauge in the polaris device tree (same as beryllium), so the battery shows up in `/sys/class/power_supply`.
  - Branch `m-560-usb-host` only (pilot, M-560): `0002-arm64-dts-polaris-usb-host-mode.patch` sets `dr_mode = "host"` so a self-powered USB hub/NIC can be used. It drops USB gadget networking; boot images from this branch are for `fastboot boot` only. Kernel pkgrel `103`.
    For the pilot, `scripts/swap-dtb-usb-host.py` makes the same change on an existing build-8 boot.img without rebuilding the kernel (Image.gz and initramfs stay byte-identical, so the modules already on the phone still load).
- `scripts/patch-firmware.py` adds `Xiaomi/polaris -> polaris` symlinks to `firmware-xiaomi-polaris` (pkgrel `100`). The kernel 7.x device tree asks for `qcom/sdm845/Xiaomi/polaris/*` and `qca/Xiaomi/polaris/*`, but the v26.06 package installs into `.../polaris/`.
- After the image is built, the workflow extracts the config embedded in the kernel (IKCONFIG). It checks every option again and records the results in `kernel-options.txt`. It also checks the firmware paths and the charger and fuel gauge nodes in the compiled DTB, and records the results in `firmware-check.txt`.
- Each run publishes a GitHub release `build-<run>` with these files:
  - `boot.img`
  - `xiaomi-polaris.img.zst` (sparse rootfs for the `userdata` partition)
  - `kernel.config`, `kernel-options.txt`, `firmware-check.txt`, `polaris.dts` (decompiled DTB), `build-info.txt`
  - `SHA256SUMS`

The user password comes from the `PMOS_PASSWORD` repository secret.

## Flashing (pilot steps 1–3, see M-526)

The phone is not an A/B device. pmOS only writes the `boot` and `userdata` partitions.

1. Connect the phone over USB to the always-on Linux host. Boot it into fastboot by holding Volume Down + Power.
2. Run `fastboot oem device-info` and confirm the bootloader is unlocked.
3. Back up the `persist`, `modemst1`, `modemst2` and `fsg` partitions. Use `fastboot boot` with a TWRP image; this boots TWRP temporarily without flashing it.
4. Flash and reboot:

   ```sh
   zstd -d xiaomi-polaris.img.zst
   fastboot flash boot boot.img
   fastboot flash userdata xiaomi-polaris.img
   fastboot reboot
   ```

5. Log in over USB networking with `ssh mouse@172.16.42.1`.

To roll back to Android, flash the official MIUI fastboot ROM. Do **not** choose "clean all and lock". If needed, restore the backed-up partitions afterwards.
