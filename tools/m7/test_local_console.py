import os
import pathlib
import pty
import select
import signal
import subprocess
import tempfile
import termios
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
BUILD = (ROOT / "tools/m7/build.sh").read_text()
INIT = (ROOT / "tools/m7/initramfs/init").read_text()


def run_console_snippet(source):
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        (root / "fb0").touch()
        acm_master, acm_slave = pty.openpty()
        panel_master, panel_slave = pty.openpty()
        try:
            (root / "ttyGS0").symlink_to(os.ttyname(acm_slave))
            (root / "tty0").symlink_to(os.ttyname(panel_slave))
            attrs = termios.tcgetattr(acm_slave)
            attrs[3] &= ~termios.ECHO
            termios.tcsetattr(acm_slave, termios.TCSANOW, attrs)

            busybox = root / "busybox"
            busybox.write_text("""#!/bin/sh
cmd=$1
shift
echo "$cmd" >> "$M7_TEST_BUSYBOX_LOG"
case "$cmd" in
cttyhack)
    test "$1" = "$M7_TEST_BUSYBOX" || exit 91
    shift
    exec /bin/sh "$@"
    ;;
sh)
    exec /bin/sh "$@"
    ;;
*)
    exit 92
    ;;
esac
""")
            busybox.chmod(0o755)
            log = root / "busybox.log"
            script = source
            for old, new in (
                ("/bin/busybox", str(busybox)),
                ("/dev/fb0", str(root / "fb0")),
                ("/dev/ttyGS0", str(root / "ttyGS0")),
                ("/dev/tty0", str(root / "tty0")),
            ):
                script = script.replace(old, new)
            env = os.environ.copy()
            env["M7_TEST_BUSYBOX"] = str(busybox)
            env["M7_TEST_BUSYBOX_LOG"] = str(log)
            proc = subprocess.Popen(
                ["/bin/sh", "-c", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
            try:
                os.write(acm_master, b"echo M7_ACM_INDEPENDENT_OK\n")
                sink = bytearray()
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if b"M7_ACM_INDEPENDENT_OK" in sink:
                        break
                    readable, _, _ = select.select([acm_master], [], [], 0.05)
                    if readable:
                        sink.extend(os.read(acm_master, 65536))
                calls = log.read_text().splitlines() if log.exists() else []
                return bytes(sink), calls
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=2)
                proc.stdout.close()
        finally:
            for fd in (acm_master, acm_slave, panel_master, panel_slave):
                os.close(fd)


class LocalConsoleTest(unittest.TestCase):
    def test_cmdline_registers_panel_console_and_keeps_acm_last(self):
        self.assertIn(
            'CONFIG_CMDLINE="console=tty0 console=ttyGS0 ',
            DEFCONFIG,
        )
        self.assertIn(
            'cmdline=${M7_CMDLINE:-"console=tty0 console=ttyGS0 ',
            BUILD,
        )

    def test_panel_shell_waits_for_fb0_and_uses_tty0(self):
        self.assertIn('while [ ! -e /dev/fb0 ]', INIT)
        self.assertIn("printf '\\nHTC One M7 local console\\n' > /dev/tty0", INIT)
        self.assertIn('/bin/busybox cttyhack /bin/busybox sh -l', INIT)
        self.assertIn('< /dev/tty0 > /dev/tty0 2>&1', INIT)
        self.assertIn('start_local_console &', INIT)

    def test_acm_shell_remains_independent(self):
        ready = INIT.index('} > /dev/ttyGS0 2>&1')
        local = INIT.index('start_local_console &')
        acm = INIT.index('/bin/busybox sh -l < /dev/ttyGS0')
        self.assertLess(ready, local)
        self.assertLess(local, acm)
        self.assertIn('< /dev/ttyGS0 > /dev/ttyGS0 2>&1', INIT)

    def test_blocked_panel_shell_does_not_block_acm(self):
        source = INIT[INIT.index("start_local_console() {"):]
        output, calls = run_console_snippet(source)

        self.assertIn(b"M7_ACM_INDEPENDENT_OK", output)
        self.assertIn("cttyhack", calls)
        self.assertIn("sh", calls)

    def test_foreground_panel_would_block_acm(self):
        source = INIT[INIT.index("start_local_console() {"):]
        source = source.replace("start_local_console &\n", "start_local_console\n")
        output, calls = run_console_snippet(source)

        self.assertNotIn(b"M7_ACM_INDEPENDENT_OK", output)
        self.assertIn("cttyhack", calls)


if __name__ == "__main__":
    unittest.main()
