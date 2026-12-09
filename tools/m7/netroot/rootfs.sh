#!/usr/bin/env bash
# Inspect and edit the M7 network-root volume.
#
# The volume is owned by the user namespace of the rootless container that
# exported it, so the host user cannot read or write it directly. Every
# operation therefore runs inside a container with the volume at /rootfs.
#
# Usage: netroot/rootfs.sh {populate|run <command...>|put <src> <dst>|get <src>|
#                          modules <modroot>|firmware <dir>}
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
volume=${M7_ROOTFS_VOLUME:-m7root}
# Any image with sh, tar and cp edits the volume. The unfs3 image is the one
# the export needs anyway; the ARM rootfs image may be gone once the volume
# holds the root, and depmod runs on the host.
image=${M7_TOOL_IMAGE:-${M7_UNFS_IMAGE:-localhost/m7-unfs3:local}}

die() { echo "$*" >&2; exit 1; }

case "${1:-}" in
populate) exec "$here/export.sh" populate ;;
run)
	shift
	[ $# -ge 1 ] || die "usage: $0 run <command...>"
	exec podman run --rm -v "$volume:/rootfs" "$image" "$@"
	;;
put)
	[ $# -eq 3 ] || die "usage: $0 put <src> <dst>"
	src=$(realpath "$2")
	dir=$(mktemp -d)
	trap 'rm -rf "$dir"' EXIT
	cp "$src" "$dir/payload"
	chmod 0644 "$dir/payload"
	podman run --rm -v "$volume:/rootfs" -v "$dir:/in:z" "$image" \
		sh -c 'mkdir -p "$(dirname "$1")" && cp /in/payload "$1" && chmod 0755 "$1"' \
		sh "$3"
	;;
get)
	[ $# -eq 2 ] || die "usage: $0 get <src>"
	podman run --rm -v "$volume:/rootfs" "$image" cat "$2"
	;;
modules)
	# The modules belong to a kernel build, not to the image: install the
	# modules_install tree of the build that is flashed, replacing that release.
	[ $# -eq 2 ] || die "usage: $0 modules <modroot>"
	base=$(realpath "$2")/lib/modules
	releases=("$base"/*/)
	[ ${#releases[@]} -eq 1 ] && [ -d "${releases[0]}kernel" ] ||
		die "expected exactly one kernel release under $base"
	release=$(basename "${releases[0]}")
	tar -C "$base" --exclude="$release/build" --exclude="$release/source" -cf - "$release" |
		podman unshare sh -c '
			set -e
			rootfs=$(podman volume inspect "$1" --format "{{.Mountpoint}}")
			rm -rf "$rootfs/usr/lib/modules/$2"
			mkdir -p "$rootfs/usr/lib/modules"
			tar -C "$rootfs/usr/lib/modules" --no-same-owner -xf -
			depmod -b "$rootfs" "$2"
			echo "installed $(find "$rootfs/usr/lib/modules/$2" -name "*.ko*" | wc -l) modules for $2"
		' sh "$volume" "$release"
	;;
firmware)
	# Adds to /usr/lib/firmware; holds device files such as the WLAN NVRAM,
	# which stay in the local volume only.
	[ $# -eq 2 ] || die "usage: $0 firmware <dir>"
	tar -C "$(realpath "$2")" -cf - . |
		podman run --rm -i -v "$volume:/rootfs" "$image" sh -c '
			set -e
			mkdir -p /rootfs/usr/lib/firmware
			tar -C /rootfs/usr/lib/firmware --no-same-owner -xf -
			find /rootfs/usr/lib/firmware -type f | sed "s|^/rootfs||"
		'
	;;
*) die "usage: $0 {populate|run|put|get|modules|firmware}" ;;
esac
