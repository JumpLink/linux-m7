import pathlib
import tempfile
import unittest

from tools.m7.modorder import load_order, main, module_name


def fake_module(path, depends):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x7fELF\0license=GPL\0depends=" + depends.encode() + b"\0retpoline=Y\0")
    return path


class ModorderTest(unittest.TestCase):
    def test_dependencies_load_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            modules = {
                "msm": fake_module(root / "drivers/msm.ko", "drm_kms_helper,gpu_sched"),
                "drm_kms_helper": fake_module(root / "drm_kms_helper.ko", ""),
                "gpu_sched": fake_module(root / "gpu-sched.ko", "drm_kms_helper"),
                "panel_htc_m7ul": fake_module(root / "panel-htc-m7ul.ko", "msm"),
            }
            order = load_order(modules)
            self.assertLess(order.index("drm_kms_helper"), order.index("gpu_sched"))
            self.assertLess(order.index("gpu_sched"), order.index("msm"))
            self.assertLess(order.index("msm"), order.index("panel_htc_m7ul"))

    def test_roots_pull_in_only_their_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            modules = {
                "msm": fake_module(root / "msm.ko", "gpu_sched"),
                "gpu_sched": fake_module(root / "gpu_sched.ko", ""),
                "tuner": fake_module(root / "tuner.ko", ""),
            }
            self.assertEqual(load_order(modules, ["msm"]), ["gpu_sched", "msm"])
            with self.assertRaises(ValueError):
                load_order(modules, ["absent"])

    def test_missing_dependency_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            modules = {"msm": fake_module(root / "msm.ko", "absent")}
            with self.assertRaises(ValueError):
                load_order(modules)

    def test_dashes_become_underscores(self):
        self.assertEqual(module_name(pathlib.Path("panel-htc-m7ul.ko")), "panel_htc_m7ul")

    def test_main_flattens_and_writes_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            fake_module(root / "in/a/b.ko", "")
            fake_module(root / "in/c/a.ko", "b")
            self.assertEqual(main([str(root / "in"), str(root / "out")]), 0)
            self.assertEqual((root / "out/order").read_text(), "b\na\n")
            self.assertTrue((root / "out/a.ko").is_file())


if __name__ == "__main__":
    unittest.main()
