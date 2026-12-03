import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
MSM = ROOT / "drivers/gpu/drm/msm"
CRTC = (MSM / "disp/mdp4/mdp4_crtc.c").read_text()
ENCODER = (MSM / "disp/mdp4/mdp4_dsi_encoder.c").read_text()
XML = (MSM / "registers/display/mdp4.xml").read_text()


class Mdp4CommandModeTest(unittest.TestCase):
    def kick_helper(self):
        body = CRTC[CRTC.index("static void mdp4_crtc_kick_cmd(struct drm_crtc *crtc)\n{"):]
        return body[:body.index("\n}\n")]

    def test_flush_kicks_the_overlay_processor_in_command_mode(self):
        body = CRTC[CRTC.index("mdp4_crtc_atomic_flush("):]
        body = body[:body.index("#define CURSOR_WIDTH")]
        self.assertIn("mdp4_crtc_kick_cmd(crtc)", body)
        helper = self.kick_helper()
        self.assertIn("!mdp4_crtc->cmd_mode", helper)
        self.assertIn("REG_MDP4_OVLP0_KICK", helper)

    def test_interface_choice_kicks_the_frame_the_first_flush_missed(self):
        # The first atomic flush runs before the encoder reports the interface,
        # so cmd_mode is still false and no kick happens; without a kick after
        # set_intf() the first flip never completes (flip_done timeout).
        body = CRTC[CRTC.index("void mdp4_crtc_set_intf"):]
        self.assertLess(body.index("mdp4_crtc_setup_blt(crtc);"),
                        body.index("mdp4_crtc_kick_cmd(crtc);"))

    def test_finished_overlay_kicks_the_dma_engine(self):
        self.assertIn("overlay_done.irqmask = MDP4_IRQ_OVERLAY0_DONE", CRTC)
        body = CRTC[CRTC.index("mdp4_crtc_overlay_done_irq("):]
        body = body[:body.index("\n}\n")]
        self.assertIn("REG_MDP4_DMA_P_KICK", body)
        helper = self.kick_helper()
        self.assertLess(helper.index("&mdp4_crtc->overlay_done"), helper.index("REG_MDP4_OVLP0_KICK"))

    def test_command_mode_blends_into_a_buffer_the_dma_engine_reads(self):
        body = CRTC[CRTC.index("static void mdp4_crtc_setup_blt(struct drm_crtc *crtc)\n{"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("mdp4_crtc_alloc_blt", body)
        self.assertIn("REG_MDP4_OVLP_CFG(ovlp), 0x08", body)
        # Both engines must use an address the MDP IOMMU translates: a physical
        # address faults (FAR in ctx0) and stalls the overlay processor.
        self.assertIn("REG_MDP4_OVLP_BASE(ovlp), mdp4_crtc->blt_iova", body)
        self.assertIn("REG_MDP4_DMA_SRC_BASE(dma), mdp4_crtc->blt_iova", body)
        self.assertIn("mdp4_crtc_setup_blt(crtc);", CRTC[CRTC.index("void mdp4_crtc_set_intf"):])

    def test_blt_buffer_is_contiguous_and_mapped_one_to_one(self):
        # The overlay writes the BLT buffer around the IOMMU (OVLP_BASE is a
        # physical address) while the DMA engine reads it through the IOMMU:
        # a contiguous buffer mapped IOVA == PA is right for both.
        body = CRTC[CRTC.index("static int mdp4_crtc_alloc_blt("):]
        body = body[:body.index("\n}\n")]
        self.assertIn("alloc_contig_pages(", body)
        self.assertIn("dma_map_page(", body)
        self.assertIn("iommu_map(domain, phys, phys,", body)
        self.assertIn("mdp4_crtc->blt_iova = phys;", body)

    def test_blt_buffer_prefers_the_reserved_region(self):
        body = CRTC[CRTC.index("static int mdp4_crtc_alloc_blt("):]
        body = body[:body.index("\n}\n")]
        self.assertLess(body.index("mdp4_crtc_blt_from_region("),
                        body.index("alloc_contig_pages("))
        helper = CRTC[CRTC.index("static int mdp4_crtc_blt_from_region("):]
        helper = helper[:helper.index("\n}\n")]
        self.assertIn('"memory-region"', helper)
        self.assertIn("IS_ALIGNED(res.start, SZ_1M)", helper)
        self.assertIn("resource_size(&res) < size", helper)

    def test_dts_reserves_the_blt_region_for_the_mdp(self):
        dts = (ROOT / "arch/arm/boot/dts/qcom/qcom-apq8064-htc-m7ul.dts").read_text()
        node = dts[dts.index("mdp4_blt: blt@8a000000"):]
        node = node[:node.index("};")]
        self.assertIn("reg = <0x8a000000 0x600000>;", node)
        self.assertIn("no-map;", node)
        # 1080 * 1920 * 3 bytes, rounded up to 1 MiB
        self.assertGreaterEqual(0x600000, 1080 * 1920 * 3)
        mdp = dts[dts.index("&mdp {"):]
        self.assertIn("memory-region = <&mdp4_blt>;", mdp[:mdp.index("};")])
        binding = (ROOT / "Documentation/devicetree/bindings/display/msm/mdp4.yaml").read_text()
        self.assertIn("memory-region:", binding)

    def test_no_diagnostic_parameters_are_left(self):
        self.assertNotIn("module_param(m7_", CRTC)
        self.assertNotIn("pr_emerg", CRTC)
        self.assertNotIn("module_param(m7_", (MSM / "disp/mdp4/mdp4_kms.c").read_text())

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


class Mdp4SoftVblankTest(unittest.TestCase):
    def test_vblank_request_starts_the_refresh_loop(self):
        irq = (MSM / "disp/mdp4/mdp4_irq.c").read_text()
        self.assertIn("mdp4_crtc_vblank_wanted(crtc, true)", irq)
        self.assertIn("mdp4_crtc_vblank_wanted(crtc, false)", irq)

    def test_dma_done_feeds_the_next_frame(self):
        irq = (MSM / "disp/mdp4/mdp4_irq.c").read_text()
        self.assertIn("mdp4_crtc_frame_done(crtc)", irq)

    def test_only_one_frame_is_in_flight(self):
        kick = CRTC[CRTC.index("static void mdp4_crtc_kick_cmd("):]
        kick = kick[:kick.index("\n}\n")]
        self.assertIn("frame_inflight", kick)
        self.assertIn("frame_dirty = true", kick)

    def test_disable_stops_the_worker_before_clocks_go_away(self):
        body = CRTC[CRTC.index("static void mdp4_crtc_atomic_disable("):]
        body = body[:body.index("\n}\n")]
        self.assertLess(body.index("enabled = false"),
                        body.index("cancel_delayed_work_sync"))
        self.assertLess(body.index("cancel_delayed_work_sync"),
                        body.index("mdp4_disable(mdp4_kms)"))

    def _body(self, name):
        body = CRTC[CRTC.index(f"static void {name}("):]
        return body[:body.index("\n}\n")]

    def test_an_empty_command_frame_is_never_flushed(self):
        # An overlay kicked with nothing staged hangs until reset (probe 149).
        flush = self._body("crtc_flush")
        self.assertIn("mdp4_crtc->cmd_mode && !flush", flush)
        self.assertLess(flush.index("cmd_mode && !flush"),
                        flush.index("REG_MDP4_OVERLAY_FLUSH"))

    def test_no_kick_while_the_registers_are_half_written(self):
        self.assertIn("updating = true", self._body("mdp4_crtc_atomic_begin"))
        flush = self._body("mdp4_crtc_atomic_flush")
        self.assertLess(flush.index("updating = false"),
                        flush.index("mdp4_crtc_kick_cmd(crtc)"))
        kick = self._body("mdp4_crtc_kick_cmd")
        self.assertLess(kick.index("mdp4_crtc->updating"),
                        kick.index("REG_MDP4_OVLP0_KICK"))

    def test_emptiness_follows_the_latched_registers(self):
        # crtc->state is swapped before the registers are written; a kick in
        # between started the overlay on a freed framebuffer (probe 151).
        kick = self._body("mdp4_crtc_kick_cmd")
        self.assertNotIn("plane_mask", kick)
        self.assertLess(kick.index("hw_empty"), kick.index("REG_MDP4_OVLP0_KICK"))
        self.assertIn("hw_empty = !flush", self._body("crtc_flush"))


if __name__ == "__main__":
    unittest.main()
