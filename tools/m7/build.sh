#!/usr/bin/env bash
set -euo pipefail

# Build a first-boot mainline image for the HTC One M7 (m7ul).
# Usage: BUSYBOX=/path/to/static-arm-busybox ./tools/m7/build.sh [build-dir]
# SKIP_KERNEL_BUILD=1 packages existing kernel artifacts; SKIP_READER_BUILD=1
# reuses prebuilt ARM helpers when the cross compiler is unavailable on the host.
# M7_FIRMWARE_DIR optionally supplies an unpacked brcmfmac4335-sdio.bin and NVRAM.
# M7_WIFI_TOOLS_DIR adds static ARM wpa_supplicant, wpa_cli and iw binaries.
# M7_AUTOLOAD_DISPLAY=1 loads display/panel modules in the background after the
# ACM shell is ready; the default keeps the manual module loader.
# M7_NETROOT=1 adds the USB NCM function and the network-root coordinates;
# M7_NETROOT_SWITCH=1 additionally hands PID 1 over to that root once it
# answers. The two are independent on purpose: mounting never implies handing
# over, so a test image can prove the export without risking the boot.
# M7_WPA_SUPPLICANT_CONF optionally embeds a WPA configuration from outside
# this repository; its contents, path and hash never enter the build manifest.
# M7_COMPILE_ONLY=1 stops after the kernel and the ARM helpers, for a builder
# container without mkbootimg; a second run with SKIP_KERNEL_BUILD=1 and
# SKIP_READER_BUILD=1 packages them.

root=$(cd "$(dirname "$0")/../.." && pwd)
build=${1:-"$root/build/m7"}
busybox=${BUSYBOX:?Set BUSYBOX to a statically linked ARMv7 BusyBox binary}
cross=${CROSS_COMPILE:-arm-linux-gnu-}
jobs=${JOBS:-$(nproc)}
firmware=${M7_FIRMWARE_DIR:-}
wifi_tools=${M7_WIFI_TOOLS_DIR:-}
wpa_config=${M7_WPA_SUPPLICANT_CONF:-}

tools=(cpio gzip python3 readelf realpath)
if [ "${M7_COMPILE_ONLY:-0}" != 1 ]; then
	tools+=(mkbootimg)
fi
if [ "${SKIP_READER_BUILD:-0}" != 1 ]; then
	tools+=("$cross"gcc)
fi
if [ "${SKIP_KERNEL_BUILD:-0}" != 1 ]; then
	tools+=(make)
fi
for tool in "${tools[@]}"; do
	command -v "$tool" >/dev/null || {
		echo "missing tool: $tool" >&2
		exit 1
	}
done

if ! readelf -h "$busybox" | grep -q 'Machine:.*ARM'; then
	echo "BUSYBOX is not an ARM binary: $busybox" >&2
	exit 1
fi
if readelf -l "$busybox" | grep -q 'INTERP'; then
	echo "BUSYBOX must be statically linked: $busybox" >&2
	exit 1
fi

root_path=$(realpath "$root")
if [ -n "$wpa_config" ]; then
	[ -n "$wifi_tools" ] || {
		echo "M7_WPA_SUPPLICANT_CONF requires M7_WIFI_TOOLS_DIR" >&2
		exit 1
	}
	[ -f "$wpa_config" ] || {
		echo "missing WPA configuration: $wpa_config" >&2
		exit 1
	}
	wpa_config=$(realpath "$wpa_config")
	case "$wpa_config" in
		"$root_path"/*)
			echo "M7_WPA_SUPPLICANT_CONF must live outside the repository" >&2
			exit 1
			;;
	esac
fi

cmdline=${M7_CMDLINE:-"console=tty0 console=ttyGS0 root=/dev/ram0 rw init=/init loglevel=7 ignore_loglevel"}
dtb_name=${M7_DTB:-qcom-apq8064-htc-m7ul}
base=0x80600000
kernel_offset=0x00008000
ramdisk_offset=${M7_RAMDISK_OFFSET:-0x04000000}

mkdir -p "$build"
if [ -n "$wpa_config" ]; then
	build_path=$(realpath "$build")
	case "$build_path" in
		"$root_path/build"|"$root_path/build"/*) ;;
		"$root_path"/*)
			echo "a credential-bearing image must build outside the repository or under build/" >&2
			exit 1
			;;
	esac
fi
if [ "${SKIP_READER_BUILD:-0}" != 1 ]; then
	"$cross"gcc -marm -nostdlib -static -O2 -Wall -Wextra \
		-fno-builtin -fno-stack-protector -Wl,-e,_start \
		-o "$build/readmem" "$root/tools/m7/readmem.c"
	"$cross"gcc -marm -nostdlib -static -O2 -Wall -Wextra \
		-fno-builtin -fno-stack-protector -Wl,-e,_start \
		-o "$build/reboot-bootloader" "$root/tools/m7/reboot_bootloader.c"
	"$cross"gcc -marm -nostdlib -static -O2 -Wall -Wextra \
		-fno-builtin -fno-stack-protector -Wl,-e,_start \
		-o "$build/m7-kexec" "$root/tools/m7/kexec_load.c"
	"$cross"gcc -marm -nostdlib -static -O2 -Wall -Wextra \
		-fno-builtin -fno-stack-protector -Wl,-e,_start \
		-o "$build/m7-rootmount" "$root/tools/m7/rootmount.c"
	"$cross"gcc -marm -nostdlib -static -O2 -Wall -Wextra \
		-fno-builtin -fno-stack-protector -Wl,-e,_start \
		-o "$build/m7-chroot-exec" "$root/tools/m7/chroot_exec.c"
else
	[ -x "$build/readmem" ] || {
		echo "missing prebuilt ARM reader: $build/readmem" >&2
		exit 1
	}
	[ -x "$build/reboot-bootloader" ] || {
		echo "missing prebuilt ARM reboot helper: $build/reboot-bootloader" >&2
		exit 1
	}
	[ -x "$build/m7-kexec" ] || {
		echo "missing prebuilt ARM kexec loader: $build/m7-kexec" >&2
		exit 1
	}
	[ -x "$build/m7-rootmount" ] || {
		echo "missing prebuilt ARM root mount helper: $build/m7-rootmount" >&2
		exit 1
	}
	[ -x "$build/m7-chroot-exec" ] || {
		echo "missing prebuilt ARM chroot exec helper: $build/m7-chroot-exec" >&2
		exit 1
	}
fi
if [ "${SKIP_KERNEL_BUILD:-0}" != 1 ]; then
	make -C "$root" O="$build" ARCH=arm CROSS_COMPILE="$cross" m7_defconfig
	if [ -n "${M7_CMDLINE:-}" ]; then
		"$root/scripts/config" --file "$build/.config" --set-str CONFIG_CMDLINE "$cmdline"
		make -C "$root" O="$build" ARCH=arm CROSS_COMPILE="$cross" olddefconfig
	fi
	make -C "$root" O="$build" ARCH=arm CROSS_COMPILE="$cross" -j"$jobs" zImage
	make -C "$root" O="$build" ARCH=arm CROSS_COMPILE="$cross" -j"$jobs" dtbs
	make -C "$root" O="$build" ARCH=arm CROSS_COMPILE="$cross" -j"$jobs" modules
	rm -rf "$build/modroot"
	make -C "$root" O="$build" ARCH=arm CROSS_COMPILE="$cross" \
		INSTALL_MOD_PATH="$build/modroot" INSTALL_MOD_STRIP=1 DEPMOD=true modules_install
fi
if [ "${M7_COMPILE_ONLY:-0}" = 1 ]; then
	echo "compiled into $build; package with SKIP_KERNEL_BUILD=1 SKIP_READER_BUILD=1"
	exit 0
fi
kernel=$build/arch/arm/boot/zImage
dtb=$build/arch/arm/boot/dts/qcom/$dtb_name.dtb
[ -s "$kernel" ] && [ -s "$dtb" ] && [ -s "$build/vmlinux" ] || {
	echo "missing kernel artifacts in $build" >&2
	exit 1
}
if grep -q '^CONFIG_AUTO_ZRELADDR=y' "$build/.config"; then
	echo "M7 requires CONFIG_AUTO_ZRELADDR=n; RAM starts at 0x80600000" >&2
	exit 1
fi
if ! grep -q '^CONFIG_PHYS_OFFSET=0x80600000$' "$build/.config"; then
	echo "M7 requires CONFIG_PHYS_OFFSET=0x80600000" >&2
	exit 1
fi
image=$build/arch/arm/boot/Image
[ -s "$image" ] || {
	echo "missing decompressed kernel image in $build" >&2
	exit 1
}
kernel_end=$((base + kernel_offset + $(stat -c %s "$image")))
ramdisk_addr=$((base + ramdisk_offset))
if (( ramdisk_addr < kernel_end + 0x100000 )); then
	echo "ramdisk at $ramdisk_offset overlaps the kernel; raise M7_RAMDISK_OFFSET" >&2
	exit 1
fi
# 1 = recovery magic, reboot = normal restart: a crashed test kernel then comes
# back as the flashed image instead of stopping in download mode.
if [ "${M7_EARLY_REBOOT_MODE:-0}" = 1 ]; then
	python3 "$root/tools/m7/patch_zimage_early_reboot.py" "$kernel"
elif [ "${M7_EARLY_REBOOT_MODE:-0}" = reboot ]; then
	python3 "$root/tools/m7/patch_zimage_early_reboot.py" --magic reboot "$kernel"
else
	python3 "$root/tools/m7/patch_zimage_early_reboot.py" --forbid-patched "$kernel"
fi
cat "$kernel" "$dtb" > "$build/zImage-dtb"

initramfs=$build/initramfs
rm -rf "$initramfs"
mkdir -p "$initramfs"/{bin,sbin,dev,proc,sys,config,run,tmp,root,usr/bin,etc}
cp "$busybox" "$initramfs/bin/busybox"
for applet in sh mount mkdir ls head tail sleep ln echo cat uname dmesg hostname poweroff reboot grep tr cut sed awk ip ifconfig route udhcpc ping wget nc insmod lsmod rmmod dd umount chroot; do
	ln -s busybox "$initramfs/bin/$applet"
done

# udhcpc needs a script: it applies the address, route and resolv.conf that the
# lease carries. Without it a lease is obtained but nothing is configured.
mkdir -p "$initramfs/usr/share/udhcpc"
cat > "$initramfs/usr/share/udhcpc/default.script" <<'SCRIPT'
#!/bin/sh
case "$1" in
bound|renew)
	ip addr flush dev "$interface"
	ip addr add "$ip/$mask" dev "$interface"
	ip route add default via "$router" dev "$interface"
	: > /etc/resolv.conf
	for server in $dns; do
		echo "nameserver $server" >> /etc/resolv.conf
	done
	;;
esac
SCRIPT
chmod 0755 "$initramfs/usr/share/udhcpc/default.script"
install -m 0755 "$root/tools/m7/initramfs/init" "$initramfs/init"
install -m 0755 "$build/reboot-bootloader" "$initramfs/bin/reboot-bootloader"
install -m 0755 "$build/m7-kexec" "$initramfs/bin/m7-kexec"
install -m 0755 "$build/m7-rootmount" "$initramfs/bin/m7-rootmount"
install -m 0755 "$build/m7-chroot-exec" "$initramfs/bin/m7-chroot-exec"
if [ "${M7_DIAGNOSTIC_REBOOT:-0}" = 1 ]; then
	: > "$initramfs/m7-diag-reboot"
fi
if [ "${M7_WATCHDOG_PET:-0}" = 1 ]; then
	: > "$initramfs/m7-wdt-pet"
fi
# Display and panel drivers are modules so a bad probe cannot stop the first-boot
# shell: load them by hand with m7-modules-load once the console is up, or opt in
# to a background load after the maintenance console is ready.
if [ -d "$build/modroot" ]; then
	# The gadget modules are only there for the g_serial emergency fallback;
	# they are requested per config so an image built from a defconfig that
	# still links g_serial in does not fail here.
	module_roots=(msm panel_htc_m7ul)
	if grep -q '^CONFIG_USB_G_SERIAL=m$' "$build/.config"; then
		module_roots+=(g_serial)
	fi
	python3 "$root/tools/m7/modorder.py" "$build/modroot" "$initramfs/lib/modules" "${module_roots[@]}"
	install -m 0755 "$root/tools/m7/initramfs/m7-modules-load" "$initramfs/bin/m7-modules-load"
fi
if [ "${M7_AUTOLOAD_DISPLAY:-0}" = 1 ]; then
	: > "$initramfs/m7-autoload-display"
fi
# A network root is opt-in: the image carries the export coordinates and the
# phone address, the initramfs decides at boot whether the export answers.
if [ "${M7_NETROOT:-0}" = 1 ]; then
	# One source for the marker file and the build manifest: a default that
	# only reaches the image would leave the manifest lying about the export.
	nfsroot=${M7_NFSROOT:-10.7.0.1:/export}
	# soft, not hard: on a USB link that disappears a hard mount blocks the
	# caller in the kernel forever, and a root that hangs is worse than one
	# that returns EIO. The probe bounds every call anyway.
	nfsopts=${M7_NFSOPTS:-vers=3,tcp,port=20490,mountport=20048,nolock,rsize=32768,wsize=32768,soft,timeo=50,retrans=5}
	usb_ip=${M7_USB_IP:-10.7.0.2/24}
	# mount.nfs resolves the server and passes addr=; the kernel resolves
	# nothing on its own and rejects text options without a server address
	# ("mount program didn't pass remote address", EINVAL).
	case ",$nfsopts," in
	*,addr=*) ;;
	*) nfsopts="addr=${nfsroot%%:*},$nfsopts" ;;
	esac
	printf 'root %s\nopts %s\nip %s\n' \
		"$nfsroot" "$nfsopts" "$usb_ip" > "$initramfs/m7-netroot"
	# The switch_root is a second, independent opt-in. 132/133 mounted and
	# rebooted in a loop before a single handover line was printed, so a test
	# image can prove the export without risking the loop.
	if [ "${M7_NETROOT_SWITCH:-0}" = 1 ]; then
		: > "$initramfs/m7-netroot-switch"
	fi
fi
printf 'root:x:0:0:root:/root:/bin/sh\n' > "$initramfs/etc/passwd"
printf 'root:x:0:\n' > "$initramfs/etc/group"

if [ -n "$firmware" ]; then
	fw="$firmware/brcmfmac4335-sdio.bin"
	[ -f "$fw" ] || { echo "missing firmware: $fw" >&2; exit 1; }
	mkdir -p "$initramfs/lib/firmware/brcm"
	install -m 0644 "$fw" "$initramfs/lib/firmware/brcm/brcmfmac4335-sdio.bin"
	for name in brcmfmac4335-sdio.htc,m7ul.txt brcmfmac4335-sdio.txt; do
		if [ -f "$firmware/$name" ]; then
			install -m 0644 "$firmware/$name" "$initramfs/lib/firmware/brcm/$name"
		fi
	done
fi

rm -f "$build/wifi-tools.json"
if [ -n "$wifi_tools" ]; then
	config_args=()
	if [ -n "$wpa_config" ]; then
		config_args=("$wpa_config")
	fi
	python3 "$root/tools/m7/wifi_tools.py" install \
		"$wifi_tools" "$initramfs" "${config_args[@]}" > "$build/wifi-tools.json"
fi

(
	cd "$initramfs"
	find . -print0 | cpio --null -o -H newc 2>/dev/null | gzip -1
) > "$build/initramfs.cpio.gz"

mkbootimg \
	--kernel "$build/zImage-dtb" \
	--ramdisk "$build/initramfs.cpio.gz" \
	--base "$base" \
	--kernel_offset "$kernel_offset" \
	--ramdisk_offset "$ramdisk_offset" \
	--second_offset 0x00f00000 \
	--tags_offset 0x00000100 \
	--pagesize 2048 \
	--header_version 0 \
	--board m7 \
	--cmdline "$cmdline" \
	--output "$build/boot.img"

sha256sum "$build/boot.img" "$build/zImage-dtb" "$dtb" "$build/initramfs.cpio.gz" "$build/readmem" "$build/reboot-bootloader" "$build/m7-kexec" "$build/m7-rootmount" "$build/m7-chroot-exec" "$build/.config" > "$build/SHA256SUMS"
if [ -f "$build/wifi-tools.json" ]; then
	sha256sum "$build/wifi-tools.json" >> "$build/SHA256SUMS"
fi

python3 - "$build" "$root" "$cmdline" "$dtb_name" "$ramdisk_offset" \
	"${M7_EARLY_REBOOT_MODE:-0}" "${M7_DIAGNOSTIC_REBOOT:-0}" \
	"${M7_WATCHDOG_PET:-0}" "${M7_AUTOLOAD_DISPLAY:-0}" \
	"${M7_NETROOT:-0}" "${nfsroot:-}" "${nfsopts:-}" \
	"${M7_NETROOT_SWITCH:-0}" <<'PY'
import datetime
import hashlib
import json
import pathlib
import subprocess
import sys

build = pathlib.Path(sys.argv[1])
root = pathlib.Path(sys.argv[2])
cmdline = sys.argv[3]
dtb_name = sys.argv[4]
ramdisk_offset = sys.argv[5]
early_reboot_mode = sys.argv[6] == "1"
diagnostic_reboot = sys.argv[7] == "1"
watchdog_pet = sys.argv[8] == "1"
autoload_display = sys.argv[9] == "1"
netroot = sys.argv[10] == "1"
nfsroot = sys.argv[11]
nfsopts = sys.argv[12]
netroot_switch = sys.argv[13] == "1"
wifi_tools_path = build / "wifi-tools.json"
wifi_tools = json.loads(wifi_tools_path.read_text()) if wifi_tools_path.exists() else None

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

commit = subprocess.run(
    ["git", "-C", str(root), "rev-parse", "HEAD"],
    check=True, text=True, capture_output=True,
).stdout.strip()
dirty = bool(subprocess.run(
    ["git", "-C", str(root), "status", "--porcelain"],
    check=True, text=True, capture_output=True,
).stdout.strip())
release = (build / "include/config/kernel.release").read_text().strip()
manifest = {
    "schema": "jumplink.phone-kernel-build/v1",
    "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "device": {
        "manufacturer": "HTC",
        "model": "One M7",
        "codename": "m7ul",
        "soc": "qcom,apq8064",
    },
    "source": {"repository": "JumpLink/linux-m7", "commit": commit, "dirty": dirty},
    "kernel": {
        "release": release,
        "config_sha256": digest(build / ".config"),
        "vmlinux_sha256": digest(build / "vmlinux"),
    },
    "image": {
        "boot_sha256": digest(build / "boot.img"),
        "zimage_dtb_sha256": digest(build / "zImage-dtb"),
        "dtb": dtb_name,
        "dtb_sha256": digest(build / "arch/arm/boot/dts/qcom" / (dtb_name + ".dtb")),
        "initramfs_sha256": digest(build / "initramfs.cpio.gz"),
        "readmem_sha256": digest(build / "readmem"),
        "rootmount_sha256": digest(build / "m7-rootmount"),
        "chroot_exec_sha256": digest(build / "m7-chroot-exec"),
        "reboot_bootloader_sha256": digest(build / "reboot-bootloader"),
        "base": "0x80600000",
        "kernel_offset": "0x00008000",
        "ramdisk_offset": ramdisk_offset,
        "pagesize": 2048,
        "cmdline": cmdline,
        "debug_channel": "usb-acm",
        "early_reboot_mode": early_reboot_mode,
        "diagnostic_reboot": diagnostic_reboot,
        "watchdog_pet": watchdog_pet,
        "autoload_display": autoload_display,
        "netroot": netroot,
        "netroot_switch": netroot_switch if netroot else False,
        "nfsroot": nfsroot if netroot else None,
        "nfsopts": nfsopts if netroot else None,
    },
}
if wifi_tools is not None:
    manifest["image"]["wifi_tools"] = wifi_tools
(build / "build-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
PY

ls -lh "$build/boot.img" "$build/zImage-dtb" "$dtb" "$build/initramfs.cpio.gz" "$build/readmem" "$build/reboot-bootloader" "$build/build-manifest.json"
if [ -f "$build/wifi-tools.json" ]; then
	ls -lh "$build/wifi-tools.json"
fi
