"""Unit tests for PyMacro optional Addons manager."""

import tempfile
import unittest
from pathlib import Path

from addons import ADDON_CATALOG, AddonManager


class TestAddonManager(unittest.TestCase):
    def test_catalog_contains_scratch_and_screenshot_addons(self) -> None:
        self.assertIn("scratch_editor", ADDON_CATALOG)
        self.assertIn("screenshot_tools", ADDON_CATALOG)
        self.assertIn("ui_overhaul", ADDON_CATALOG)

    def test_addons_start_optional_and_can_download_toggle_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = AddonManager(Path(tmpdir))
            self.assertFalse(mgr.is_active("scratch_editor"))
            self.assertFalse(mgr.is_active("screenshot_tools"))

            mgr.download_addon("scratch_editor")
            self.assertTrue(mgr.is_installed("scratch_editor"))
            self.assertTrue(mgr.is_active("scratch_editor"))

            mgr.set_enabled("scratch_editor", False)
            self.assertTrue(mgr.is_installed("scratch_editor"))
            self.assertFalse(mgr.is_active("scratch_editor"))

            mgr.set_enabled("scratch_editor", True)
            self.assertTrue(mgr.is_active("scratch_editor"))

            # Persistence across reload
            reloaded = AddonManager(Path(tmpdir))
            self.assertTrue(reloaded.is_active("scratch_editor"))

            reloaded.uninstall_addon("scratch_editor")
            self.assertFalse(reloaded.is_installed("scratch_editor"))
            self.assertFalse(reloaded.is_active("scratch_editor"))


if __name__ == "__main__":
    unittest.main()
