#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the HTC One M7 motion sensors."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
DTS = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts").read_text()


class MotionSensorTest(unittest.TestCase):
    def test_the_drivers_are_built_in(self):
        for option in ("BMC150_ACCEL", "AK8975", "IIO_ST_GYRO_3AXIS"):
            self.assertIn(f"CONFIG_{option}=y\n", DEFCONFIG)

    def test_the_chips_the_bench_identified(self):
        # Chip ids read over i2c on gsbi2: 0xf9, 0x48 and 0xd4.
        self.assertIn('compatible = "bosch,bma250e";\n\t\treg = <0x18>;', DTS)
        self.assertIn('compatible = "asahi-kasei,ak8963";\n\t\treg = <0x0d>;', DTS)
        self.assertIn('compatible = "st,l3gd20-gyro";\n\t\treg = <0x68>;', DTS)

    def test_the_accelerometer_interrupt_is_g_sensor_int(self):
        # G_SENSOR_INT is MSM GPIO 65 in the HTC board header.
        self.assertIn("<&tlmm_pinmux 65 IRQ_TYPE_EDGE_RISING>", DTS)


    def test_the_gyro_axes_follow_the_htc_axis_map(self):
        # r3gd20 platform data: axis_map_x 1, axis_map_y 0, negate_z.
        self.assertIn('mount-matrix = "0", "1", "0",\n\t\t\t       "1", "0", "0",\n\t\t\t       "0", "0", "-1";', DTS)


class AudioI2cTest(unittest.TestCase):
    def test_gsbi1_carries_the_speaker_amplifiers(self):
        # AUD_I2C_SDA/SCL are GPIO 20/21, GSBI1 at 400 kHz like HTC's pdata.
        self.assertIn("&gsbi1 {\n\tqcom,mode = <GSBI_PROT_I2C>;", DTS)
        self.assertIn("&gsbi1_i2c {\n\tclock-frequency = <400000>;", DTS)


if __name__ == "__main__":
    unittest.main()
