#!/usr/bin/env bash
# Inspect and edit the M7 network-root volume.
#
# The volume is owned by the user namespace of the rootless container that
# exported it, so the host user cannot read or write it directly. Every
# operation therefore runs inside a container with the volume at /rootfs.
#
# Usage: netroot/rootfs.sh {populate|run <command...>|put <src> <dst>|get <src>}
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
volume=${M7_ROOTFS_VOLUME:-m7root}
image=${M7_ROOTFS_IMAGE:-localhost/m7-rootfs:probe132}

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
*) die "usage: $0 {populate|run|put|get}" ;;
esac
