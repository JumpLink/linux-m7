import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
LOADER = (ROOT / "tools/m7/kexec_load.c").read_text()
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
BUILD = (ROOT / "tools/m7/build.sh").read_text()


class KexecTest(unittest.TestCase):
    def test_defconfig_can_kexec_and_unload_modules(self):
        for option in ("CONFIG_KEXEC=y", "CONFIG_SUSPEND=y", "CONFIG_MODULE_UNLOAD=y"):
            self.assertIn(option + "\n", DEFCONFIG)

    def test_loader_targets_arm_and_the_boot_address(self):
        self.assertIn("KEXEC_ARCH_ARM\t(40UL << 16)", LOADER)
        self.assertIn("0x80608000UL", LOADER)
        self.assertIn("NR_kexec_load\t347", LOADER)
        self.assertIn("0x45584543", LOADER)

    def test_loader_reads_argv_from_the_stack(self):
        self.assertIn("mov r0, sp", LOADER)

    def test_build_ships_the_loader(self):
        self.assertIn("kexec_load.c", BUILD)
        self.assertIn('"$initramfs/bin/m7-kexec"', BUILD)

    def test_loader_reports_the_errno_without_a_division(self):
        self.assertIn("kexec_load failed, errno", LOADER)
        self.assertNotIn(" / 10", LOADER)
        self.assertNotIn("% 10", LOADER)

    def test_loader_has_no_libc_dependency(self):
        self.assertIsNone(re.search(r"#include\s*<", LOADER))


if __name__ == "__main__":
    unittest.main()
