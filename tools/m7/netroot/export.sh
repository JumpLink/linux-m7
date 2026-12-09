#!/usr/bin/env bash
# Serve the M7 network root from this workstation over NFSv3.
#
# Everything runs unprivileged: unfsd lives in a rootless container whose user
# namespace makes it uid 0, so it can still switch to the uid of each NFS
# request while the host never needs root. The USB link is configured through
# NetworkManager, keyed on the gadget identity rather than on a device name.
#
# With "install", a systemd user service serves the export and starts it again
# after a crash or a reboot of this workstation; start, watch and stop then go
# through that service.
#
# Usage: netroot/export.sh {populate|start|watch|stop|status|serve|install|uninstall}
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
volume=${M7_ROOTFS_VOLUME:-m7root}
image=${M7_ROOTFS_IMAGE:-localhost/m7-rootfs:probe132}
unfs_image=${M7_UNFS_IMAGE:-localhost/m7-unfs3:local}
workdir=${M7_NETROOT_DIR:-/tmp/opencode/m7-netroot}
host_ip=${M7_USB_HOST_IP:-10.7.0.1}
nfs_port=${M7_NFS_PORT:-20490}
mount_port=${M7_NFS_MOUNT_PORT:-20048}
connection=${M7_NETROOT_CONNECTION:-m7-usb}
# The gadget keeps the descriptor identity of the kernel's g_serial so the
# console tooling still finds it; the netdev therefore carries the same model.
gadget_model=${M7_GADGET_MODEL:-Gadget_Serial_v2.4}
unit=m7-netroot.service
unit_file=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$unit

die() { echo "$*" >&2; exit 1; }

# Serving needs only unfsd: the root lives in the volume, and the rootfs image
# is needed again only to populate an empty one.
require_unfs_image() {
	podman image exists "$unfs_image" || die "missing unfs3 image $unfs_image (build tools/m7/netroot/Containerfile.unfs3)"
}

populate() {
	require_unfs_image
	podman image exists "$image" || die "missing rootfs image $image (build tools/m7/netroot/Containerfile.rootfs)"
	if [ "$(podman volume inspect "$volume" --format '{{.Mountpoint}}' 2>/dev/null | wc -l)" -eq 0 ]; then
		podman volume create "$volume" >/dev/null
	fi
	if [ -e "$(podman volume inspect "$volume" --format '{{.Mountpoint}}')/etc/os-release" ]; then
		echo "$volume already holds a rootfs; remove it first to repopulate"
		return 0
	fi
	podman rm -f m7rootfs-export >/dev/null 2>&1 || true
	podman create --name m7rootfs-export "$image" >/dev/null
	podman export m7rootfs-export |
		podman run --rm -i -v "$volume:/export" "$image" tar -C /export -xf -
	podman rm m7rootfs-export >/dev/null
	echo "populated $volume from $image"
}

netdev() {
	local d model
	for d in /sys/class/net/*; do
		model=$(udevadm info -q property -p "$d" 2>/dev/null | sed -n 's/^ID_MODEL=//p')
		if [ "$model" = "$gadget_model" ]; then
			echo "${d##*/}"
			return 0
		fi
	done
	return 1
}

configure_netdev() {
	local dev=$1 current
	current=$(nmcli -g connection.interface-name connection show "$connection" 2>/dev/null || true)
	if [ -n "$current" ] && [ "$current" != "$dev" ]; then
		nmcli connection delete "$connection" >/dev/null
		current=
	fi
	if [ -z "$current" ]; then
		nmcli connection add type ethernet con-name "$connection" ifname "$dev" \
			ipv4.method manual ipv4.addresses "$host_ip/24" ipv6.method disabled \
			connection.autoconnect yes connection.zone trusted >/dev/null
	fi
	nmcli connection up "$connection" >/dev/null
	echo "configured $dev as $host_ip/24"
}

prepare_exports() {
	require_unfs_image
	mkdir -p "$workdir"
	chmod 0777 "$workdir"
	printf '/export (rw,no_root_squash,insecure)\n' > "$workdir/exports"
}

# unfsd's own -d keeps it in the foreground, as the container's main process.
run_unfsd() {
	podman run -d --replace --name m7-unfsd --network=host "$@" \
		-v "$volume:/export" -v "$workdir:/srv:z" \
		"$unfs_image" unfsd -d -e /srv/exports -i /srv/unfsd.pid \
		-n "$nfs_port" -m "$mount_port" -t -p -l "$host_ip"
}

service_installed() {
	systemctl --user is-enabled --quiet "$unit" 2>/dev/null
}

start_unfsd() {
	if service_installed; then
		systemctl --user restart "$unit"
	else
		prepare_exports
		run_unfsd >/dev/null
	fi
	sleep 1
	podman ps --filter name=m7-unfsd --format '{{.Status}}' | grep -q Up ||
		die "unfsd did not stay up: $(podman logs m7-unfsd 2>&1 | tail -n 3)"
	echo "serving $volume on $host_ip:$nfs_port (mountd $mount_port)"
}

stop() {
	if service_installed; then
		systemctl --user stop "$unit"
	fi
	podman rm -f m7-unfsd >/dev/null 2>&1 || true
	echo stopped
}

# The service's main process. It waits for the phone as long as it takes,
# because unfsd binds to the link's address and needs it to exist. The OOM
# killer took the container down once (2026-12-04) and the phone froze on its
# network root until someone noticed; systemd now starts it again.
serve() {
	local dev
	until dev=$(netdev); do sleep 2; done
	configure_netdev "$dev"
	until ip -o -4 addr show dev "$dev" | grep -q " $host_ip/"; do sleep 1; done
	prepare_exports
	run_unfsd --rm --cgroups=split --sdnotify=conmon >/dev/null
}

install_service() {
	require_unfs_image
	mkdir -p "$(dirname "$unit_file")"
	cat > "$unit_file" <<EOF
[Unit]
Description=HTC One M7 network root (unfsd on the USB link)
Documentation=file://$(dirname "$(dirname "$(dirname "$here")")")/docs/m7-netroot.md

[Service]
Type=notify
NotifyAccess=all
Environment=M7_ROOTFS_VOLUME=$volume
Environment=M7_ROOTFS_IMAGE=$image
Environment=M7_UNFS_IMAGE=$unfs_image
Environment=M7_NETROOT_DIR=$workdir
Environment=M7_USB_HOST_IP=$host_ip
Environment=M7_NFS_PORT=$nfs_port
Environment=M7_NFS_MOUNT_PORT=$mount_port
Environment=M7_NETROOT_CONNECTION=$connection
Environment=M7_GADGET_MODEL=$gadget_model
ExecStart=$here/export.sh serve
ExecStop=/usr/bin/podman rm -f --ignore m7-unfsd
Restart=always
RestartSec=5
TimeoutStartSec=infinity

[Install]
WantedBy=default.target
EOF
	systemctl --user daemon-reload
	systemctl --user enable "$unit" >/dev/null
	echo "installed $unit_file"
	echo "enabled; it starts with your session (loginctl enable-linger to start at boot)"
}

uninstall_service() {
	systemctl --user disable --now "$unit" >/dev/null 2>&1 || true
	rm -f "$unit_file"
	systemctl --user daemon-reload
	echo "removed $unit"
}

status() {
	local dev
	dev=$(netdev || true)
	echo "netdev=${dev:-absent}"
	echo "addr=$(ip -o -4 addr show ${dev:-lo} 2>/dev/null | sed -n 's/.*inet \([0-9.]*\/[0-9]*\).*/\1/p')"
	podman ps --filter name=m7-unfsd --format 'unfsd={{.Status}}' || true
	echo "service=$(systemctl --user is-active "$unit" 2>/dev/null || true)"
	echo "listening=$(ss -lnt 2>/dev/null | grep -c ":$nfs_port\\b")"
}

watch() {
	local dev deadline=$((SECONDS + ${M7_WATCH_SECONDS:-900}))
	while [ "$SECONDS" -lt "$deadline" ]; do
		if dev=$(netdev); then
			configure_netdev "$dev"
			start_unfsd
			echo "ready: ${M7_NFSROOT:-$host_ip:/export}"
			return 0
		fi
		sleep 0.5
	done
	die "no $gadget_model netdev appeared"
}

case "${1:-}" in
populate) populate ;;
start)
	dev=$(netdev) || die "no $gadget_model netdev; plug the phone in first"
	configure_netdev "$dev"
	start_unfsd
	;;
watch) watch ;;
stop) stop ;;
status) status ;;
serve) serve ;;
install) install_service ;;
uninstall) uninstall_service ;;
*) die "usage: $0 {populate|start|watch|stop|status|serve|install|uninstall}" ;;
esac
