"""Unit tests for PyMacro auto-updater (base macro + installed addons)."""

import json
import tempfile
import unittest
from pathlib import Path

from addons import AddonManager
from updater import AppUpdater


class TestAppUpdater(unittest.TestCase):
    def test_check_and_update_base_downloads_newer_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_dir = Path(tmpdir)
            (app_dir / "version.json").write_text(
                json.dumps({"version": "1.10.0", "files": ["app.py"]}), encoding="utf-8"
            )
            (app_dir / "app.py").write_text("# old app", encoding="utf-8")

            def fake_fetcher(url: str) -> bytes:
                if url.endswith("/version.json"):
                    return json.dumps({"version": "1.11.0", "files": ["app.py"]}).encode("utf-8")
                if url.endswith("/Mac%20PyMacro/app.py"):
                    return b"# updated app"
                raise FileNotFoundError(url)

            upd = AppUpdater(app_dir, platform_folder="Mac PyMacro")
            res = upd.check_and_update_base(fetcher=fake_fetcher)
            self.assertTrue(res["updated"])
            self.assertEqual(res["new_version"], "1.11.0")
            self.assertEqual((app_dir / "app.py").read_text(encoding="utf-8"), "# updated app")
            local_ver = json.loads((app_dir / "version.json").read_text(encoding="utf-8"))["version"]
            self.assertEqual(local_ver, "1.11.0")

    def test_check_and_update_base_skips_when_latest_or_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_dir = Path(tmpdir)
            (app_dir / "version.json").write_text(
                json.dumps({"version": "1.11.0", "files": ["app.py"]}), encoding="utf-8"
            )

            upd = AppUpdater(app_dir, platform_folder="Mac PyMacro")
            res_same = upd.check_and_update_base(
                fetcher=lambda url: json.dumps({"version": "1.11.0", "files": ["app.py"]}).encode("utf-8")
            )
            self.assertFalse(res_same["updated"])

            def offline_fetcher(url: str) -> bytes:
                raise OSError("Network unreachable")

            res_off = upd.check_and_update_base(fetcher=offline_fetcher)
            self.assertFalse(res_off["updated"])

    def test_update_installed_addons_updates_only_installed_and_preserves_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_dir = Path(tmpdir)
            mgr = AddonManager(app_dir)
            mgr.download_addon("scratch_editor")
            mgr.set_enabled("scratch_editor", False)

            def fake_fetcher(url: str) -> bytes:
                if "scratch_editor.json" in url:
                    return json.dumps({
                        "id": "scratch_editor",
                        "name": "Scratch Steps Workspace",
                        "version": "1.1.0",
                        "description": "Updated description",
                    }).encode("utf-8")
                raise FileNotFoundError(url)

            upd = AppUpdater(app_dir, platform_folder="Mac PyMacro")
            updated = upd.update_installed_addons(mgr, fetcher=fake_fetcher)
            self.assertEqual(updated, ["scratch_editor"])
            self.assertFalse(mgr.is_enabled("scratch_editor"))
            self.assertFalse(mgr.is_installed("screenshot_tools"))
            self.assertEqual(mgr._state["scratch_editor"]["version"], "1.1.0")


if __name__ == "__main__":
    unittest.main()
