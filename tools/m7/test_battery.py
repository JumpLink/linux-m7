#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the PM8921 battery monitoring."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()


class BatteryConfigTest(unittest.TestCase):
    def test_the_pm8921_adc_is_built_in(self):
        # Battery voltage, temperature and id are XOADC channels.
        self.assertIn("CONFIG_QCOM_PM8XXX_XOADC=y\n", DEFCONFIG)

    def test_the_adc_channels_show_up_as_hwmon(self):
        self.assertIn("CONFIG_SENSORS_IIO_HWMON=y\n", DEFCONFIG)


if __name__ == "__main__":
    unittest.main()
