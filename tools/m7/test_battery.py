#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the PM8921 battery monitoring."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
GAB = (ROOT / "drivers/power/supply/generic-adc-battery.c").read_text()
XOADC = (ROOT / "drivers/iio/adc/qcom-pm8xxx-xoadc.c").read_text()


class BatteryConfigTest(unittest.TestCase):
    def test_the_pm8921_adc_is_built_in(self):
        # Battery voltage, temperature and id are XOADC channels.
        self.assertIn("CONFIG_QCOM_PM8XXX_XOADC=y\n", DEFCONFIG)

    def test_the_adc_channels_show_up_as_hwmon(self):
        self.assertIn("CONFIG_SENSORS_IIO_HWMON=y\n", DEFCONFIG)


class XoadcInputSelectionTest(unittest.TestCase):
    def test_each_channel_keeps_its_input_selection(self):
        # Without it every PM8921 channel read XO_IN: all codes were ~49630.
        self.assertIn("ch->amux_ip_rsv = hwchan->amux_ip_rsv;", XOADC)
        self.assertIn("ch->amux_ip_rsv = rsv;", XOADC)

    def test_codes_below_zero_stay_below_zero(self):
        # 0.625V read 62151 = -3385: the calibration slope came out negative.
        self.assertIn("#define XOADC_CODE_BIAS\t\t\t\t0x4000", XOADC)
        self.assertIn("((msb << 8) | lsb) + XOADC_CODE_BIAS;", XOADC)

    def test_processed_voltages_are_millivolts(self):
        # iio-hwmon and adc-battery read in_voltage*_input as millivolts.
        self.assertIn("*val2 = 1000;\n\t\t\treturn IIO_VAL_FRACTIONAL;", XOADC)


class AdcBatteryCapacityTest(unittest.TestCase):
    def test_capacity_comes_from_the_ocv_table(self):
        self.assertIn("power_supply_batinfo_ocv2cap(info, uv, temp)", GAB)
        self.assertIn("case POWER_SUPPLY_PROP_CAPACITY:", GAB)

    def test_capacity_needs_a_voltage_channel(self):
        self.assertIn("if (adc_bat->channel[GAB_VOLTAGE]) {", GAB)


if __name__ == "__main__":
    unittest.main()
