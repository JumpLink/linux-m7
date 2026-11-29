import pathlib
import unittest

PANEL = pathlib.Path(__file__).resolve().parents[2].joinpath(
    "drivers/gpu/drm/panel/panel-htc-m7ul.c").read_text()


class PanelWindowTest(unittest.TestCase):
    def enable_body(self):
        body = PANEL[PANEL.index("static int m7ul_panel_enable("):]
        return body[:body.index("\n}\n")]

    def test_enable_sets_the_write_window_before_display_on(self):
        # Without 0x2a/0x2b the panel drops the pixels of the MDP command-mode
        # stream (verified on hardware: DCS-DMA fills worked, MDP frames did not).
        body = self.enable_body()
        self.assertIn("mipi_dsi_dcs_set_column_address_multi(&dsi_ctx, 0, 1080 - 1)", body)
        self.assertIn("mipi_dsi_dcs_set_page_address_multi(&dsi_ctx, 0, 1920 - 1)", body)
        self.assertLess(body.index("set_page_address_multi"),
                        body.index("mipi_dsi_dcs_set_display_on_multi"))

    def test_window_matches_the_panel_mode(self):
        mode = PANEL[PANEL.index("m7ul_panel_mode = {"):]
        self.assertIn(".hdisplay = 1080", mode)
        self.assertIn(".vdisplay = 1920", mode)


class PanelBacklightTest(unittest.TestCase):
    def backlight_body(self):
        body = PANEL[PANEL.index("static void m7ul_backlight_on("):]
        return body[:body.index("\n}\n")]

    def test_pin_is_raised_before_the_pwm_ic_is_read(self):
        # The PWM IC answers only while BL_HW_EN is high (-ENXIO before).
        body = self.backlight_body()
        self.assertLess(body.index("gpiod_set_value_cansleep(ctx->backlight_gpio, 1)"),
                        body.index("i2c_smbus_read_byte_data"))

    def test_revision_two_sequence_matches_the_vendor(self):
        seq = PANEL[PANEL.index("m7ul_pwm_rev2_init[] = {"):]
        seq = seq[:seq.index("};")]
        for pair in ("0x50, 0x02", "0x01, 0x09", "0x02, 0x78", "0x05, 0x14", "0x00, 0x04"):
            self.assertIn(pair, seq)

    def test_failure_switches_the_pin_off_again(self):
        body = self.backlight_body()
        self.assertGreaterEqual(body.count("gpiod_set_value_cansleep(ctx->backlight_gpio, 0)"), 2)

    def test_enable_turns_the_backlight_on_last(self):
        body = PANEL[PANEL.index("static int m7ul_panel_enable("):]
        body = body[:body.index("\n}\n")]
        self.assertLess(body.index("set_display_on_multi"), body.index("m7ul_backlight_on(ctx)"))


if __name__ == "__main__":
    unittest.main()
