#!/usr/bin/env bash
set -euo pipefail

# Turn a built kernel plus its initramfs into one kexec-able image:
#   zImage with the initramfs embedded, followed by the board DTB.
# Run it where the cross compiler lives (the kernel builder container):
#   kexec-payload.sh SRC BUILD [OUT]
# BUILD must already hold a full build and the initramfs.cpio.gz that build.sh
# packaged. The script edits BUILD/.config, so do it after the flashed image
# is packaged. Upload OUT and start it with m7-kexec inside the running M7.

src=${1:?source tree}
build=${2:?build dir}
out=${3:-"$build/kexec-payload"}
dtb_name=${M7_DTB:-qcom-apq8064-htc-m7ul-diag}
cross=${CROSS_COMPILE:-arm-linux-gnu-}
release=${KERNELRELEASE:-}

[ -s "$build/initramfs.cpio.gz" ] || {
	echo "missing $build/initramfs.cpio.gz; package the image first" >&2
	exit 1
}
make_args=(-C "$src" O="$build" ARCH=arm CROSS_COMPILE="$cross")
[ -z "$release" ] || make_args+=(KERNELRELEASE="$release")

"$src/scripts/config" --file "$build/.config" \
	--set-str CONFIG_INITRAMFS_SOURCE "$build/initramfs.cpio.gz"
make "${make_args[@]}" olddefconfig
make "${make_args[@]}" -j"${JOBS:-$(nproc)}" zImage dtbs
cat "$build/arch/arm/boot/zImage" \
	"$build/arch/arm/boot/dts/qcom/$dtb_name.dtb" > "$out"
sha256sum "$out"
