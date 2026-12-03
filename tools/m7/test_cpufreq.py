#!/usr/bin/env python3
"""Source guards for Krait CPU frequency scaling on the M7."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DTS = ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts"
DTSI = ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064.dtsi"
DEFCONFIG = ROOT / "arch/arm/configs/m7_defconfig"
SPM = ROOT / "drivers/soc/qcom/spm.c"

# HTC acpuclock-8064.c, tbl_PVS2_1700MHz (kHz -> uV), the table HBOOT's
# speed-bin 1 / PVS-bin 2 efuse selects on this unit.
DOWNSTREAM_PVS2_1700MHZ = {
    384000: 925000,
    486000: 925000,
    594000: 925000,
    702000: 925000,
    810000: 937500,
    918000: 950000,
    1026000: 975000,
    1134000: 1000000,
    1242000: 1012500,
    1350000: 1037500,
    1458000: 1075000,
    1566000: 1100000,
    1674000: 1137500,
    1728000: 1162500,
}
# pvs_tables[1][2] boost_uv; downstream adds it while enable_boost is set,
# which is the default.
DOWNSTREAM_BOOST_UV = 25000
MAX_KHZ = 1458000
SPEED_BIN = 1


def block(source, header):
    start = source.index(header)
    depth = 0
    for i in range(start + len(header) - 1, len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start : i + 1]
    raise AssertionError(f"unterminated block {header!r}")


def opps(dts):
    table = block(dts, "cpu_opp_table: opp-table-cpu {")
    result = {}
    for node in re.finditer(r"opp-(\d+) \{(.*?)\};", table, re.DOTALL):
        body = node.group(2)
        hz = int(re.search(r"opp-hz = /bits/ 64 <(\d+)>;", body).group(1))
        self_name = int(node.group(1))
        if self_name != hz:
            raise AssertionError(f"opp-{self_name} has opp-hz {hz}")
        uv = re.search(r"opp-microvolt-speed1-pvs2-v0 = <(\d+)>;", body)
        hw = re.search(r"opp-supported-hw = <(0x[0-9a-f]+)>;", body)
        result[hz // 1000] = (int(uv.group(1)) if uv else None, int(hw.group(1), 16) if hw else None)
    return result


class M7CpufreqTests(unittest.TestCase):
    def setUp(self):
        self.dts = DTS.read_text()
        self.dtsi = DTSI.read_text()

    def test_opp_voltages_follow_downstream_table_with_boost(self):
        table = opps(self.dts)
        self.assertTrue(table)
        for khz, (uv, _) in table.items():
            self.assertIn(khz, DOWNSTREAM_PVS2_1700MHZ, f"{khz} kHz not a downstream step")
            self.assertEqual(uv, DOWNSTREAM_PVS2_1700MHZ[khz] + DOWNSTREAM_BOOST_UV, f"{khz} kHz")

    def test_opps_stop_at_the_cap(self):
        table = opps(self.dts)
        self.assertEqual(max(table), MAX_KHZ)
        expected = [k for k in DOWNSTREAM_PVS2_1700MHZ if k <= MAX_KHZ]
        self.assertEqual(sorted(table), expected)

    def test_opps_match_the_speed_bin(self):
        for khz, (_, hw) in opps(self.dts).items():
            self.assertTrue(hw & (1 << SPEED_BIN), f"{khz} kHz not enabled for speed bin {SPEED_BIN}")

    def test_opp_voltages_fit_the_saw_regulators(self):
        for n in range(4):
            saw = block(self.dtsi, f"saw{n}_vreg: regulator {{")
            low = int(re.search(r"regulator-min-microvolt = <(\d+)>;", saw).group(1))
            high = int(re.search(r"regulator-max-microvolt = <(\d+)>;", saw).group(1))
            for khz, (uv, _) in opps(self.dts).items():
                self.assertTrue(low <= uv <= high, f"cpu{n} {khz} kHz {uv} uV")

    def test_each_cpu_has_its_own_clock_and_supply(self):
        for n in range(4):
            cpu = block(self.dts, f"&cpu{n} {{")
            self.assertIn(f"clocks = <&kraitcc {n}>;", cpu)
            self.assertIn("operating-points-v2 = <&cpu_opp_table>;", cpu)
            self.assertIn(f"cpu-supply = <&saw{n}_vreg>;", cpu)
            self.assertIn("#cooling-cells = <2>;", cpu)
            zone = block(self.dts, f"&{{/thermal-zones/cpu{n}-thermal}} {{")
            self.assertIn(f"trip = <&cpu_alert{n}>;", zone)
            self.assertIn(f"cooling-device = <&cpu{n} THERMAL_NO_LIMIT THERMAL_NO_LIMIT>;", zone)

    def test_l2_runs_at_its_top_rate_on_pinned_rails(self):
        # krait-cc forces an L2 it cannot read to 384 MHz, which halved CPU0
        # (probe 151). HTC's L2(14) is 1134 MHz with vdd_dig (S3) and
        # vdd_mem (L24) at 1.15 V.
        kraitcc = block(self.dts, "kraitcc: clock-controller {")
        self.assertIn("assigned-clocks = <&kraitcc 4>;", kraitcc)
        self.assertIn("assigned-clock-rates = <1134000000>;", kraitcc)
        for label in ("pm8921_s3: s3 {", "pm8921_l24: l24 {"):
            rail = block(self.dts, label)
            self.assertIn("regulator-always-on;", rail)
            self.assertIn("regulator-min-microvolt = <1150000>;", rail)
            self.assertIn("regulator-max-microvolt = <1150000>;", rail)

    def test_pvs_efuse_is_the_downstream_word(self):
        self.assertIn("pvs_efuse: pvs@c0 {\n\t\treg = <0xc0 0x4>;", self.dts)

    def test_defconfig_keeps_the_clock_and_voltage_drivers_modular(self):
        # A Krait clock or SAW voltage change that hangs the core must not hang
        # every boot: built in, panic=5 restarts into the same probe and only
        # the key combination gets the phone back to fastboot.
        config = DEFCONFIG.read_text().splitlines()
        for option in (
            "CONFIG_ARM_QCOM_CPUFREQ_NVMEM",
            "CONFIG_KPSS_XCC",
            "CONFIG_KRAITCC",
            "CONFIG_QCOM_SPM",
        ):
            self.assertIn(f"{option}=m", config)
        self.assertIn("CONFIG_CPU_THERMAL=y", config)

    def test_spm_regulator_does_not_divide_by_the_unset_step(self):
        self.assertNotIn("rdesc->uV_step", SPM.read_text())


if __name__ == "__main__":
    unittest.main()
