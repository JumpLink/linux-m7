# Network root for the M7

The first-boot image carries only BusyBox. Testing a real desktop needs a real
userspace, and repartitioning the eMMC is the one change this port cannot take
back quickly. So the phone mounts a Debian armhf root from this workstation over
the USB cable, from inside the initramfs, before it hands PID 1 over.

Everything here runs without root on the workstation.

## Why these pieces

| Piece | Why not the obvious alternative |
|---|---|
| unfs3 in a rootless container | NFS-Ganesha in rootless Podman either cannot see the exported path or cannot register NFSv3 without rpcbind. unfs3 does a per-request `seteuid` only when it runs as uid 0 — inside a user namespace it is, and the host never needs root. |
| `mount(2)` from a static ARM helper | The kernel already has `CONFIG_NFS_FS`, `CONFIG_NFS_V3` and `CONFIG_NFS_V4` built in, but `CONFIG_ROOT_NFS` is absent. A helper that passes text options reaches the kernel's generic option parser, so no glibc, libtirpc or `mount.nfs` has to fit into the ramdisk. |
| configfs composite gadget (ACM + NCM) | `g_serial` used to be built in and owned the only UDC, which makes a second function impossible. It is now a module that only serves as the console fallback. |
| NFSv3 on TCP, high ports, `nolock` | No portmapper, no `rpc.statd`, no privileged source port on the workstation. |
| marker file in the initramfs | A missing or slow export then costs a delay, never the maintenance shell. |

## Build

```sh
podman build --platform linux/arm/v7 -t localhost/m7-rootfs:probe132 \
  -f tools/m7/netroot/Containerfile.rootfs tools/m7/netroot
podman build -t localhost/m7-unfs3:local \
  -f tools/m7/netroot/Containerfile.unfs3 tools/m7/netroot
```

The rootfs image is exported into a Podman volume. Do not mount that volume
directly: its files are owned by the container's user namespace, so every edit
goes through `tools/m7/netroot/rootfs.sh`.

```sh
tools/m7/netroot/export.sh populate
tools/m7/netroot/rootfs.sh run id          # root inside its own namespace
tools/m7/netroot/rootfs.sh put ./file /etc/file
```

The volume is derived data: `export.sh populate` rebuilds it from the image.

## Serve

```sh
tools/m7/netroot/export.sh watch     # waits for the gadget, configures the link
                                     # and starts unfsd; used around a boot
tools/m7/netroot/export.sh status
tools/m7/netroot/export.sh stop
```

`watch` finds the network interface by the gadget's `ID_MODEL`, never by name,
and creates the NetworkManager profile `m7-usb` with `10.7.0.1/24`. The NVIDIA
Tegra gadget uses the same driver but a different model, so it stays untouched.

Before a flash, prove the export answers:

```sh
python3 tools/m7/netroot/check.py 127.0.0.1 20048 20490 /export etc/debian_version
# netroot-export-ok
```

`check.py` speaks MOUNT and NFSv3 itself: MNT, GETATTR, LOOKUP and READ. It fails
with `status=13` when the export lacks `insecure`, which is exactly the mistake
that looks like a firewall problem.

## Boot

Build an image with the network-root coordinates and, separately, the handover:

```sh
M7_NETROOT=1 M7_NETROOT_BOOT=1 ./tools/m7/build.sh build/m7
```

- `M7_NETROOT=1` adds the NCM function and writes `/m7-netroot` with the export,
  the mount options and the phone address.
- `M7_NETROOT_BOOT=1` additionally writes `/m7-netroot-boot`. Without it the
  initramfs mounts the export, proves it with a chroot exec and a read, unmounts
  it and drops back to the maintenance shell.
- `M7_NETROOT_SWITCH=1` is the second, independent opt-in and writes
  `/m7-netroot-switch`. Only that image calls `switch_root`; without it the
  initramfs mounts, proves and stays. Probes 132/133 had `BOOT=1` and rebooted
  in a loop before printing a single `M7_SWITCH_*` line, so mounting must not
  imply handing over.

The probe reports inside the `M7_READY` banner, so the normal host capture keeps
working:

```
M7_NETROOT_USB0=yes
M7_NETROOT_ADDR=10.7.0.2/24
M7_NETROOT_CARRIER=1
M7_NETROOT_MOUNT=ok
M7_NETROOT_OSRELEASE=PRETTY_NAME="Debian GNU/Linux 13 (trixie)"
M7_NETROOT_INIT=yes
M7_NETROOT_READ=0
M7_NETROOT_CHROOT=0
M7_NETROOT_FB0=yes
M7_NETROOT_SWITCH=no
```

`READ` and `CHROOT` are exit statuses, not text: the chroot's stdout goes to
whatever console the panel shell opens, and a write to `/dev/fb0` would be
visible on the panel. The KMS smoke test owns the display, so the probe only
tests for the node.

## When the handover reboots instead

Probe 132 and 133 both reached `M7_READY_END` with `SWITCH=yes` and then
rebooted ~17 times in 300 s without printing a single `M7_SWITCH_*` line. With
`panic=5` the kernel reboots before the console drains, so the pstore is the
only witness and the banner cannot say where it died.

The next image therefore separates the two decisions (`M7_NETROOT_SWITCH=0`):
it mounts and proves the export and stays in the maintenance shell, where the
handover can be attempted by hand and its failure read directly.

The handover runs after `M7_READY_END`: `switch_root` moves `/proc`, `/sys` and
`/dev`, and systemd becomes PID 1. `M7_NETROOT_SWITCH=no` means the shell stays.

## The panic, found

Probe 134 stayed in the shell and made the cause visible without a handover:

```
Kernel panic - not syncing: Attempted to kill init! exitcode=0x00007f00
CPU: 0 UID: 0 PID: 1 Comm: init
```

`/sbin/init` is a symlink to `../lib/systemd/systemd`, and `switch_root` execs it
with argv identical to the initramfs shell's. systemd 257 on this rootfs exits
with `init: required argument missing.` in that position — verified by running
the same binary through `chroot(1)` with PID 1 still alive, where the failure
costs a log line instead of the boot. `chroot /newroot /sbin/init --version`
prints `systemd 257 (257.13-1~deb13u1)`, so the tree and the loader are fine.

The next probe therefore reports `M7_NETROOT_CHROOT` from `--version` and only
hands over when `/m7-netroot-switch` exists.

## What the chroot test can and cannot show

With PID 1 alive, `chroot /newroot /lib/systemd/systemd --version` prints
`systemd 257 (257.13-1~deb13u1)` and exits 0, while `--system` exits 1 without a
single byte on the console. That is not a broken rootfs: `switch_root` execs
`/sbin/init` with the same argv[0] string, and systemd 257's `getopt()` skips a
non-option argv[0], so it never sees the `--system` it needs. The handover is the
only place where that argument list is under our control, so the chroot can
prove the tree and the loader but never the init.

The handover therefore has to pass the option explicitly. `switch_root` execs
`/sbin/init` with argv[0] `/sbin/init`; a wrapper that execs the real binary
with `--system` fixes it without touching the rootfs:

```sh
exec switch_root /newroot /sbin/init --system
```

is not possible (switch_root takes the init path only), so the next probe
installs `/sbin/init` as a tiny static wrapper that execs
`/lib/systemd/systemd --system` and hands over to that.

## Addresses and limits

| Item | Value |
|---|---|
| phone | `10.7.0.2/24` on `usb0` |
| workstation | `10.7.0.1/24`, NetworkManager profile `m7-usb` |
| export | `10.7.0.1:/export` |
| NFS | TCP 20490, mountd TCP 20048, `vers=3,nolock` |
| server access | `rw,no_root_squash,insecure` |

The mount uses `hard`, so the phone stalls instead of continuing on a broken
wire. That is deliberate for a root filesystem; the initramfs path is protected
by the marker file and by the banner.

`addr=10.7.0.1` is not decoration. The kernel NFS client resolves no names of
its own, so `mount(2)` with text options returns `EINVAL` until the server
address is present — normally `mount.nfs` adds it after a lookup. Without it the
error is `-22` with no other clue in dmesg. `build.sh` prefixes it from the
export hostname and leaves a caller-provided `addr=` alone.

The rootfs volume carries no kernel modules and no WLAN firmware. Display and
panel drivers load from the initramfs before the handover, which is enough for
the KMS tests; a rootfs that also loads WLAN modules needs
`/lib/modules/$(uname -r)` copied into the volume and `depmod` run inside it.
