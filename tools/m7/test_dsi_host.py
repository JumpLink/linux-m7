import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
HOST = (ROOT / "drivers/gpu/drm/msm/dsi/dsi_host.c").read_text()


class DsiHostTest(unittest.TestCase):
    def test_power_on_treats_already_active_as_success(self):
        # pm_runtime_get_sync() returns 1 for an active device, which
        # `if (ret)` would report as a failure.
        start = HOST.index("M7_DSI_HOST_PM_BEGIN")
        window = HOST[start:start + 200]
        self.assertIn("pm_runtime_resume_and_get", window)
        self.assertNotIn("pm_runtime_get_sync", window)

    def test_version_read_enables_every_ahb_clock(self):
        body = HOST[HOST.index("dsi_get_config("):]
        body = body[:body.index("dsi_get_version(msm_host")]
        for clock in ('"iface"', '"bus"', '"core_mmss"'):
            self.assertIn(clock, body)


if __name__ == "__main__":
    unittest.main()
