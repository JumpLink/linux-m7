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


if __name__ == "__main__":
    unittest.main()
