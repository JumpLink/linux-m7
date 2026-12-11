#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the HTC One M7 eMMC host, which stays off for now."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DTS = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts").read_text()


class EmmcTest(unittest.TestCase):
    def test_the_emmc_host_stays_off(self):
        # A udev blkid read hit the broken DMA path (NULL write in
        # vchan_tx_submit) and panic=5 reset the phone in a loop (2026-12-11).
        node = re.search(r"^&sdcc1 \{(.*?)^\};", DTS, re.S | re.M)
        self.assertIsNotNone(node)
        self.assertIn('status = "disabled";', node.group(1))


if __name__ == "__main__":
    unittest.main()
