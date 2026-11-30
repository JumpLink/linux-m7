import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
BUILD = (ROOT / "tools/m7/build.sh").read_text()
INIT = (ROOT / "tools/m7/initramfs/init").read_text()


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


if __name__ == "__main__":
    unittest.main()
