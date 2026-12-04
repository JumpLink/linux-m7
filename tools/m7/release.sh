#!/usr/bin/env bash
set -euo pipefail

# Build the boot image of a milestone release from a clean checkout.
# Usage: BUSYBOX=/path/to/static-arm-busybox tools/m7/release.sh <build-dir>
#
# The kernel and the ARM helpers compile in the builder container; the boot
# image is packed on the host, because the container has no mkbootimg. The
# switches are the ones the bench images use for the network root and Phosh.
# A published image never carries Wi-Fi firmware, NVRAM, Wi-Fi tools or a WPA
# configuration: NVRAM holds calibration data of one device.

root=$(cd "$(dirname "$0")/../.." && pwd)
build=${1:?usage: BUSYBOX=... $0 <build-dir>}
busybox=$(realpath "${BUSYBOX:?Set BUSYBOX to a statically linked ARMv7 BusyBox binary}")
builder=${M7_BUILDER_IMAGE:-localhost/m7-kernel-builder:gcc16}

die() {
	echo "release: $*" >&2
	exit 1
}

[ -z "$(git -C "$root" status --porcelain --untracked-files=no)" ] ||
	die "the checkout has uncommitted changes"
[ ! -e "$build/boot.img" ] || die "$build already holds a boot image"
mkdir -p "$build"
build=$(realpath "$build")

unset M7_FIRMWARE_DIR M7_WIFI_TOOLS_DIR M7_WPA_SUPPLICANT_CONF
export M7_DTB=qcom-apq8064-htc-m7ul-diag
export M7_CMDLINE="console=tty0 console=ttyGS0 root=/dev/ram0 rw init=/init loglevel=7 ignore_loglevel panic=5 oops=panic softlockup_panic=1 hung_task_panic=1"
export M7_NETROOT=1 M7_NETROOT_SWITCH=1 M7_AUTOLOAD_DISPLAY=1
export M7_DIAGNOSTIC_REBOOT=1 M7_WATCHDOG_PET=1

env_args=()
for name in M7_DTB M7_CMDLINE M7_NETROOT M7_NETROOT_SWITCH M7_AUTOLOAD_DISPLAY \
	M7_DIAGNOSTIC_REBOOT M7_WATCHDOG_PET; do
	env_args+=(-e "$name")
done

podman run --rm --security-opt label=disable \
	-v "$root:$root" -v "$build:$build" -v "$busybox:/busybox:ro" \
	-w "$root" "${env_args[@]}" -e BUSYBOX=/busybox -e M7_COMPILE_ONLY=1 \
	"$builder" ./tools/m7/build.sh "$build"

SKIP_KERNEL_BUILD=1 SKIP_READER_BUILD=1 BUSYBOX="$busybox" \
	"$root/tools/m7/build.sh" "$build"
