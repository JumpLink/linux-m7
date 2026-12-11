import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
RELEASE = (ROOT / "tools/m7/release.sh").read_text()
BUILD = (ROOT / "tools/m7/build.sh").read_text()


class ReleaseTest(unittest.TestCase):
    def test_a_published_image_carries_no_device_data(self):
        self.assertIn("unset M7_FIRMWARE_DIR M7_WIFI_TOOLS_DIR M7_WPA_SUPPLICANT_CONF", RELEASE)

    def test_a_release_builds_from_committed_sources(self):
        self.assertIn("git -C \"$root\" status --porcelain", RELEASE)

    def test_the_manifest_names_the_repository_the_source_lives_in(self):
        # The repository moved to the atoll-os organisation; a manifest that
        # still named JumpLink/linux-m7 pointed at a redirect, not the source.
        bench = (ROOT / "tools/m7/bench.sh").read_text()
        for script in (BUILD, bench):
            self.assertIn('"source": {"repository": "atoll-os/linux-m7"', script)

    def test_compile_only_stops_before_packing(self):
        stop = BUILD.index('if [ "${M7_COMPILE_ONLY:-0}" = 1 ]; then')
        self.assertLess(BUILD.index("modules_install"), stop)
        self.assertLess(stop, BUILD.index("--output \"$build/boot.img\""))

    def test_compile_only_does_not_need_mkbootimg(self):
        tools = BUILD.split("tools=(")[1].split(")")[0]
        self.assertNotIn("mkbootimg", tools)


if __name__ == "__main__":
    unittest.main()
