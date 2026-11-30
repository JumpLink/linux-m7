import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
MMCI = (ROOT / "drivers/mmc/host/mmci.c").read_text()


class MmciTraceTest(unittest.TestCase):
    def test_sdio_transfer_trace_is_rate_limited_and_identifies_the_address(self):
        self.assertEqual(MMCI.count("M7_MMC_TRACE:"), 1)
        self.assertIn('pr_info_ratelimited("M7_MMC_TRACE:', MMCI)
        self.assertIn("host->mrq->cmd->arg", MMCI)

    def test_only_firmware_sized_writes_consume_the_trace_budget(self):
        self.assertIn("!(data->flags & MMC_DATA_READ)", MMCI)
        self.assertIn("host->size == 32", MMCI)

    def test_fifo_traces_do_not_flood_the_console(self):
        self.assertNotIn("M7_MMC_TRACE: dataend", MMCI)
        self.assertNotIn("M7_MMC_TRACE: pio_read", MMCI)


if __name__ == "__main__":
    unittest.main()
