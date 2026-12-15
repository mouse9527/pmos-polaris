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
  - `pkgrel` is set in the workflow (`KERNEL_PKGREL`, currently `109`), so this local kernel wins over the r0 package in the binary repo.
  - Since r104 (M-577) the kernel has its own release suffix (`KERNEL_LOCALVERSION`, currently `-sdm845-r109`, so `uname -r` is `7.1.0-rc1-sdm845-r109`). Its modules go to their own `/lib/modules/<release>` directory, so the previous module tree *can* sit next to it. `apk` still deletes the previous package's tree on upgrade (it owns those files), so the tree has to be copied aside before `apk add` and copied back afterwards (see [Upgrading node4](#upgrading-node4-and-rolling-back)). Only then does the previous boot.img find matching modules if it has to be flashed back (`DEBUG_INFO_BTF_MODULES` makes a kernel reject modules from another build, and the USB NIC driver `r8152` is a module).
  - The workflow checks that the kernel package directory in pmaports is still the one r102/r103 were built from (`KERNEL_PKG_TREE`), so a pmaports update cannot silently change the kernel.
  - Every `kernel/*.patch` is added to the kernel package. `0001-arm64-dts-polaris-enable-charger-and-fuel-gauge.patch` enables the PMI8998 charger and fuel gauge in the polaris device tree (same as beryllium), so the battery shows up in `/sys/class/power_supply`.
    - `0002-arm64-dts-polaris-usb-host-mode.patch` sets dwc3 `dr_mode = "host"` so the phone can use the self-powered USB-C dock and its wired NIC (piloted in M-560, part of the package since M-577). It drops USB gadget networking. It has to be in the kernel package: `deviceinfo_flash_kernel_on_update="true"` makes boot-deploy build and flash a new boot.img on every kernel upgrade, from the DTB in the package.
    - `0003-drm-panel-nt35596s-set-prepare_prev_first.patch` makes the JDI panel driver power up the DSI host before it sends its init commands; without it the screen stays black (M-559).
    - r105 (M-597, mouse9527/k8s#507) adds USB PD charging for node4. Patches `0004`–`0008` backport David Heidelberg's RFC "Qualcomm Type-C support for 1st generation" (phone-devel, 2026-09-26, not merged upstream): a PMI8998 Type-C port backend for the existing `qcom_pmic_typec` TCPM driver, with the PD PHY shared with PM8150B; `0008` is our fix (unlock SEC_ACCESS before the PBS workaround write, as downstream does). `0009` makes `qcom_smbx` use max(BC1.2, Type-C Rp) for the USB input current limit; `0010` makes it follow what TCPM allows once the port driver is bound (PD contract, standby current, contract loss, Rp changes of a non-PD source; userspace writes to `current_max` are capped to that), and leaves the Type-C role register to the port driver only if that driver is already bound at charger probe; `0011` makes the port driver hand TCPM's limit to the charger synchronously (TCPM's `set_current_limit`/`set_vbus` callbacks, `qcom,charger` phandle), so a lower limit is in the charger before TCPM moves on; `0012` makes the battery fast charge current configurable (`qcom,fcc-max-microamp`, and `constant_charge_current_max` writable up to that value). `0013` enables the port in the polaris DT as a PD sink with `dr_mode = "host"` unchanged and no `usb-role-switch`, so the dock's hub and NIC stay on the host controller. PD capability sets: `caps-0` (default) 5V/3A only, `caps-1` adds 9V/1.5A, selectable at runtime through `/sys/class/typec/port0/usb_power_delivery`. Fast charge limit is 700 mA for node4's worn battery.
    - r106 (M-597, after the first r105 flash on 2026-12-07): `0014` adds the standard `charge_behaviour` property to `qcom_smbx` (`auto` / `inhibit-charge`, PMIC `CHARGING_ENABLE_CMD`, read back): `inhibit-charge` stops battery charging while the USB input stays on and supplies the phone, so a charge limit no longer has to suspend the input. Writes to `status` and `charge_behaviour` now also send a change event, so the fuel gauge's status follows. `0015` fixes the PMI8998 port never attaching when the dock is already plugged in at boot: the aggregate Type-C interrupt is edge triggered and restarting toggling does not re-trigger it, so TCPM waited in `TOGGLING` (r105: no PD, input 500 mA). The port backend now reads the attach state 300 ms after toggling starts (and after port start) and reports an attached, debounced partner itself.
    - r107 (M-597, after the r106 flash on 2026-12-07): `0016` makes the TCPM input current limit take effect. r106 reached a 5 V 2 A PD contract and wrote 2 A to `USBIN_CURRENT_LIMIT_CFG`, but the input stayed at 500 mA: the init sequence leaves the input in USB 5/1 mode, where the PMIC uses that register only after APSD has classified the port, and APSD did not complete after the dock's hard reset bounced VBUS (`APSD_STATUS 0`, `USBIN_ICL_OPTIONS 0x02`, `ICL_STATUS` 500 mA). Like downstream `smblib_set_icl_current()`, `qcom_smbx` now sets `ICL_OVERRIDE_AFTER_APSD` and high current mode (`USBIN_MODE_CHG`) while TCPM reports a current (PD contract or Type-C Rp), after the limit itself is confirmed, and restores the values found after the init otherwise (not sinking, default Rp: BC1.2 as before). Without the Type-C port driver nothing changes.
    - r108 (M-723, mouse9527/k8s#609): `0017` is upstream `18fc650c` "bpf: Free reuseport cBPF prog after RCU grace period." unchanged, the fix for CVE-2026-52910 (CISA KEV): a cBPF reuseport program replaced through `setsockopt(SO_ATTACH_REUSEPORT_CBPF)` was freed while RCU readers could still run it, a use-after-free any unprivileged process (also in a container) can reach. `7.1-rc1` does not have it. Nothing else changes against r107.
    - r109 (M-912, M-738 batch 3, mouse9527/k8s#631): record why node4 resets. node4 has reset several times without leaving a kernel log: `CONFIG_PSTORE_RAM` was built in, but the polaris DT had no ramoops region, so `/sys/fs/pstore` stayed empty. `0018` reserves 4 MiB at `0xac300000` for ramoops, with the address and layout of the other sdm845 phones in mainline (`sdm845-oneplus-common.dtsi`: 256 KiB dmesg records, 256 KiB console, 256 KiB ftrace, 2 MiB pmsg, ECC). On polaris that range is plain System RAM under r108 and no other reserved region covers it; whether the bootloader keeps it across a reset is checked on the phone. `kernel/cilium.config` turns on the hung task (`DETECT_HUNG_TASK`, 120 s), soft lockup and hard lockup detectors (buddy, there is no pseudo-NMI), and lists the pstore options so they cannot drop out. All three only warn: heavy writes keep single UFS requests waiting for more than a second, so none of them may reboot the phone until they have run for a while without false reports.
- `scripts/check-bootimg.py` (M-577) is a read-only check to run on the phone before rebooting into a new kernel: `python3 -I - /dev/disk/by-partlabel/boot /boot/dtbs/qcom/sdm845-xiaomi-polaris.dtb < check-bootimg.py`. It checks the boot image header and id, `dr_mode = host` in the appended DTB, node4's root/boot UUIDs in the cmdline, and that the DTB matches the packaged one. It prints the image sha256.
- `scripts/patch-firmware.py` adds `Xiaomi/polaris -> polaris` symlinks to `firmware-xiaomi-polaris` (pkgrel `100`). The kernel 7.x device tree asks for `qcom/sdm845/Xiaomi/polaris/*` and `qca/Xiaomi/polaris/*`, but the v26.06 package installs into `.../polaris/`.
- After the image is built, the workflow extracts the config embedded in the kernel (IKCONFIG). It checks every option again and records the results in `kernel-options.txt`. It also checks the kernel release, the firmware paths, and the charger, fuel gauge and USB `dr_mode` nodes in the compiled DTB (since r105 also: no `usb-role-switch`, the Type-C node, its `qcom,charger` link, its sink PDOs, the fast charge limit, and the `qcom,pmi8998-typec` module alias), and records the results in `firmware-check.txt`. Since r106 it also checks that the built `qcom_smbx` and `qcom_pmic_tcpm` modules contain a string from `0014` and `0015` (since r107 also `0016`). Since r108 it checks that the decompressed kernel image names `sk_reuseport_prog_free_rcu` from `0017` (BTF strings), with `sk_filter_release_rcu` as a control that the check can see such functions; the result is in `kernel-options.txt`. Since r109 it also checks the numeric detector settings in `kernel.config` (hung task timeout 120 s, hung task and soft lockup panic 0) into `kernel-options.txt`, and runs `scripts/check-ramoops-dtb.py` on the DTB: the ramoops node from `0018` with its reg and zone sizes, and no other `/reserved-memory` region overlapping it (results in `firmware-check.txt`).
- Each run publishes a GitHub release `build-<run>`, tagged on the commit that was built, with these files:
  - `linux-postmarketos-qcom-sdm845-<ver>-r<pkgrel>.apk` (kernel + modules + DTBs, for `apk add --allow-untrusted` on an installed phone)
  - `kernel.config`, `kernel-options.txt`, `firmware-check.txt`, `polaris.dtb` and `polaris.dts` (decompiled), `build-info.txt`
  - `compile-warnings.txt` (since r105): the compile lines and any compiler warnings/errors for `qcom_smbx`, `qcom_pmic_typec*` and the polaris DTB, taken from pmbootstrap's log
  - `SHA256SUMS`
- The rootfs image (`xiaomi-polaris.img`) and `boot.img` are built and checked on every run but **not published** (M-613): the rootfs contains the user's password hash, and both contain proprietary Xiaomi/Qualcomm firmware. Their sha256 is recorded as `unpublished ...` lines in `build-info.txt`. The workflow refuses to publish if any `*.img*` file ends up in the release directory. For a fresh flash, build the image locally with the same workflow steps.

The workflow uses no repository secret (M-613). Since the image is never published, CI sets a random throwaway user password (masked in the log). A local build meant for flashing sets the password through the `PMOS_IMAGE_PASSWORD` environment variable. Older versions of the workflow read a `PMOS_PASSWORD` repository secret and stop before building the image when it is absent. That secret must not exist while the repository is public; without it, old commits and re-runs of old runs cannot publish an image.

## Upgrading node4 and rolling back

Kernel upgrades on the running phone are `apk add --allow-untrusted <apk>`; boot-deploy then writes a new boot.img to the `boot` partition. node4 has no network except the dock NIC (`r8152`, a module), so a kernel that boots without matching modules is offline. Before every upgrade (the r104 → r105, r105 → r106 and the next r106 → r107 runs are in mouse9527/k8s#507):

1. Keep the running kernel's boot image: copy `/boot/boot.img` aside and check that it equals the start of the `boot` partition (`cmp -n <size> /boot/boot.img /dev/disk/by-partlabel/boot`); copy it to the fastboot host too.
2. Keep its modules: `cp -a /usr/lib/modules/<old release>` aside with a `sha256sum` manifest. After `apk add`, copy the tree back to `/usr/lib/modules/` and check the manifest and the file count. It is then no longer owned by a package; that is intended.
3. Keep the old apk, so `apk add` can bring the package records back.

Rollback layers, cheapest first:

- **Type-C/PD misbehaves, phone still online**: `blacklist qcom_pmic_tcpm` (alias autoload) plus `install qcom_pmic_tcpm /bin/false` (explicit and dependency loads) in `/etc/modprobe.d/`, reboot. The initramfs module lists (`/usr/share/mkinitfs/modules/`) don't pull in Type-C modules, so this holds from the first boot; check the regenerated initramfs with `zcat /boot/initramfs | cpio -t | grep -i -E 'tcpm|typec'` (expect nothing). Effect: the Type-C node stays enabled in the DT but no driver binds it, so no PD and nothing drives the PD PHY. `qcom_smbx` sees the port driver unbound at probe and programs the Type-C role register as before; the ICL is max(BC1.2, Type-C Rp registers) from `0009`; the fast charge limit from `0012` stays. The phone keeps running the new kernel. (r105 on node4 runs this way since 2026-12-07, see `0015`; delete `/etc/modprobe.d/m597-tcpm.conf` and reboot to undo.)
- **New kernel does not come back**: fastboot (Volume Down + Power, cable from the fastboot host instead of the dock), flash the saved boot.img, reboot, put the dock back. The old kernel loads the restored old module tree.
- **Package records**: `apk add` the old apk; boot-deploy writes its boot.img again.

## Charge limit on node4 (`node4/charge-limit/`)

node4 stays plugged into the dock around the clock, so a systemd timer keeps its battery between `START` and `STOP` percent (M-576). The files in `node4/charge-limit/` are what is installed on the phone:

| File | Installed as |
|---|---|
| `charge-limit` | `/usr/local/bin/charge-limit` (run every minute by the timer) |
| `charge-limit-pause` | `/usr/local/bin/charge-limit-pause [minutes]`: charge now, timer restarts by itself |
| `charge-limit-uninstall` | `/usr/local/bin/charge-limit-uninstall` |
| `charge-limit.conf` | `/etc/charge-limit.conf` (`STOP`, `START`, `METHOD`, optional `ICL_UA`) |
| `charge-limit.service`, `charge-limit.timer` | `/etc/systemd/system/` (`systemctl enable --now charge-limit.timer`) |

How charging is stopped (`METHOD`, default `auto`): with r106 and later the script sets `charge_behaviour = inhibit-charge` (`0014`). Battery charging stops, the USB input stays on and supplies the phone, and the battery rests at `STOP`. On older kernels, or if `inhibit-charge` is not confirmed, it suspends the USB input (`status = 0`) as before; the phone then runs from the battery down to `START`. Resuming sets `charge_behaviour = auto` and `status = 1`. Any read error resumes charging. `status` is written on every run (the driver keeps the request apart from the PMIC bit, see the script), `charge_behaviour` only when it differs. `ICL_UA` (M-593) is only needed without the Type-C port driver; with it, the kernel sets the input limit and the line should stay out of the conf.

Battery current readings: `qcom-battery/current_now` is a single instantaneous sample, so single reads catch load peaks. On 2026-12-07 single reads while the input was suspended showed 520–620 mA, while a 30 s average was 166 mA, which matches the 2.5–2.8 h it takes to go from 80 % to 49 %. Average several readings before comparing loads.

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
