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

Once populated, the volume no longer needs the rootfs image: serving needs only
the unfs3 image, and `rootfs.sh` edits the volume with that image and with
`podman unshare` on the host (`depmod`). An image prune therefore costs a
rebuild only when the volume has to be populated again.

## Serve

```sh
tools/m7/netroot/export.sh install   # once: systemd user service m7-netroot
tools/m7/netroot/export.sh status
tools/m7/netroot/export.sh start     # restarts the service
tools/m7/netroot/export.sh stop
```

The service waits for the gadget, configures the link and runs unfsd in the
foreground under `Restart=always`. It exists because on 2026-12-04 the host's
OOM killer took the container down and the phone hung on its network root
until someone noticed. It starts with the user session; `loginctl
enable-linger` would start it at boot without a login. `uninstall` removes it,
and without it `start`, `watch` and `stop` run the container directly as
before.

unfsd aborts with `euid/egid switching failed` when it cannot take on the uid
or gid of a request. That happened once, while the phone reconnected a stale
mount; every id in the rootfs lies inside the rootless user namespace, so the
cause is still open. The service starts it again within five seconds.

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
M7_NETROOT_INIT_OK=yes
M7_NETROOT_SWITCH=no
M7_NETROOT_END
M7_NETROOT_TIMEOUT=no
M7_NETROOT_RC=2
```

`READ` and `CHROOT` are exit statuses; the chroot's own output stays in
`/tmp` inside the initramfs, and only its first line is echoed. Nothing the
probe does reaches the panel: a write to `/dev/fb0` would be visible there, and
the KMS smoke test owns the display. `RC` is 0 for "handover requested", 2 for
"mounted, no handover", 1 for "failed", 124 for "still busy after the bound".

The probe writes nothing into the export. It is shared state that every boot and
every test image sees, so a probe that edits it turns one boot's experiment into
the next boot's starting point.

## Kernel modules and firmware: driver fixes without HBOOT

The volume carries the modules of the flashed kernel and the firmware it needs:

```sh
tools/m7/netroot/rootfs.sh modules <build>/modroot   # modules_install tree, runs depmod
tools/m7/netroot/rootfs.sh firmware <dir>            # adds to /usr/lib/firmware
```

`modules` replaces the whole release directory, so it must come from the build
that is flashed (same `uname -r`). `firmware` may add device files such as the
WLAN NVRAM; those stay in the local volume and never go into git.

When `/newroot/usr/lib/modules/$(uname -r)/modules.dep` exists, the initramfs
skips its own `m7-modules-load` and udev in the new root loads `msm` and the
panel through their OF aliases (`M7_NETROOT_MODULES=newroot` on the console).
Without it the initramfs copies load as before (`M7_NETROOT_MODULES=initramfs`).
The initramfs copy used to win even when the volume had a newer one (probe 146),
so every display fix cost a flash through HBOOT and a key press on the phone.

A display driver fix is now one loop without touching the phone:

```sh
make -C <src> O=<build> ARCH=arm CROSS_COMPILE=arm-linux-gnu- \
  M=<src>/drivers/gpu/drm/msm MO=<build>/drivers/gpu/drm/msm modules
arm-linux-gnu-strip --strip-debug -o msm.ko <build>/drivers/gpu/drm/msm/msm.ko
tools/m7/netroot/rootfs.sh put msm.ko \
  /rootfs/usr/lib/modules/<release>/kernel/drivers/gpu/drm/msm/msm.ko
tools/m7/netroot/rootfs.sh run chmod 0644 \
  /rootfs/usr/lib/modules/<release>/kernel/drivers/gpu/drm/msm/msm.ko
```

then a SysRq crash restart (next section). The module has to match the
flashed kernel's release and configuration; changes outside modules still need
a new boot image.

## Why the banner comes first

Probe 136 hung in exactly the opposite arrangement. The probe ran inside the
`{ ... } > /dev/ttyGS0` banner block, the export stopped answering in the mount,
and PID 1 sat there forever. The host saw a gadget that enumerated and a console
that echoed keystrokes but executed nothing — the line discipline echoes whether
or not anyone reads. Nothing was recoverable over USB, and the boot had to be
power-cycled into HBOOT.

## The command line has ~14 bytes of headroom left

HBOOT keeps an "active cmdline" and refuses to boot when it passes 1024 bytes.
Probe 141 added three `systemd.*` arguments (69 bytes) and the bootloader
answered `Active cmdline overflow! (1079 Bytes)` instead of starting the kernel.
The unchanged image measures 1010 by that count — the 149-byte `cmdline` from
the boot image plus ~861 bytes HBOOT adds itself. So the boot image's command
line is effectively full.

Debug switches therefore belong in the rootfs. The systemd log routing for the
first handover boots lives in `/etc/systemd/system.conf.d/m7-bringup.conf`
(`LogTarget=kmsg`), not on the kernel command line.

## Rebooting the phone: crash it on purpose

A clean warm reset from Linux does not boot Linux again. `reboot` without `-f`
only signals PID 1 and does nothing when PID 1 is the init script; `reboot -f`
and `reboot-bootloader` both land the phone in the Qualcomm QDL loader
(`05c6:9008`) instead of HBOOT or Linux.

The kernel's own restart after a panic does boot Linux, every time so far
(probes 143 and 144, the hung-task panic, the watchdog). So the reliable warm
reboot is a deliberate crash, which also leaves the boot in the pstore:

```sh
sync; echo c > /proc/sysrq-trigger    # panic=5: Linux is back on USB in ~14 s
```

Measured on probe 144 from the initramfs shell: gadget gone at +0 s, back at
+14 s, handover and `systemctl is-system-running` = `running` after that. It
only works while Linux runs; in HBOOT the paths are:

- `fastboot continue` — refused (`FAILED (remote: 'not allowed')`).
- HBOOT menu "REBOOT" — booted Linux on 2026-12-02 after the probe 144 flash,
  where earlier attempts had ended in QDL or HBOOT. Not yet reproducible enough
  to rely on; `fastboot reboot` is the remote equivalent and still untested
  after a fresh flash.
- Cold start — hold Power ~15 s until the phone is off, then hold Power again
  for a few seconds; a short press does not start it.

To get into fastboot from a running Linux, set HBOOT's bootloader reason
before the crash (the panic path does not overwrite it):

```sh
busybox devmem 0x2A03FF00 32 0x77665500; echo c > /proc/sysrq-trigger
```

The phone stops in fastboot, and `fastboot reboot` brings Linux back. The
bench does both: `m7_restart how=bootloader`, then `how=fastboot_reboot`.

A handover that crashes loops by itself, because each panic boots Linux again.
Stopping the NFS export on the host breaks the loop: the probe's mount fails,
the gate keeps the initramfs shell, and the pstore holds the crashed boot.
Start the export again afterwards to let the next crash run the handover.

## The host's ModemManager probes the console for ~30 s

Every time the gadget enumerates, ModemManager opens `ttyACM*` exclusively and
sends AT commands into the shell for about 30 s (`probe step: done`, then
`Failed to find primary AT port`). Until it gives up, opening the tty fails with
`EBUSY`, and its keystrokes show up as `^C` and stray lines in the console. The
cure is a host udev rule, which needs root once:

```
# /etc/udev/rules.d/70-m7-gadget-no-modemmanager.rules
ATTRS{idVendor}=="0525", ATTRS{idProduct}=="a4a7", ENV{ID_MM_DEVICE_IGNORE}="1"
```

Until it is installed, wait ~30 s after each enumeration before opening the
console.

## Why the handover uses chroot and not switch_root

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
it's the wrong tool."

The handover therefore does what `switch_root` does, minus the assumptions:

```sh
for dir in proc sys dev; do
	mkdir -p "/newroot/$dir"
	mount --bind "/$dir" "/newroot/$dir"
done
exec /bin/m7-chroot-exec /newroot /sbin/init
```

Bind, do not move: the initramfs keeps its `/dev`, so a failed handover still
logs and still has a console. `exec` is not decoration — see the next section.

## Probe 142: the new init has to be PID 1, and only exec gets it there

Probe 142 mounted the export, proved the tree and printed
`M7_NETROOT_INIT_OK=yes`, then failed the handover in 0.2 s with
`M7_SWITCH_FAILED=1`. Two measurements on that boot explain it.

```
SHELL_PID=241   CHILD_PID=537     # a shell runs chroot as a child
BUSYBOX_PID=1028 FORKED_PID=1028  # chroot itself does not fork
chroot /newroot /sbin/init → init: required argument missing.  rc=1
```

The string comes from `src/systemctl/systemctl-compat-telinit.c`: systemd
looks at `argv[0]` and, when it is called as `init` but is **not** PID 1, runs
in telinit compatibility mode — which wants a runlevel argument. So it was not
a broken binary and not a chroot problem: the new init simply never became
PID 1, because a shell forks for every external command inside a script.

`exec` is the only way out, and it has to come last, after mounts and checks:

```sh
exec /bin/m7-chroot-exec /newroot /sbin/init
```

`m7-chroot-exec` is a freestanding helper (like `m7-rootmount`): `chroot(2)`,
`chdir("/")`, `execve(2)` in the same process, failure reported as a raw errno
on stderr and on the `kmsg` fd. Measured on the device through the whole chain:
`before=856 after=856 root=bin` — the PID stays and `/` is the new root.

The first version of the helper (probe 143) used 23 as the chroot number. On
ARM that is `setuid16`: PID 1 set its UID to the low 16 bits of a pointer
(`UID: 36749 PID: 1` in the panic), never changed its root, and `execve` of
`/sbin/init` then failed in the initramfs. A child test had looked fine because
it only checked the PID. Chroot is 61 (`arch/arm/tools/syscall.tbl`), and
`SyscallNumberTest` now checks every `NR_*` in `tools/m7/*.c` against that
table. The failure line also goes out in one write now: `/dev/kmsg`
rate-limits user writes, and probe 143 lost the errno that came second.

The price: after `exec` there is no shell to return to, so a failing helper
takes PID 1 down with it and `panic=5` reboots. Everything that can be checked
beforehand — export mounted, `/sbin/init` present, `systemd --version` answers
— therefore happens in the probe, and `M7_NETROOT_INIT_OK` is the gate.

## Probe 139/140: the reset loop was a stub in the volume

Probes 139 and 140 handed over and the phone reset every ~100 s. The pstore of
140 shows the handover itself working — `M7_SWITCH_BIND_proc=0`,
`M7_SWITCH_BIND_sys=0`, `M7_SWITCH_BIND_dev=0` — and then nothing, because the
process the handover made PID 1 never printed anything: `/lib/systemd/systemd`
in the volume was still the 50-byte shell stub of probe 137,

```sh
#!/bin/sh
exec /lib/systemd/systemd --system "$@"
```

which execs itself. The handover ran it as a child of PID 1, that child spun in
an exec loop, and on a single CPU (`nr_cpus=1`) the watchdog pet loop stopped
getting scheduled — the watchdog reset the phone after ~100 s. (The
`M7_SWITCH_FAILED=126` at the end of that log is the same stub failing to exec
once the export was stopped under it, which is what brought the initramfs back.)

The chroot smoke test had been pointing at it for two probes: `systemd
--version` hung for the full `timeout 20` and was killed with 143. That was
read as "systemd cannot run in a chroot" and papered over with a `/bin/sh`
exec. It was the stub all along.

So the probe now asks the init binary itself and refuses the handover unless
the answer looks right:

```
M7_NETROOT_CHROOT=0
M7_NETROOT_SYSTEMD=systemd 257 (257.13-1~deb13u1)
M7_NETROOT_INIT_OK=yes
```

A tree with a broken `/sbin/init` now costs a shell prompt, not a reboot loop.

## What the chroot test can and cannot show

`--version` proves the tree, the loader, libc and the init binary itself. It
does not prove that systemd can act as PID 1: `--system` refuses to start as a
child of the initramfs, so that last step still belongs to the handover. The
smoke test is a gate on the binary, not a prediction of the boot.

The mount is no proof either: mounting is the cheap half, and a mounted export
that systemd cannot use looks exactly like a working one.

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
