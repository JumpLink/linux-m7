import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SDIO = (ROOT / "drivers/net/wireless/broadcom/brcm80211/brcmfmac/sdio.c").read_text()


class WlanTraceTest(unittest.TestCase):
    def test_per_packet_details_do_not_flood_the_console(self):
        for marker in (
            "M7_WLAN_TRACE: ctrl_wait_enter",
            "M7_WLAN_TRACE: ctrl_wait_done",
            "M7_WLAN_TRACE: txctl_enter",
            "M7_WLAN_TRACE: txctl_done",
        ):
            self.assertIn(f'pr_debug("{marker}', SDIO)
            self.assertNotIn(f'pr_info("{marker}', SDIO)
        self.assertIn('pr_info_ratelimited("M7_WLAN_TRACE: rxctl_done', SDIO)
        self.assertNotIn('pr_info("M7_WLAN_TRACE: rxctl_done', SDIO)

    def test_attach_milestones_and_failures_remain_visible(self):
        for marker in (
            "M7_WLAN_TRACE: fw_callback err=",
            "M7_WLAN_TRACE: fw_code_done err=",
            "M7_WLAN_TRACE: nvram_done err=",
            "M7_WLAN_TRACE: attach_done err=",
            "M7_WLAN_TRACE: fw_callback_ready",
            "M7_WLAN_TRACE: txctl_bad_state",
        ):
            self.assertIn(f'pr_info("{marker}', SDIO)


if __name__ == "__main__":
    unittest.main()
