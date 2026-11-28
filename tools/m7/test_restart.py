import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DTS = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts").read_text()
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()


class RestartTest(unittest.TestCase):
    def test_ps_hold_is_mapped_without_claiming_the_tlmm_range(self):
        node = DTS[DTS.index("ps_hold: syscon@800820"):]
        node = node[:node.index("};")]
        self.assertIn('compatible = "syscon"', node)
        self.assertIn("reg = <0x800820 0x4>", node)

    def test_restart_writes_zero_to_ps_hold(self):
        node = DTS[DTS.index('compatible = "syscon-reboot"'):]
        node = node[:node.index("};")]
        self.assertIn("regmap = <&ps_hold>", node)
        self.assertRegex(node, r"offset = <0x0>")
        self.assertRegex(node, r"value = <0x0>")

    def test_defconfig_builds_the_syscon_restart_driver(self):
        self.assertRegex(DEFCONFIG, r"(?m)^CONFIG_POWER_RESET_SYSCON=y$")


if __name__ == "__main__":
    unittest.main()
