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
M7_NETROOT=1 ./tools/m7/build.sh build/m7                # mount and prove only
M7_NETROOT=1 M7_NETROOT_SWITCH=1 ./tools/m7/build.sh build/m7
```

- `M7_NETROOT=1` adds the NCM function and writes `/m7-netroot` with the export,
  the mount options and the phone address.
- `M7_NETROOT_SWITCH=1` is the second, independent opt-in and writes
  `/m7-netroot-switch`. Only that image hands PID 1 over; without it the
  initramfs mounts, proves and stays. Mounting never implies handing over.

The probe runs **after** `M7_READY_END` and in the background: PID 1 waits for it
at most 60 s and starts the maintenance shell regardless. Every network call is
bounded (`timeout 15` around the mount, `timeout 20` around the read and the
chroot). The evidence then arrives as a second block:

```
M7_NETROOT_BEGIN
M7_NETROOT_ROOT=10.7.0.1:/export
M7_NETROOT_OPTS=addr=10.7.0.1,vers=3,...
M7_NETROOT_USB0=yes
M7_NETROOT_ADDR=10.7.0.2/24
M7_NETROOT_CARRIER=1
M7_NETROOT_MOUNT=ok
M7_NETROOT_OSRELEASE=PRETTY_NAME="Debian GNU/Linux 13 (trixie)"
M7_NETROOT_INIT=yes
M7_NETROOT_READ=0
M7_NETROOT_CHROOT=0
M7_NETROOT_SYSTEMD=systemd 257 (257.13-1~deb13u1)
M7_NETROOT_SWITCH=no
M7_NETROOT_END
M7_NETROOT_TIMEOUT=no
M7_NETROOT_RC=2
```

`READ` and `CHROOT` are exit statuses, not text: the chroot's stdout goes to
whatever console the panel shell opens, and a write to `/dev/fb0` would be
visible on the panel. The KMS smoke test owns the display, so the probe only
tests for the node. `RC` is 0 for "handover requested", 2 for "mounted, no
handover", 1 for "failed", 124 for "still busy after the bound".

The probe writes nothing into the export. It is shared state that every boot and
every test image sees, so a probe that edits it turns one boot's experiment into
the next boot's starting point.

## Why the banner comes first

Probe 136 hung in exactly the opposite arrangement. The probe ran inside the
`{ ... } > /dev/ttyGS0` banner block, the export stopped answering in the mount,
and PID 1 sat there forever. The host saw a gadget that enumerated and a console
that echoed keystrokes but executed nothing — the line discipline echoes whether
or not anyone reads. Nothing was recoverable over USB, and the boot had to be
power-cycled into HBOOT.

## The 132/133 reboot loop, and why switch_root is the wrong tool

Probes 132 and 133 mounted the export, reached `SWITCH=yes`, and then rebooted
~17 times in 300 s without printing a single `M7_SWITCH_*` line. The pstore of
that boot (read during probe 134) ends with:

```
Kernel panic - not syncing: Attempted to kill init! exitcode=0x00007f00
CPU: 0 UID: 0 PID: 1 Comm: init
```

`0x7f00` is exit 127, "not found", and `Comm: init` is the initramfs script
itself. `/bin` carries no `switch_root` link, so BusyBox resolved the applet
through `/proc/self/exe` — and that handover moved `/proc` into the new root
*before* the exec. With `/proc/self/exe` gone the shell could not find the
applet, PID 1 exited and the kernel panicked.

Naming the binary fixed that and exposed the deeper problem. Probe 139 called
`/bin/busybox switch_root`, and the applet still refused. This root is
`/dev/ram0`, an **initrd ramdisk**, not the rootfs/ramfs that `switch_root`
expects — BusyBox's own source says so:

```
if (stfs.f_type != RAMFS_MAGIC && stfs.f_type != TMPFS_MAGIC)
    bb_simple_error_msg_and_die("root filesystem is not ramfs/tmpfs");
```

and its notes add: "If you're *not* running out of init_ramfs (if for example
you're using initrd instead), you probably shouldn't use switch_root because
it's the wrong tool." Its failure leaves the fallback shell without `/dev`
(moved away), so the shell loop could not even open `/dev/ttyGS0`, and the
HBOOT watchdog reset the phone a few seconds later — a reset loop, not a panic.

The handover therefore does what `switch_root` does, minus the assumptions:

```sh
for dir in proc sys dev; do
	mkdir -p "/newroot/$dir"
	mount --bind "/$dir" "/newroot/$dir"
done
/bin/busybox chroot /newroot /sbin/init
```

Bind, do not move: the initramfs keeps its `/dev`, so a failed handover still
logs and still has a console. `chroot` keeps PID 1 as PID 1, and systemd's
re-exec of `/proc/self/exe` lands on the new root's `/proc` — the real
`/lib/systemd/systemd` this time. Verified by hand on probe 139: with the export
mounted and the three binds in place, `chroot /newroot /sbin/init` ran and
stayed alive until `timeout` killed it at 10 s.

Two earlier explanations are withdrawn:

- "systemd 257's `getopt()` skips `argv[0]`": `getopt()` never looks at
  `argv[0]`, every Debian boots through the `/sbin/init` symlink, and the string
  `required argument missing` exists in no binary of this rootfs.
- Probe 137's `/sbin/init` wrapper: it wrote into the shared export, was not
  idempotent, and was aimed at the wrong layer.

## What the chroot test can and cannot show

With PID 1 alive, `chroot /newroot /lib/systemd/systemd --version` prints
`systemd 257 (257.13-1~deb13u1)` and exits 0, while `--system` exits 1 without a
byte on the console: systemd re-executes `/proc/self/exe` when it becomes PID 1,
and in a chroot that path is still the initramfs BusyBox. The chroot therefore
proves the tree and the loader, never the init. It is a smoke test, not a
prediction of the handover.

## Addresses and limits

| Item | Value |
|---|---|
| phone | `10.7.0.2/24` on `usb0` |
| workstation | `10.7.0.1/24`, NetworkManager profile `m7-usb` |
| export | `10.7.0.1:/export` |
| NFS | TCP 20490, mountd TCP 20048, `vers=3,nolock` |
| server access | `rw,no_root_squash,insecure` |

The default mount options are `soft,timeo=50,retrans=5`. A `hard` mount blocks
the caller in the kernel for as long as the wire is down, and a root that hangs
is worse than one that returns `EIO`: with systemd as PID 1 a frozen root costs
a power cycle. `M7_NFSOPTS` overrides this, and the probe bounds every call
either way.

`addr=10.7.0.1` is not decoration. The kernel NFS client resolves no names of
its own, so `mount(2)` with text options returns `EINVAL` until the server
address is present — normally `mount.nfs` adds it after a lookup. Without it the
error is `-22` with no other clue in dmesg. `build.sh` prefixes it from the
export hostname and leaves a caller-provided `addr=` alone.

The rootfs volume carries no kernel modules and no WLAN firmware. Display and
panel drivers load from the initramfs before the handover, which is enough for
the KMS tests; a rootfs that also loads WLAN modules needs
`/lib/modules/$(uname -r)` copied into the volume and `depmod` run inside it.
