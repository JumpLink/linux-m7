#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the PM8921 battery monitoring."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
GAB = (ROOT / "drivers/power/supply/generic-adc-battery.c").read_text()
DTS = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts").read_text()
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

    def test_temperature_is_in_tenths_of_a_degree(self):
        # IIO reports millicelsius; scaled like a voltage it read 26 kC.
        self.assertIn("if (channel == GAB_TEMP)\n\t\t*result /= 100;", GAB)


class M7BatteryNodesTest(unittest.TestCase):
    def test_the_drivers_are_built_in(self):
        self.assertIn("CONFIG_GENERIC_ADC_BATTERY=y\n", DEFCONFIG)
        self.assertIn("CONFIG_CHARGER_GPIO=y\n", DEFCONFIG)

    def test_the_fuel_gauge_reads_vbat(self):
        self.assertIn('compatible = "adc-battery";', DTS)
        self.assertIn("io-channels = <&pm8921_xoadc 0x00 0x01>,", DTS)
        self.assertIn("monitored-battery = <&battery>;", DTS)

    def test_the_fuel_gauge_reads_batt_therm(self):
        # XOADC channel 8 read a plausible 26-27 °C on the bench.
        self.assertIn('io-channel-names = "voltage", "temperature";', DTS)
        self.assertIn("<&pm8921_xoadc 0x00 0x08>;", DTS)

    def test_the_cable_is_pm8921_gpio_32_active_low(self):
        # CABLE_IN_N = PMGPIO(32) in the HTC board header.
        self.assertIn("gpios = <&pm8921_gpio 32 GPIO_ACTIVE_LOW>;", DTS)

    def test_one_ocv_table_per_temperature(self):
        self.assertIn("ocv-capacity-celsius = <(-20) (-10) 0 10 20 30 40>;", DTS)
        for i in range(7):
            self.assertIn(f"ocv-capacity-table-{i} = ", DTS)
        self.assertNotIn("ocv-capacity-table-7", DTS)


if __name__ == "__main__":
    unittest.main()
