#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Kernel options the GNOME desktop stack needs on the HTC One M7."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFCONFIG = (ROOT / "arch/arm/configs/m7_defconfig").read_text().splitlines()


class DesktopConfigTest(unittest.TestCase):
    def test_user_namespaces_for_bubblewrap(self):
        # CONFIG_EXPERT turns NAMESPACES off by default; bubblewrap (glycin
        # image loaders, Flatpak) needs an unprivileged user namespace.
        self.assertIn("CONFIG_NAMESPACES=y", DEFCONFIG)
        self.assertIn("CONFIG_USER_NS=y", DEFCONFIG)

    def test_acls_on_tmpfs_for_the_session(self):
        # logind and udev grant device and /run/user access through ACLs.
        self.assertIn("CONFIG_TMPFS_POSIX_ACL=y", DEFCONFIG)


if __name__ == "__main__":
    unittest.main()
