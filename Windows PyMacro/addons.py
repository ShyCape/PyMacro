"""Optional Addons manager for PyMacro (Scratch Steps Workspace, Screenshot & Screen Match)."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional


ADDON_CATALOG: Dict[str, Dict[str, Any]] = {
    "scratch_editor": {
        "name": "Scratch Steps Workspace",
        "version": "1.0.0",
        "description": (
            "Visual Scratch-style block editor, Block Menu (Repeat, If Match Image, Wait), "
            "drag-and-drop reordering, marquee selection, and Block Inspector."
        ),
        "dependencies": [],
    },
    "screenshot_tools": {
        "name": "Screenshot & Screen Match",
        "version": "1.0.0",
        "description": (
            "Timeline Screenshot hotkey (F7), Screen Match Check (F8), "
            "screen region selector, and mismatch recovery actions."
        ),
        "dependencies": ["Pillow>=10.0.0"],
    },
    "ui_overhaul": {
        "name": "UI Overhaul",
        "version": "1.0.0",
        "description": (
            "Shows currently open macro details in the main panel, saves directly to the open file, "
            "and moves all keybinds into Preferences -> Keybinds."
        ),
        "dependencies": [],
    },
}


class AddonManager:
    """Manages downloading, enabling/disabling, and uninstalling optional PyMacro addons."""

    def __init__(
        self,
        base_dir: Path,
        repo_raw_base: Optional[str] = None,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.repo_raw_base = repo_raw_base
        self.config_path = self.base_dir / "addons_config.json"
        self.addons_dir = self.base_dir / "installed_addons"
        self._state: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if self.config_path.is_file():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._state = data
            except Exception:
                self._state = {}
        for addon_id in ADDON_CATALOG:
            self._state.setdefault(
                addon_id, {"installed": False, "enabled": False, "version": ADDON_CATALOG[addon_id]["version"]}
            )

    def _save(self) -> None:
        self.config_path.write_text(json.dumps(self._state, indent=2), encoding="utf-8")

    def is_installed(self, addon_id: str) -> bool:
        return bool(self._state.get(addon_id, {}).get("installed", False))

    def is_enabled(self, addon_id: str) -> bool:
        return bool(self._state.get(addon_id, {}).get("enabled", False))

    def is_active(self, addon_id: str) -> bool:
        return self.is_installed(addon_id) and self.is_enabled(addon_id)

    def download_addon(
        self,
        addon_id: str,
        fetcher: Optional[Callable[[str], bytes]] = None,
    ) -> Dict[str, Any]:
        """Download/install an optional addon manifest into installed_addons/ and enable it."""
        if addon_id not in ADDON_CATALOG:
            raise ValueError(f"Unknown addon: {addon_id}")

        meta = dict(ADDON_CATALOG[addon_id])
        meta["id"] = addon_id

        if self.repo_raw_base:
            url = f"{self.repo_raw_base.rstrip('/')}/addons/{addon_id}.json"
            try:
                if fetcher is not None:
                    raw = fetcher(url)
                else:
                    with urllib.request.urlopen(url, timeout=5) as resp:
                        raw = resp.read()
                remote_meta = json.loads(raw.decode("utf-8"))
                if isinstance(remote_meta, dict):
                    meta.update(remote_meta)
            except Exception:
                # Fall back to bundled catalog metadata when offline
                pass

        self.addons_dir.mkdir(parents=True, exist_ok=True)
        (self.addons_dir / f"{addon_id}.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        self._state[addon_id] = {
            "installed": True,
            "enabled": True,
            "version": meta.get("version", "1.0.0"),
        }
        self._save()
        return meta

    def set_enabled(self, addon_id: str, enabled: bool) -> None:
        if addon_id not in ADDON_CATALOG:
            raise ValueError(f"Unknown addon: {addon_id}")
        if not self.is_installed(addon_id):
            raise RuntimeError(f"Addon '{addon_id}' is not installed.")
        self._state[addon_id]["enabled"] = bool(enabled)
        self._save()

    def uninstall_addon(self, addon_id: str) -> None:
        if addon_id not in ADDON_CATALOG:
            return
        manifest = self.addons_dir / f"{addon_id}.json"
        if manifest.is_file():
            manifest.unlink()
        self._state[addon_id] = {
            "installed": False,
            "enabled": False,
            "version": ADDON_CATALOG[addon_id]["version"],
        }
        self._save()
