import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
FBDEV = (ROOT / "drivers/gpu/drm/msm/msm_fbdev.c").read_text()


class MsmFbdevTest(unittest.TestCase):
    def test_screen_buffer_is_flagged_as_system_memory(self):
        # fb_sys_read/write and sys_imageblit warn on every use otherwise
        fill = FBDEV.index("drm_fb_helper_fill_info(fbi, helper, sizes);")
        flag = FBDEV.index("fbi->flags |= FBINFO_VIRTFB;")
        buf = FBDEV.index("fbi->screen_buffer = msm_gem_get_vaddr(bo);")
        self.assertLess(fill, flag)
        self.assertLess(flag, buf)


if __name__ == "__main__":
    unittest.main()
