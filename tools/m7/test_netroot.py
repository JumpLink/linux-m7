import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BUILD = (ROOT / "tools/m7/build.sh").read_text()
INIT = (ROOT / "tools/m7/initramfs/init").read_text()
EXPORT = (ROOT / "tools/m7/netroot/export.sh").read_text()
ROOTFS_SH = (ROOT / "tools/m7/netroot/rootfs.sh").read_text()
CONTAINERFILE = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()


def function(title, end="\n}\n"):
    start = INIT.index(title)
    return INIT[start:INIT.index(end, start) + len(end)]


class NetrootGadgetTest(unittest.TestCase):
    def test_ncm_is_opt_in_and_acm_stays_first(self):
        self.assertIn("if [ -e /m7-netroot ]; then", INIT)
        acm = INIT.index('ln -s "$gadget/functions/acm.usb0"')
        ncm = INIT.index('ln -s "$gadget/functions/ncm.usb0"')
        self.assertLess(acm, ncm)

    def test_composite_gadget_replaces_the_builtin_one(self):
        # g_serial used to own the only UDC as a built-in driver, so the
        # composite gadget could never bind. It has to stay a module.
        defconfig = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
        self.assertIn("CONFIG_USB_G_SERIAL=m\n", defconfig)
        self.assertNotIn("CONFIG_USB_G_SERIAL=y\n", defconfig)
        self.assertIn('if [ ! -e /dev/ttyGS0 ]; then', INIT)
        self.assertIn("if ! create_gadget; then", INIT)

    def test_gadget_failure_still_leaves_a_console(self):
        start = INIT.index("if ! create_gadget; then")
        fallback = INIT[start:INIT.index("\n\tfi\n", start)]
        self.assertIn("/bin/m7-modules-load g_serial", fallback)

    def test_module_load_can_stop_at_g_serial(self):
        build = BUILD
        self.assertIn("module_roots=(msm panel_htc_m7ul)", build)
        self.assertIn("module_roots+=(g_serial)", build)
        self.assertIn("CONFIG_USB_G_SERIAL=m", build)

    def test_gadget_keeps_the_console_identity(self):
        # The host tooling finds the console by these descriptors; adding a
        # function must not change them.
        self.assertIn(
            'echo "Linux $(uname -r) with ci_hdrc_msm" > "$gadget/strings/0x409/manufacturer"',
            INIT,
        )
        self.assertIn(
            'echo "Gadget Serial v2.4" > "$gadget/strings/0x409/product"', INIT
        )
        self.assertIn('echo 0x0525 > "$gadget/idVendor"', INIT)
        self.assertIn('echo 0xa4a7 > "$gadget/idProduct"', INIT)


class NetrootProbeTest(unittest.TestCase):
    def test_probe_runs_after_the_banner_and_never_inside_it(self):
        # Probe 136 hung with PID 1 inside the banner block: the export stopped
        # answering during the mount, so the console echoed but executed
        # nothing. The banner must be complete before the export is touched.
        begin = INIT.index('echo "M7_READY_BEGIN"')
        end = INIT.index('echo "M7_READY_END"')
        banner = INIT[begin:end]
        self.assertNotIn("netroot_probe", banner)
        self.assertLess(end, INIT.index("netroot_probe > /tmp/m7-netroot.out"))

    def test_probe_is_bounded_and_the_shell_survives_a_stalled_export(self):
        start = INIT.index("if [ -e /m7-netroot ]; then\n\trm -f /tmp/m7-netroot.out")
        block = INIT[start:INIT.index("\nfi\n", start)]
        # Bounded wait, then continue regardless: a stalled mount may never
        # decide whether the maintenance shell starts.
        self.assertIn('while [ ! -e /tmp/m7-netroot.rc ] && [ "$i" -lt 600 ]', block)
        self.assertIn('echo "M7_NETROOT_TIMEOUT=$netroot_timeout"', block)
        self.assertIn("netroot_timeout=yes", block)
        self.assertNotIn("while true", block)

    def test_every_nfs_call_is_bounded(self):
        probe = function("netroot_probe() {")
        self.assertIn('timeout 15 /bin/m7-rootmount "$M7_NFSROOT" /newroot', probe)
        self.assertIn("timeout 20 dd if=/newroot", probe)
        self.assertIn("timeout 20 chroot /newroot /lib/systemd/systemd --version", probe)

    def test_a_broken_init_binary_blocks_the_handover(self):
        # Probes 139/140 ran a 50-byte /sbin/init stub of an abandoned
        # experiment as PID 1: it exec'd itself in a loop and the watchdog
        # reset the phone. The probe has to see a real systemd answer first,
        # and it has to refuse the handover, not merely report the answer.
        probe = function("netroot_probe() {")
        self.assertIn('grep -q \'^systemd \'', probe)
        self.assertIn('echo "M7_NETROOT_INIT_OK=no"', probe)
        okay = INIT.index('echo "M7_NETROOT_INIT_OK=no"')
        guard = INIT.index("if [ \"$chroot_rc\" != 0 ] ||")
        switch = INIT.index('echo "M7_NETROOT_SWITCH=yes"')
        self.assertLess(guard, okay)
        self.assertLess(okay, switch)

    def test_systemd_is_asked_with_proc_mounted(self):
        # systemd 263 (Debian sid) reads its drop-ins through /proc/self/fd
        # and answers --version with "Function not implemented" without
        # /proc, so the probe refused a good sid root. /proc is mounted for
        # the question alone and is gone again before the handover.
        probe = function("netroot_probe() {")
        mount = probe.index("mount -t proc proc /newroot/proc")
        ask = probe.index("timeout 20 chroot /newroot /lib/systemd/systemd --version")
        umount = probe.index("umount /newroot/proc")
        guard = probe.index("if [ \"$chroot_rc\" != 0 ] ||")
        self.assertLess(mount, ask)
        self.assertLess(ask, umount)
        self.assertLess(umount, guard)

    def test_probe_is_inert_without_the_marker(self):
        self.assertIn("[ -e /m7-netroot ] || return 0", INIT)

    def test_mount_uses_the_helper_and_the_configured_coordinates(self):
        self.assertIn('/bin/m7-rootmount "$M7_NFSROOT" /newroot "$M7_NFSOPTS"', INIT)
        self.assertIn('ip addr add "$M7_USB_IP" dev usb0', INIT)
        self.assertIn('echo "M7_NETROOT_CARRIER=', INIT)
        # The status has to come from chroot itself, not from a pipe's tail.
        self.assertIn('echo "M7_NETROOT_CHROOT=$chroot_rc"', INIT)

    def test_the_probe_writes_nothing_into_the_export(self):
        # The export is shared state that every boot and every test image sees.
        probe = function("netroot_probe() {")
        self.assertNotIn("> /newroot/", probe)
        self.assertIn("> /tmp/m7-init-version.txt", probe)

    def test_the_probe_touches_no_framebuffer_and_reports_status_not_text(self):
        # A write to /dev/fb0 is visible on the physical panel; the probe only
        # tests for the node. The chroot's stdout lands on whatever console the
        # panel shell opens, so evidence has to be the exit status, or the
        # capture interleaves and truncates the banner.
        probe = function("netroot_probe() {")
        self.assertNotRegex(probe, r"(dd|cat|echo).*>\s*/dev/fb0")
        self.assertIn("M7_NETROOT_READ=$?", probe)
        # The chroot's output must not reach the console the panel shell opens.
        self.assertRegex(probe, r"chroot /newroot /lib/systemd/systemd[^\n]*\n[^\n]*> /tmp/")

    def test_a_failed_export_keeps_the_maintenance_shell(self):
        probe = function("netroot_probe() {")
        self.assertIn('echo "M7_NETROOT_MOUNT=fail"', probe)
        self.assertIn("return 1", probe)
        # No bare "exit": the shell has to survive a failed export. Only
        # switch_root, outside this function, may leave the initramfs.
        self.assertNotRegex(probe, r"(^|[^_[:alnum:]])exit([^_[:alnum:]]|$)")

    def test_switch_root_needs_its_own_opt_in(self):
        # The handover is the only path that leaves the initramfs for the rootfs.
        opt_in = INIT.index("[ ! -e /m7-netroot-switch ]")
        switch = INIT.index("exec /bin/m7-chroot-exec /newroot /sbin/init")
        self.assertLess(opt_in, switch)

    def test_the_handover_is_a_second_independent_opt_in(self):
        # 132 and 133 had BOOT=1 and rebooted in a loop before printing a
        # single M7_SWITCH_* line, so mounting must not imply handing over.
        self.assertIn("[ ! -e /m7-netroot-switch ]", INIT)
        self.assertIn('echo "M7_NETROOT_SWITCH=no"', INIT)
        self.assertIn(': > "$initramfs/m7-netroot-switch"', BUILD)
        self.assertIn('"netroot_switch": netroot_switch if netroot else False,', BUILD)
        mount = INIT.index('echo "M7_NETROOT_MOUNT=ok"')
        opt_in = INIT.index("[ ! -e /m7-netroot-switch ]")
        self.assertLess(mount, opt_in)

    def test_handover_replaces_pid_1_with_exec(self):
        # Probe 142 proved the failure: ash forks for every external command, so
        # the chroot ran as a child of PID 1, and systemd — invoked as "init"
        # while not PID 1 — switched to telinit compatibility, printed
        # "required argument missing" and exited 1. Only exec gets a new image
        # into PID 1. Measured on the device: before=1124 after=1124 through
        # exec plus the helper, so the PID never changes.
        self.assertIn("exec /bin/m7-chroot-exec /newroot /sbin/init", INIT)
        self.assertNotIn("busybox chroot /newroot", INIT)
        self.assertNotIn("switch_root /newroot", INIT)
        # No wrapper script and no writes into the shared export.
        self.assertNotIn("init.real", INIT)
        self.assertNotIn("> /newroot/sbin/init", INIT)

    def test_the_helper_moves_the_new_root_onto_slash(self):
        # 2026-12-11: a bare chroot leaves every process "chrooted", and the
        # kernel refuses user namespaces there (current_chrooted() in
        # kernel/user_namespace.c), so bubblewrap failed even for root. Move
        # the mount onto / first, as util-linux switch_root does; a failed
        # move falls back to the plain chroot rather than stopping the boot.
        helper = (ROOT / "tools/m7/chroot_exec.c").read_text()
        run = helper[helper.index("void run(unsigned long *stack)\n{"):]
        self.assertIn("#define NR_MOUNT\t21", helper)
        self.assertIn("#define MS_MOVE\t\t8192", helper)
        chdir_new = run.index("syscall1(NR_CHDIR, (long)argv[1])")
        move = run.index('syscall5(NR_MOUNT, (long)".", (long)"/", 0, MS_MOVE, 0)')
        chroot_dot = run.index('syscall1(NR_CHROOT, (long)".")')
        self.assertLess(chdir_new, move)
        self.assertLess(move, chroot_dot)
        self.assertIn("NR_CHROOT, (long)argv[1]", run[move:])

    def test_switch_root_is_not_used_at_all(self):
        # This root is /dev/ram0, an initrd ramdisk, and BusyBox's switch_root
        # refuses anything that is not ramfs/tmpfs. Its own documentation says
        # not to use it from an initrd. chroot keeps PID 1 and needs no such
        # assumption.
        self.assertNotIn("switch_root /newroot", INIT)
        self.assertIn("exec /bin/m7-chroot-exec /newroot /sbin/init", INIT)

    def test_pseudo_filesystems_are_bound_not_moved(self):
        # A moved /dev leaves the initramfs without a console, so a failed
        # handover could neither log nor keep the shell (probe 139).
        switch = INIT[INIT.index("if [ \"${netroot_switch:-0}\" = 1 ]; then"):]
        self.assertIn('mount --bind "/$dir" "/newroot/$dir"', switch)
        self.assertNotIn("mount --move", switch)
        self.assertIn('for dir in proc sys dev; do', switch)

    def test_handover_keeps_a_channel_open_across_the_dev_move(self):
        # After the /dev move there is no /dev left to open a new fd on, and
        # the kernel console is tty0, which the host cannot read.
        self.assertIn("exec 8>/dev/kmsg 9>/dev/ttyGS0", INIT)
        self.assertIn('echo "$*" >&9', INIT)
        self.assertIn('echo "$*" >&8', INIT)
        self.assertLess(INIT.index("exec 8>/dev/kmsg"), INIT.index("/bin/m7-chroot-exec"))

    def test_handover_waits_for_the_complete_banner(self):
        # A switch before M7_READY_END would leave the host without evidence
        # of what the probe mounted.
        end = INIT.index('echo "M7_READY_END"')
        switch = INIT.index("exec /bin/m7-chroot-exec /newroot /sbin/init")
        self.assertLess(end, switch)
        self.assertIn('if [ "${netroot_switch:-0}" = 1 ]; then', INIT)
        self.assertIn("\t\tnetroot_switch=1\n", INIT)

    def test_modules_load_before_the_handover(self):
        # Without the kernel's modules in the network root the panel driver
        # only exists in the initramfs, so it has to be loaded while PID 1
        # still runs from there.
        load = INIT.index("/bin/m7-modules-load\n")
        switch = INIT.index("/bin/m7-chroot-exec")
        self.assertLess(load, switch)

    def test_a_root_with_this_kernels_modules_loads_the_display_itself(self):
        # A driver fix then needs no flash: replace the module in the volume
        # and restart. The initramfs copy would win otherwise (probe 146).
        check = INIT.index('[ -e "/newroot/usr/lib/modules/$(uname -r)/modules.dep" ]')
        load = INIT.index("/bin/m7-modules-load\n")
        switch = INIT.index("/bin/m7-chroot-exec")
        self.assertLess(check, load)
        self.assertLess(load, switch)
        self.assertIn("M7_NETROOT_MODULES=newroot", INIT)
        self.assertIn("M7_NETROOT_MODULES=initramfs", INIT)


class RootfsImageTest(unittest.TestCase):
    """What the first systemd boots on the network root depend on."""

    def test_udev_leaves_the_emmc_alone(self):
        # Probe 144: udev's blkid scan hung on the PIO eMMC and hung_task_panic
        # reset the phone at 244 s. The flag has to be set before 60-persistent-
        # storage, the nowatch after 60-block, which turns watching back on.
        self.assertIn("/etc/udev/rules.d/59-m7-emmc-ignore.rules", CONTAINERFILE)
        self.assertIn('ENV{UDEV_DISABLE_PERSISTENT_STORAGE_RULES_FLAG}="1"', CONTAINERFILE)
        self.assertIn("/etc/udev/rules.d/61-m7-emmc-nowatch.rules", CONTAINERFILE)
        self.assertIn('KERNEL=="mmcblk1*", OPTIONS+="nowatch"', CONTAINERFILE)

    def test_the_kms_probe_sets_the_panel_mode(self):
        # Until probe 145 the probe read the connector's encoder id as the
        # CRTC and found no mode on that line, so it never set one. This is
        # the M7's modetest output, cut down.
        modes = (
            "Encoders:\nid\tcrtc\ttype\tpossible crtcs\tpossible clones\t\n"
            "45\t41\tDSI\t0x00000001\t0x00000001\n47\t0\tTMDS\t0x00000002\t0x00000002\n\n"
            "Connectors:\nid\tencoder\tstatus\t\tname\t\tsize (mm)\tmodes\tencoders\n"
            "46\t45\tconnected\tDSI-1          \t58x103\t\t1\t45\n  modes:\n"
            "\tindex name refresh (Hz) hdisp hss hse htot vdisp vss vse vtot\n"
            "  #0 1080x1920 60.00 1080 1107 1117 1155 1920 1924 1926 1930 133749 "
            "flags: ; type: preferred, driver\n  props:\n\t1 EDID:\n\n"
            "CRTCs:\nid\tfb\tpos\tsize\n41\t48\t(0,0)\t(1080x1920)\n"
            "  #0 1080x1920 60.00 1080 1107 1117 1155 1920 1924 1926 1930 133749\n"
        )
        block = re.search(
            r"RUN printf '%s\\n' \\\n((?:(?!\nRUN ).)*?) \\\n\s*> /usr/local/sbin/m7-kms-selftest",
            CONTAINERFILE, re.S,
        )
        self.assertIsNotNone(block)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            script = subprocess.run(
                ["sh", "-c", "printf '%s\\n' \\\n" + block.group(1)],
                check=True, capture_output=True, text=True,
            ).stdout
            (tmp / "selftest").write_text(script)
            (tmp / "modes").write_text(modes)
            (tmp / "modetest").write_text(
                '#!/bin/sh\ncase "$*" in *-s*) echo "$*" >> "$M7_CALLS" ;; *) cat "$M7_MODES" ;; esac\n'
            )
            (tmp / "modetest").chmod(0o755)
            env = {
                "PATH": f"{tmp}:/usr/bin:/bin",
                "M7_KMS_LOG": str(tmp / "log"),
                "M7_CALLS": str(tmp / "calls"),
                "M7_MODES": str(tmp / "modes"),
            }
            subprocess.run(["sh", str(tmp / "selftest")], check=True, env=env)
            log = (tmp / "log").read_text()
            self.assertEqual((tmp / "calls").read_text(), "-M msm -s 46:1080x1920\n")
            self.assertIn("M7_KMS_MODE=1080x1920", log)
            self.assertIn("M7_KMS_MODESET_RC=0", log)

    def test_phosh_starts_with_what_it_needs(self):
        # Each of these failed on the phone on 2026-12-03 when missing.
        packages = re.search(r"apt-get install -y --no-install-recommends(.*?)&& apt-get clean",
                             CONTAINERFILE, re.S).group(1).split()
        for package in ("gnome-session-bin", "gnome-session-common",
                        "gnome-settings-daemon", "kbd", "phosh-mobile-tweaks"):
            with self.subTest(package=package):
                self.assertIn(package, packages)
        # phosh.service runs as uid 1000 and needs the DRM and input nodes.
        self.assertIn("useradd -m -u 1000 -G video,render,input,audio", CONTAINERFILE)
        # Probe 156: phoc renders with GLES2 on the Adreno 320; pixman was
        # only the fallback while there was no GPU driver.
        self.assertNotIn("WLR_RENDERER=pixman", CONTAINERFILE)
        # upowerd failed at step USER with PrivateUsers=yes on this kernel,
        # and gsd-power restarted forever.
        self.assertIn("'PrivateUsers=no'", CONTAINERFILE)
        self.assertIn("systemctl enable phosh.service", CONTAINERFILE)
        self.assertIn("systemctl set-default graphical.target", CONTAINERFILE)
        self.assertNotIn("set-default multi-user.target", CONTAINERFILE)

    def test_a_short_power_press_does_not_power_off(self):
        # logind powered the phone off on a short press, and only a cold start
        # by hand brought it back.
        self.assertIn("'HandlePowerKey=ignore'", CONTAINERFILE)

    def test_the_kms_probe_stays_off_the_panel_by_default(self):
        # Phosh owns the panel now; a modeset from the probe would take DRM
        # master from phoc. The probe runs by hand and logs to the journal.
        self.assertNotIn("TTYPath=/dev/ttyGS0", CONTAINERFILE)
        self.assertIn("'StandardOutput=journal'", CONTAINERFILE)
        enable = re.findall(r"systemctl enable ([^\\\n]*)", CONTAINERFILE)
        self.assertFalse(any("m7-kms-selftest" in line for line in enable))

    def test_systemd_logs_to_kmsg_from_the_rootfs(self):
        # The command line has no room for systemd.log_target (probe 141).
        self.assertIn("/etc/systemd/system.conf.d/m7-bringup.conf", CONTAINERFILE)
        self.assertIn("'LogTarget=kmsg'", CONTAINERFILE)


    def test_cpufreq_loads_without_a_modalias(self):
        # Probe 152: spm, kpss_xcc and krait_cc came up by modalias,
        # qcom_cpufreq_nvmem did not and left the CPUs without cpufreq.
        self.assertIn(
            "'qcom_cpufreq_nvmem' > /etc/modules-load.d/m7-cpufreq.conf", CONTAINERFILE
        )

    def test_adreno_microcode_is_in_the_rootfs(self):
        # a3xx_gpu loads qcom/a300_pm4.fw and qcom/a300_pfp.fw when msm binds
        # the GPU after the handover, from the network root.
        self.assertIn("non-free-firmware", CONTAINERFILE)
        for name in ("a300_pm4.fw", "a300_pfp.fw"):
            self.assertIn(f"./usr/lib/firmware/qcom/{name}", CONTAINERFILE)

class SyscallNumberTest(unittest.TestCase):
    """Freestanding helpers carry their own syscall numbers; check them."""

    def test_named_numbers_match_the_arm_table(self):
        # Probe 143 panicked with "UID: 36749 PID: 1": chroot_exec.c used 23
        # for chroot, which on ARM is setuid16, so PID 1 dropped root and never
        # changed its root. The table in the kernel tree is the only authority.
        table = {}
        for line in (ROOT / "arch/arm/tools/syscall.tbl").read_text().splitlines():
            fields = line.split()
            if len(fields) >= 3 and fields[0].isdigit():
                table[fields[2]] = int(fields[0])
        checked = 0
        for source in sorted((ROOT / "tools/m7").glob("*.c")):
            for name, number in re.findall(
                r"^#define\s+NR_(\w+)\s+(\d+)", source.read_text(), re.M
            ):
                with self.subTest(source=source.name, name=name):
                    self.assertEqual(table.get(name.lower()), int(number))
                checked += 1
        self.assertGreaterEqual(checked, 16)


class ChrootExecTest(unittest.TestCase):
    """The helper has to replace the process, not start a child."""

    def test_helper_is_freestanding_and_execs_in_place(self):
        source = (ROOT / "tools/m7/chroot_exec.c").read_text()
        self.assertIn("NR_CHROOT", source)
        self.assertIn("NR_EXECVE", source)
        # A fork would leave PID 1 in the initramfs, which is the whole bug.
        self.assertNotIn("NR_CLONE", source)
        self.assertNotIn("NR_FORK", source)

    def test_build_packages_the_helper(self):
        self.assertIn('"$build/m7-chroot-exec" "$root/tools/m7/chroot_exec.c"', BUILD)
        self.assertIn('install -m 0755 "$build/m7-chroot-exec" "$initramfs/bin/m7-chroot-exec"', BUILD)
        self.assertIn('"chroot_exec_sha256": digest(build / "m7-chroot-exec")', BUILD)


class NetrootBuildTest(unittest.TestCase):
    def test_netroot_is_opt_in(self):
        self.assertIn('if [ "${M7_NETROOT:-0}" = 1 ]; then', BUILD)
        self.assertIn('> "$initramfs/m7-netroot"', BUILD)
        self.assertIn('if [ "${M7_NETROOT_SWITCH:-0}" = 1 ]; then', BUILD)
        # A marker that no code reads is a lie in the manifest: the handover
        # has exactly one opt-in, the switch marker.
        self.assertNotIn("m7-netroot-boot", BUILD)
        self.assertNotIn("netroot_boot", BUILD)

    def test_helper_is_built_installed_and_hashed(self):
        self.assertIn("$root/tools/m7/rootmount.c", BUILD)
        self.assertIn(
            'install -m 0755 "$build/m7-rootmount" "$initramfs/bin/m7-rootmount"',
            BUILD,
        )
        self.assertIn('"rootmount_sha256": digest(build / "m7-rootmount")', BUILD)

    def test_manifest_records_the_export(self):
        self.assertIn('"netroot": netroot,', BUILD)
        self.assertIn('"netroot_switch": netroot_switch if netroot else False,', BUILD)
        self.assertIn('"nfsroot": nfsroot if netroot else None,', BUILD)

    def test_mount_options_are_soft_by_default(self):
        # A hard mount on a link that disappears blocks in the kernel forever.
        self.assertIn("soft,timeo=50,retrans=5}", BUILD)

    def test_the_mount_options_carry_the_server_address(self):
        # The kernel NFS client resolves no names: mount(2) with text options
        # fails with EINVAL until addr= names the server. That is the job
        # mount.nfs does for a normal mount, so the build does it here.
        self.assertIn('case ",$nfsopts," in', BUILD)
        self.assertIn('*) nfsopts="addr=${nfsroot%%:*},$nfsopts" ;;', BUILD)
        self.assertIn('"nfsopts": nfsopts if netroot else None,', BUILD)
        self.assertIn('"${nfsopts:-}"', BUILD)

    def test_initramfs_carries_the_tools_the_probe_needs(self):
        for applet in ("sed", "awk", "dd", "umount", "chroot", "tail"):
            self.assertIn(applet, BUILD.split("for applet in ")[1].split("; do")[0])

    def test_defaults_match_the_host_side(self):
        for needle in ("10.7.0.1:/export", "10.7.0.2/24", "port=20490", "mountport=20048"):
            self.assertIn(needle, BUILD)
        # The manifest must record the value that reached the image, not an
        # empty string when the caller relied on the default.
        self.assertIn('"${nfsroot:-}"', BUILD)
        self.assertIn("nfsroot=${M7_NFSROOT:-10.7.0.1:/export}", BUILD)
        self.assertIn("M7_USB_HOST_IP:-10.7.0.1", EXPORT)
        self.assertIn("M7_NFS_PORT:-20490", EXPORT)
        self.assertIn("M7_NFS_MOUNT_PORT:-20048", EXPORT)


class NetrootExportTest(unittest.TestCase):
    def test_server_never_needs_root_on_the_host(self):
        self.assertNotIn("sudo", EXPORT)
        self.assertNotIn("--privileged", EXPORT)

    def test_export_allows_unprivileged_source_ports(self):
        self.assertIn("(rw,no_root_squash,insecure)", EXPORT)

    def test_portmapper_is_off_and_the_bind_address_is_the_usb_link(self):
        self.assertIn('-t -p -l "$host_ip"', EXPORT)

    def test_netdev_is_found_by_gadget_identity_not_by_name(self):
        self.assertIn("ID_MODEL=//p", EXPORT)
        self.assertIn("Gadget_Serial_v2.4", EXPORT)

    def test_a_service_restarts_the_export(self):
        # 2026-12-04: the OOM killer took m7-unfsd down, nothing started it
        # again, and the phone hung on its network root for two hours.
        self.assertIn("Restart=always", EXPORT)
        self.assertIn("WantedBy=default.target", EXPORT)
        self.assertIn("ExecStart=$here/export.sh serve", EXPORT)
        self.assertIn("--sdnotify=conmon", EXPORT)
        self.assertIn("Type=notify", EXPORT)

    def test_serve_waits_for_the_address_unfsd_binds_to(self):
        serve = EXPORT.split("serve() {")[1].split("\n}\n")[0]
        self.assertLess(serve.index("configure_netdev"), serve.index("run_unfsd"))
        self.assertIn('grep -q " $host_ip/"', serve)

    def test_manual_start_and_stop_go_through_the_service(self):
        # A second container next to the service's would replace it, and
        # systemd would replace that one again.
        start = EXPORT.split("start_unfsd() {")[1].split("\n}\n")[0]
        stop = EXPORT.split("stop() {")[1].split("\n}\n")[0]
        self.assertIn('systemctl --user restart "$unit"', start)
        self.assertIn('systemctl --user stop "$unit"', stop)

    def test_volume_helpers_stay_inside_the_user_namespace(self):
        self.assertIn('podman run --rm -v "$volume:/rootfs"', ROOTFS_SH)
        self.assertIn("podman unshare sh -c", ROOTFS_SH)

    def test_serving_does_not_need_the_rootfs_image(self):
        # An image prune on 2026-12-09 removed the rootfs image while the
        # volume still held the root; the export must keep serving it.
        serve = EXPORT.split("prepare_exports() {")[1].split("\n}\n")[0]
        self.assertIn("require_unfs_image", serve)
        self.assertNotIn('"$image"', EXPORT.split("populate() {")[0])
        self.assertNotIn("m7-rootfs", ROOTFS_SH)


class NetrootConsoleTest(unittest.TestCase):
    def test_udev_starts_the_usb_console_whenever_it_appears(self):
        rootfs = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()
        self.assertIn('ENV{SYSTEMD_WANTS}+="serial-getty@ttyGS0.service"', rootfs)
        self.assertIn("115200 $TERM\\nRestart=always", rootfs)


class NetrootIconTest(unittest.TestCase):
    def test_gdk_pixbuf_can_load_the_svg_icons(self):
        # Adwaita ships only SVG symbolic icons; without the loader Phosh
        # drew every status icon as a missing image (2026-12-09).
        rootfs = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()
        self.assertIn("librsvg2-common", rootfs)

    def test_polkit_lets_phosh_claim_the_accelerometer(self):
        # iio-sensor-proxy asks polkit before a client may claim a sensor;
        # without polkitd, Phosh's autorotation got AccessDenied.
        rootfs = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()
        self.assertIn(" polkitd ", rootfs)

    def test_ucm_puts_the_right_amplifier_on_the_right_slot(self):
        # Both TFA9887 start on the left I2S slot; the bench heard one tone.
        rootfs = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()
        self.assertIn(" alsa-ucm-conf ", rootfs)
        self.assertIn('"$u/conf.d/HTC_One_M7/HTC One M7.conf"', rootfs)
        self.assertIn("cset \\\"name='Speaker Right Amp Input' Right\\\"", rootfs)

    def test_journal_stays_small_on_the_nfs_root(self):
        # A 1.1 GB journal stalled unfsd and slowed the boot to six minutes.
        rootfs = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()
        self.assertIn("'[Journal]' 'SystemMaxUse=64M'", rootfs)

    def test_the_debian_suite_is_a_build_argument(self):
        # Atoll needs GNOME 51 from sid; the bench image stays on trixie
        # unless the build asks for another suite.
        rootfs = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()
        first = rootfs.index("\nARG DEBIAN_SUITE=trixie\n")
        self.assertLess(first, rootfs.index("\nFROM "))
        self.assertIn("\nFROM docker.io/arm32v7/debian:${DEBIAN_SUITE}\n", rootfs)
        self.assertNotIn("debian:trixie", rootfs)

    def test_the_atoll_layer_replaces_phosh(self):
        # Atoll on the M7: Atoll's GNOME session on the panel as m7, and Phosh
        # no longer competing for DSI-1.
        atoll = (ROOT / "tools/m7/netroot/Containerfile.atoll").read_text()
        self.assertIn("\nARG BASE=localhost/m7-rootfs:sid\nFROM ${BASE}\n", atoll)
        installed = " ".join(re.findall(r"apt-get install (.*?)&&", atoll, re.S))
        for package in ("atoll-session", "atoll-mobile-shell", "gnome-shell-extension-atoll"):
            self.assertRegex(installed, rf"(?<![\w-]){package}(?![\w-])")
        # atoll-mobile-shell depends on its ELF libraries alone; without
        # ModemManager's typelib the shell's quick settings never came up.
        self.assertRegex(installed, r"(?<![\w-])gir1\.2-modemmanager-1\.0(?![\w-])")
        self.assertIn("systemctl disable phosh.service", atoll)
        # The exported root has no machine-id, so its first boot applies the
        # presets, and Debian's enable everything: phosh.service came back,
        # took the panel and GDM's Atoll session ended. A preset keeps it off.
        self.assertIn("'disable phosh.service' > /etc/systemd/system-preset/10-m7-atoll.preset", atoll)

    def test_gdm_logs_m7_into_atoll(self):
        # Atoll starts on GNOME's lock screen and holds the stage hidden until
        # it is up; GNOME Shell has a lock screen only with GDM on the system
        # bus. Started without GDM, the panel stayed black ("no lock screen to
        # start on"). So the M7 logs in as the phones do: GDM's automatic
        # login, and the user's session in AccountsService.
        atoll = (ROOT / "tools/m7/netroot/Containerfile.atoll").read_text()
        installed = " ".join(re.findall(r"apt-get install (.*?)&&", atoll, re.S))
        self.assertRegex(installed, r"(?<![\w-])gdm3(?![\w-])")
        self.assertNotIn("m7-atoll.service", atoll)
        self.assertIn("AutomaticLoginEnable = true", atoll)
        self.assertIn("AutomaticLogin = m7", atoll)
        self.assertIn("/var/lib/AccountsService/users/m7", atoll)
        self.assertIn("'Session=atoll'", atoll)
        self.assertIn("systemctl enable gdm.service", atoll)

    def test_logind_never_suspends(self):
        # With polkitd the session may suspend; gsd-power did after 15 idle
        # minutes and the phone fell into QDL.
        rootfs = (ROOT / "tools/m7/netroot/Containerfile.rootfs").read_text()
        self.assertIn("'[Sleep]' 'AllowSuspend=no'", rootfs)
        self.assertIn("/etc/systemd/sleep.conf.d/m7-no-suspend.conf", rootfs)


class NetrootCheckTest(unittest.TestCase):
    def test_check_uses_the_same_defaults_as_the_export(self):
        check = (ROOT / "tools/m7/netroot/check.py").read_text()
        for needle in ("20048", "20490", "/export"):
            self.assertIn(needle, check)
        self.assertIn("M7_NFS_PORT:-20490", EXPORT)
        self.assertIn("M7_NFS_MOUNT_PORT:-20048", EXPORT)

    def test_check_is_pure_python_and_needs_no_privileges(self):
        check = (ROOT / "tools/m7/netroot/check.py").read_text()
        self.assertTrue(check.startswith("#!/usr/bin/env python3"))
        self.assertNotIn("subprocess", check)
        self.assertNotIn("sudo", check)


class NetrootConfigParseTest(unittest.TestCase):
    def test_config_file_round_trips(self):
        script = function("netroot_read_config() {")
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "m7-netroot"
            path.write_text(
                "root 10.7.0.1:/export\n"
                "opts vers=3,tcp,nolock\n"
                "ip 10.7.0.2/24\n"
            )
            replaced = script.replace("/m7-netroot", str(path))
            out = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    replaced
                    + "\nnetroot_read_config\n"
                    + 'echo "$M7_NFSROOT|$M7_NFSOPTS|$M7_USB_IP"',
                ],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        self.assertEqual(
            out.strip(), "10.7.0.1:/export|vers=3,tcp,nolock|10.7.0.2/24"
        )


if __name__ == "__main__":
    unittest.main()
