#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Source guards for the HTC One M7 speaker path (LPASS MI2S to TFA9887)."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
DTS = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts").read_text()
DTSI = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064.dtsi").read_text()
LPASS = (ROOT / "sound/soc/qcom/lpass-apq8064.c").read_text()
TFA = (ROOT / "sound/soc/codecs/tfa989x.c").read_text()


class SpeakerPathTest(unittest.TestCase):
    def test_the_audio_drivers_are_modules(self):
        # Modules, so a bad probe can be kept out with a modprobe blacklist.
        self.assertIn("CONFIG_SND_SOC_QCOM=y\n", DEFCONFIG)
        for option in ("SND_SOC_LPASS_APQ8064", "SND_SOC_TFA989X", "SND_AUDIO_GRAPH_CARD2"):
            self.assertIn(f"CONFIG_{option}=m\n", DEFCONFIG)

    def test_the_mi2s_control_word_is_the_downstream_one(self):
        # HTC's audio_dma_msm8k.h: I2S_CTL(x) = 0x4 + 4x, MI2S is x = 2.
        self.assertIn(".i2sctrl_reg_base\t= 0x000c,", LPASS)
        self.assertEqual(len(re.findall(r"REG_FIELD_ID\(0x000c, \d+, \d+, 1, 0x4\)", LPASS)), 9)
        # DMACTL AUDIO_INTF 4 selects MI2S.
        self.assertIn("#define APQ8064_LPAIF_AUDINTF_MI2S\t4", LPASS)

    def test_the_lpass_node_uses_the_lcc_mi2s_clocks(self):
        self.assertIn('compatible = "qcom,apq8064-lpass-cpu";\n\t\t\treg = <0x28100000 0x10000>;', DTSI)
        self.assertIn("<GIC_SPI 85 IRQ_TYPE_EDGE_RISING>", DTSI)
        self.assertIn("<&lcc MI2S_OSR_CLK>", DTSI)

    def test_the_osr_rate_is_fixed_before_the_dai_enables_it(self):
        # The LCC rate-gates the OSR source and lpass-cpu enables it in
        # startup, so a later set_sysclk kept the 512 kHz reset rate and
        # played 2 s of audio in 5.9 s on the bench.
        self.assertIn("assigned-clocks = <&lcc MI2S_OSR_SRC>;\n\t\t\tassigned-clock-rates = <12288000>;", DTSI)
        self.assertNotIn("SNDRV_PCM_FMTBIT_S24", LPASS)
        self.assertNotIn("mclk-fs", DTS)

    def test_the_amplifiers_the_bench_identified(self):
        # Both answer on gsbi1 with revision 0x12, the TFA9895 value.
        self.assertIn('compatible = "nxp,tfa9887";\n\t\treg = <0x34>;', DTS)
        self.assertIn('compatible = "nxp,tfa9887";\n\t\treg = <0x35>;', DTS)
        self.assertIn('{ .compatible = "nxp,tfa9887", .data = &tfa9895_rev },', TFA)

    def test_the_mi2s_pins_leave_the_panel_reset_alone(self):
        # GPIO31 is the panel reset on this board, even though it muxes to mi2s.
        self.assertIn('pins = "gpio27", "gpio28", "gpio32";\n\t\tfunction = "mi2s";', DTS)

    def test_the_card_runs_the_cpu_as_clock_master(self):
        self.assertIn('mi2s_port: port {\n\t\tformat = "i2s";\n\t\tbitclock-master;\n\t\tframe-master;', DTS)

    def test_one_link_feeds_both_amplifiers(self):
        # simple-audio-card takes one codec per link and left 0x35 out.
        self.assertIn('compatible = "audio-graph-card2";', DTS)
        self.assertIn("remote-endpoint = <&speaker_amp_left_ep>;", DTS)
        self.assertIn("remote-endpoint = <&speaker_amp_right_ep>;", DTS)


if __name__ == "__main__":
    unittest.main()
