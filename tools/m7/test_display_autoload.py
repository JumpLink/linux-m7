import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BUILD = (ROOT / "tools/m7/build.sh").read_text()
INIT = (ROOT / "tools/m7/initramfs/init").read_text()


class DisplayAutoloadTest(unittest.TestCase):
    def test_autoload_is_opt_in(self):
        self.assertIn('if [ "${M7_AUTOLOAD_DISPLAY:-0}" = 1 ]; then', BUILD)
        self.assertIn(': > "$initramfs/m7-autoload-display"', BUILD)
        self.assertIn('"autoload_display": autoload_display,', BUILD)
        self.assertIn('autoload_display = sys.argv[9] == "1"', BUILD)

    def test_shell_is_ready_before_the_background_loader_starts(self):
        self.assertIn('echo "M7_DISPLAY_AUTOLOAD=yes"', INIT)
        ready = INIT.index("} > /dev/ttyGS0 2>&1")
        load = INIT.index("/bin/m7-modules-load &")
        shell = INIT.index('/bin/busybox sh -l < /dev/ttyGS0')
        self.assertLess(ready, load)
        self.assertLess(load, shell)
        self.assertIn('[ -e /m7-autoload-display ]', INIT)


if __name__ == "__main__":
    unittest.main()
