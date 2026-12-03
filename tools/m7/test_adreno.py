#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the Adreno 320 bring-up."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
A3XX_GPU = ROOT / "drivers/gpu/drm/msm/adreno/a3xx_gpu.c"


def function_body(source, declaration):
    match = re.search(rf"{declaration}\(.*?\n\}}", source, re.DOTALL)
    if not match:
        raise AssertionError(f"{declaration}() not found")
    return match.group(0)


class A3xxHwInitTest(unittest.TestCase):
    def test_hw_init_starts_from_a_soft_reset(self):
        # Probe 155: the first CP_ME_INIT after boot timed out, and only the
        # hangcheck recovery, which pulses RBBM_SW_RESET_CMD, made the GPU
        # work. Every later hw_init succeeded.
        init = function_body(A3XX_GPU.read_text(), r"static int a3xx_hw_init")

        reset = init.index("gpu_write(gpu, REG_A3XX_RBBM_SW_RESET_CMD, 1);")
        release = init.index("gpu_write(gpu, REG_A3XX_RBBM_SW_RESET_CMD, 0);")
        self.assertLess(reset, release)
        self.assertLess(release, init.index("adreno_hw_init(gpu)"))
        self.assertLess(release, init.index("a3xx_me_init(gpu)"))


if __name__ == "__main__":
    unittest.main()
