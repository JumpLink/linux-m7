#!/usr/bin/env python3
"""Source guard for the touch controller's supply."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DTS = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts").read_text()


class TouchSupplyTest(unittest.TestCase):
    def test_touch_vdd_is_pinned_above_the_brownout(self):
        # With 1800000-2950000 the regulator core left L15 at 1.8 V. The
        # s3202 reset as soon as it scanned a finger, NAKed the next read
        # ("Failed to read irqs, code=-6") and held its edge interrupt low.
        node = re.search(r"pm8921_l15: l15 \{(.*?)\n\t\t\};", DTS, re.DOTALL)
        self.assertIsNotNone(node)
        self.assertIn("regulator-min-microvolt = <2950000>;", node.group(1))
        self.assertIn("regulator-max-microvolt = <2950000>;", node.group(1))
        self.assertIn("vdd-supply = <&pm8921_l15>;", DTS)


if __name__ == "__main__":
    unittest.main()
