import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
MSM = ROOT / "drivers/gpu/drm/msm"
CRTC = (MSM / "disp/mdp4/mdp4_crtc.c").read_text()
ENCODER = (MSM / "disp/mdp4/mdp4_dsi_encoder.c").read_text()
XML = (MSM / "registers/display/mdp4.xml").read_text()


class Mdp4CommandModeTest(unittest.TestCase):
    def test_flush_kicks_the_overlay_processor_in_command_mode(self):
        body = CRTC[CRTC.index("mdp4_crtc_atomic_flush("):]
        body = body[:body.index("#define CURSOR_WIDTH")]
        self.assertIn("if (mdp4_crtc->cmd_mode)", body)
        self.assertIn("REG_MDP4_OVLP0_KICK", body)

    def test_finished_overlay_kicks_the_dma_engine(self):
        self.assertIn("overlay_done.irqmask = MDP4_IRQ_OVERLAY0_DONE", CRTC)
        body = CRTC[CRTC.index("mdp4_crtc_overlay_done_irq("):]
        body = body[:body.index("}")]
        self.assertIn("REG_MDP4_DMA_P_KICK", body)
        flush = CRTC[CRTC.index("mdp4_crtc_atomic_flush("):]
        flush = flush[:flush.index("#define CURSOR_WIDTH")]
        self.assertLess(flush.index("&mdp4_crtc->overlay_done"), flush.index("REG_MDP4_OVLP0_KICK"))

    def test_the_interface_choice_reaches_the_crtc(self):
        self.assertIn("mdp4_crtc->cmd_mode = intf == INTF_DSI_CMD", CRTC)

    def test_command_mode_selects_the_stream_and_skips_the_timing_generator(self):
        body = ENCODER[ENCODER.index("mdp4_dsi_encoder_enable("):]
        body = body[:body.index("enabled = true")]
        self.assertIn("REG_MDP4_DSI_STREAM_SEL, 0x10", body)
        self.assertIn("REG_MDP4_DSI_TRIGGER_SEL, 0", body)
        cmd, video = body.split("} else {")
        self.assertNotIn("REG_MDP4_DSI_ENABLE", cmd)
        self.assertIn("REG_MDP4_DSI_ENABLE", video)

    def test_registers_are_declared(self):
        self.assertIn('offset="0x000a0" name="DSI_STREAM_SEL"', XML)
        self.assertIn('offset="0x000a4" name="DSI_TRIGGER_SEL"', XML)


if __name__ == "__main__":
    unittest.main()
