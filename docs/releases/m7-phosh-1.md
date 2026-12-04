# m7-phosh-1: Phosh runs on the HTC One M7

Mainline Linux 7.1 on the HTC One M7 (`m7ul`, APQ8064) with the Phosh mobile
shell on the panel, GPU-accelerated.

## What works

- Boot from `boot` with a USB CDC ACM maintenance shell and a USB NCM link
- Debian root over NFS from a host; PID 1 hands over to systemd
- Display (MDP4, DSI command-mode panel) and the Synaptics S3202 touchscreen
- Phosh on phoc with the **Adreno 320 on GLES2** (msm DRM, IOMMU, soft reset)
- GPU frequency scaling over five levels, 27 to 450 MHz (devfreq, `simple_ondemand`)
- Four Krait cores (SMP) with cpufreq
- Fastboot from Linux, warm restart through SysRq and `panic=5`

## What does not work yet

Audio, battery and charge display, modem and SIM, Bluetooth, sensors, camera,
GPS, eMMC DMA (PIO only), the hardware RNG. The GPU regulators are dummies, so
the GPU runs at a fixed voltage. Wi-Fi was proven on diagnostic images but this
image ships no firmware and no NVRAM.

## What you need

- An M7 with an **unlocked bootloader** through the official HTCdev procedure.
  S-ON stays; no S-OFF is needed. The image was tested on HBOOT 1.61.
- A Linux host with Podman. The root file system is built from
  `tools/m7/netroot/Containerfile.rootfs` and served by `tools/m7/netroot/export.sh`
  (`install` makes it a systemd user service that restarts itself).
- Wi-Fi firmware and NVRAM are **not** included. NVRAM holds calibration data of
  one device and stays with its owner.

## Install

Check `fastboot getvar product` reports `m7_ul`, then flash only `boot`:

    sha256sum -c SHA256SUMS
    fastboot flash boot boot.img

Flashing a wrong image can brick the phone; a hung phone is recovered by
holding Power for about 15 seconds. See `docs/m7-netroot.md` for the host side.

## About how this was made

The port was written with AI assistance (Claude, driven by an agent harness) and
tested on real hardware by the maintainer. Every commit is signed by the
maintainer. Because of that, this work is **not** suitable for submission to
projects whose policy bans AI-assisted contributions (postmarketOS/Nura among
them); it lives in this repository only. Kernel patches meant for upstream need
an `Assisted-by:` tag and a human Signed-off-by, as
`Documentation/process/coding-assistants.rst` requires.

## Verified

Boot image `boot.img`, SHA-256 in `SHA256SUMS`, built by
`tools/m7/release.sh` from the tagged commit. The same sources ran as probe 160
for several hours: 282 GPU frequency transitions, no kernel warning, no
hangcheck, no IOMMU fault.
