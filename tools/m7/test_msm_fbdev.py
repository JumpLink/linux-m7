import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text()
FBDEV = (ROOT / "drivers/gpu/drm/msm/msm_fbdev.c").read_text()


class MsmFbdevTest(unittest.TestCase):
    def test_screen_buffer_is_flagged_as_system_memory(self):
        # fb_sys_read/write and sys_imageblit warn on every use otherwise
        fill = FBDEV.index("drm_fb_helper_fill_info(fbi, helper, sizes);")
        flag = FBDEV.index("fbi->flags |= FBINFO_VIRTFB;")
        buf = FBDEV.index("fbi->screen_buffer = msm_gem_get_vaddr(bo);")
        self.assertLess(fill, flag)
        self.assertLess(flag, buf)

    def test_console_font_fits_the_panel(self):
        # 8x16 is tiny on 1080x1920; get_default_font() prefers Terminus 16x32
        self.assertRegex(DEFCONFIG, r"(?m)^CONFIG_FONTS=y$")
        self.assertRegex(DEFCONFIG, r"(?m)^CONFIG_FONT_TER16x32=y$")


if __name__ == "__main__":
    unittest.main()
