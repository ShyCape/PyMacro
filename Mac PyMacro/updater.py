"""Auto-updater for PyMacro base files and installed optional addons."""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from addons import ADDON_CATALOG, AddonManager


DEFAULT_REPO_RAW_BASE = "https://raw.githubusercontent.com/ShyCape/PyMacro/main"
DEFAULT_BASE_FILES = ["app.py", "macro_engine.py", "addons.py", "updater.py", "requirements.txt"]


def _parse_version(ver: str) -> Tuple[int, ...]:
    parts: List[int] = []
    for token in str(ver).strip().lstrip("v").split("."):
        try:
            parts.append(int(token))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _default_fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=4) as resp:
        return resp.read()


class AppUpdater:
    """Checks GitHub raw repo for newer base PyMacro files and updates installed addons."""

    def __init__(
        self,
        app_dir: Path,
        platform_folder: Optional[str] = None,
        repo_raw_base: str = DEFAULT_REPO_RAW_BASE,
    ) -> None:
        self.app_dir = Path(app_dir)
        self.platform_folder = platform_folder or (
            "Windows PyMacro" if sys.platform.startswith("win") else "Mac PyMacro"
        )
        self.repo_raw_base = repo_raw_base.rstrip("/")
        self.version_path = self.app_dir / "version.json"

    def local_version(self) -> str:
        if self.version_path.is_file():
            try:
                data = json.loads(self.version_path.read_text(encoding="utf-8"))
                return str(data.get("version", "0.0.0"))
            except Exception:
                pass
        return "0.0.0"

    def check_and_update_base(
        self, fetcher: Optional[Callable[[str], bytes]] = None
    ) -> Dict[str, Any]:
        """Check remote version.json and download updated base files if remote is newer."""
        fetch = fetcher or _default_fetch
        local_ver = self.local_version()
        try:
            raw = fetch(f"{self.repo_raw_base}/version.json")
            remote_meta = json.loads(raw.decode("utf-8"))
            remote_ver = str(remote_meta.get("version", "0.0.0"))
        except Exception as exc:
            return {"updated": False, "old_version": local_ver, "new_version": local_ver, "error": str(exc)}

        if _parse_version(remote_ver) <= _parse_version(local_ver):
            return {"updated": False, "old_version": local_ver, "new_version": local_ver}

        files = list(remote_meta.get("files") or DEFAULT_BASE_FILES)
        folder_enc = urllib.parse.quote(self.platform_folder)
        updated_files: List[str] = []
        for rel_name in files:
            file_enc = urllib.parse.quote(str(rel_name))
            url = f"{self.repo_raw_base}/{folder_enc}/{file_enc}"
            try:
                content = fetch(url)
                target = self.app_dir / rel_name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                updated_files.append(str(rel_name))
            except Exception:
                continue

        if updated_files:
            self.version_path.write_text(json.dumps(remote_meta, indent=2), encoding="utf-8")

        return {
            "updated": bool(updated_files),
            "old_version": local_ver,
            "new_version": remote_ver,
            "files": updated_files,
        }

    def update_installed_addons(
        self,
        addon_manager: AddonManager,
        fetcher: Optional[Callable[[str], bytes]] = None,
    ) -> List[str]:
        """Update all currently installed addons from GitHub while preserving enabled state."""
        fetch = fetcher or _default_fetch
        updated_ids: List[str] = []

        for addon_id in list(ADDON_CATALOG.keys()):
            if not addon_manager.is_installed(addon_id):
                continue
            url = f"{self.repo_raw_base}/addons/{addon_id}.json"
            try:
                raw = fetch(url)
                remote_meta = json.loads(raw.decode("utf-8"))
                if not isinstance(remote_meta, dict):
                    continue
                remote_ver = str(remote_meta.get("version", "1.0.0"))
                cur_ver = str(addon_manager._state.get(addon_id, {}).get("version", "0.0.0"))
                if _parse_version(remote_ver) > _parse_version(cur_ver):
                    addon_manager.addons_dir.mkdir(parents=True, exist_ok=True)
                    (addon_manager.addons_dir / f"{addon_id}.json").write_text(
                        json.dumps(remote_meta, indent=2), encoding="utf-8"
                    )
                    addon_manager._state[addon_id]["version"] = remote_ver
                    addon_manager._save()
                    updated_ids.append(addon_id)
            except Exception:
                continue

        return updated_ids


def main() -> None:
    app_dir = Path(__file__).resolve().parent
    upd = AppUpdater(app_dir)
    base_res = upd.check_and_update_base()
    if base_res.get("updated"):
        print(f"Updated PyMacro base: v{base_res['old_version']} -> v{base_res['new_version']}")
    mgr = AddonManager(app_dir, repo_raw_base=DEFAULT_REPO_RAW_BASE)
    addons_updated = upd.update_installed_addons(mgr)
    if addons_updated:
        print(f"Updated addons: {', '.join(addons_updated)}")


if __name__ == "__main__":
    main()
