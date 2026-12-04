#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the Adreno 320 bring-up."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
A3XX_GPU = ROOT / "drivers/gpu/drm/msm/adreno/a3xx_gpu.c"
MSM_GPU = ROOT / "drivers/gpu/drm/msm/msm_gpu.c"
MSM_DEVFREQ = ROOT / "drivers/gpu/drm/msm/msm_gpu_devfreq.c"
DTS = ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts"
DTSI = ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064.dtsi"
DEFCONFIG = ROOT / "arch/arm/configs/m7_defconfig"
# HTC board-m7-gpu.c pwrlevels, with the APQ8064AB top level.
DOWNSTREAM_GPU_HZ = {450000000, 320000000, 200000000, 128000000, 27000000}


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



class A3xxDevfreqTest(unittest.TestCase):
    def test_devfreq_is_built_in(self):
        # Probe 157: "Couldn't initialize GPU devfreq" was the stub of an
        # unset CONFIG_PM_DEVFREQ, and the GPU stayed at 450 MHz.
        config = DEFCONFIG.read_text().splitlines()
        self.assertIn("CONFIG_PM_DEVFREQ=y", config)
        self.assertIn("CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y", config)

    def test_busy_counter_is_rebased_after_hw_init(self):
        # Probe 158: resume sampled RBBM_PERFCTR_RBBM_1, then hw_init's soft
        # reset cleared it, and the next sample wrapped into the
        # WARN_ON(busy_time > ~0LU) on 32-bit.
        hw_init = function_body(MSM_GPU.read_text(), r"int msm_gpu_hw_init")
        rebase = function_body(MSM_DEVFREQ.read_text(), r"void msm_devfreq_hw_init")

        self.assertLess(hw_init.index("gpu->funcs->hw_init(gpu)"),
                        hw_init.index("msm_devfreq_hw_init(gpu);"))
        self.assertIn("df->busy_cycles = gpu->funcs->gpu_busy(gpu, &sample_rate);", rebase)

    def test_busy_cycles_come_from_the_busy_power_counter(self):
        # Probe 159: RBBM_PERFCTR_RBBM_1 advanced exactly like PWR_0, 225 M
        # cycles per 0.5 s at 450 MHz, while PWR_1 counted ~15 % under
        # es2gears. devfreq read load=100 and never left 450 MHz.
        busy = function_body(A3XX_GPU.read_text(), r"static u64 a3xx_gpu_busy")

        self.assertIn("gpu_read64(gpu, REG_A3XX_RBBM_PERFCTR_PWR_1_LO)", busy)
        self.assertNotIn("RBBM_PERFCTR_RBBM_1", busy.split("*/")[-1])

    def test_opp_table_has_the_downstream_levels(self):
        source = DTSI.read_text() + DTS.read_text()
        rates = {int(hz) for hz in re.findall(r"opp-hz = /bits/ 64 <(\d+)>;", source)}
        board = DTS.read_text()
        self.assertIn("&gpu_opp_table {", board)
        self.assertLessEqual(DOWNSTREAM_GPU_HZ, rates)


if __name__ == "__main__":
    unittest.main()
