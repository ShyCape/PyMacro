# PyMacro Changelog

All notable updates and features added to **PyMacro** (macOS & Windows):

## v1.11.0 — Automatic Base & Addon Updater
- Added `updater.py` (`AppUpdater`) and `version.json` to automatically check GitHub on every launch for newer **PyMacro** base files (`app.py`, `macro_engine.py`, `addons.py`, `updater.py`, `requirements.txt`) and update all installed optional addons (preserving On/Off state).
- Updated [PyMacro.command](Mac%20PyMacro/PyMacro.command) and [Windows PyMacro.bat](Windows%20PyMacro/Windows%20PyMacro.bat) to run `updater.py` before launching the GUI, plus added a **Check for Updates** button in **Preferences**.

## v1.10.0 — UI Overhaul Addon & Preferences Keybinds
- Added **UI Overhaul** optional addon (`addons/ui_overhaul.json`) in **Preferences → Addons**.
- Saving a macro when **UI Overhaul** is active updates the currently open file in-place (`_current_macro_path`).
- Main configuration panel shows the currently open macro file details (`Open File`, `Macro Name`, `Repeat Count`, `Playback Speed`, `Move Sample`, `Record Mouse Moves`) and removes the old `Loop Steps` row.
- Moved all hotkey/keybind settings (`Record Hotkey`, `Play / Stop Hotkey`, `Screenshot Hotkey`, `Timeline Shot Key`, `Enable Screen Match Check`) into **Preferences → Keybinds**.
- Replaced `Screen Check` + `View Steps` in the main telemetry bar with **Open Scratch Editor** when **UI Overhaul** is active (fixing `Clear Macro` button clipping).

## v1.9.0 — Preferences, Optional Addons & GitHub Repo Structure
- Added **Preferences → Addons** (`addons.py`, `open_preferences_window`) so **Scratch Steps Workspace** and **Screenshot & Screen Match** can be downloaded, turned on/off, or uninstalled independently.
- Added lightweight **Basic Steps List** fallback when the Scratch Steps Workspace addon is turned off.
- Added `CHANGELOG.md`, `README.md`, `.gitignore`, and `addons/` manifests.

## v1.8.0 — PyMacro Rebrand & Entry Focus Fixes
- Renamed application, folders (`Mac PyMacro/`, `Windows PyMacro/`), and launchers (`PyMacro.command`, `Windows PyMacro.bat`, `Windows PyMacro.pyw`) to **PyMacro**.
- Fixed `<Delete>` / `<BackSpace>` inside Inspector text boxes deleting selected loop blocks.
- Added global click-outside-to-unfocus behavior for text boxes.

## v1.7.0 — Block Inspector Amount Controls & Multi-Block Dragging
- Moved Repeat/Wait amount configuration (`Number:` / `Infinite (∞)` / `Apply`) into the **Block Inspector**.
- Added group drag-reordering (`move_events`) so dragging any block in a multi-selection moves all selected blocks together.
- Fixed macOS trackpad/mouse-wheel scrolling (`compute_scroll_units`).
- Added full-width block hit-testing and marquee drag-selection.

## v1.6.0 — Scratch Block Menu, Standalone Control Blocks & Readable Key Durations
- Replaced `Key Down` + `Key Up` pairs in the editor with readable `Key <X> clicked/pressed for <ms/s>` blocks (`build_editor_blocks`).
- Added **Block Menu** with standalone clickable, draggable, and deletable `repeat_start`/`repeat_end`, `if_image`/`if_end`, and `wait` blocks.
- Made recording append onto existing macro steps instead of overwriting (`_record_base_offset`).

## v1.5.0 — Timeline Screenshots & Screen Match Editor
- Added **Timeline Screenshot Hotkey (`F7`)** to capture screenshots directly into the macro timeline with thumbnail previews.
- Added **Screen Match Check (`F8`)** and **Screen Match Editor** to select a target screen region, set match threshold, run recovery actions on mismatch, and restart from a chosen step.

## v1.4.0 — Cross-Platform Split & M1 8GB Optimizations
- Separated `Mac PyMacro/` and `Windows PyMacro/` into standalone folders with auto-updating dependency launchers.
- Increased default mouse move sampling gap to `50 ms` with `2 px` minimum delta deduplication, throttled UI progress updates (~20 Hz), and capped activity log lines at 500.

## v1.3.0 — Export / Import & macOS Crash Fix
- Added portable `.pymacro.json` **Export** and **Import** (replace or append).
- Fixed macOS `SIGTRAP` (`_dispatch_assert_queue_fail`) by caching `pynput` HIToolbox keyboard layout on the main thread (`ensure_macos_keycode_context_cached`).

## v1.0.0 — Initial PyMacro Recorder & Player
- Built dark-mode Tkinter UI and `pynput` macro engine recording mouse moves, drags, clicks, scrolls, single & multi-key presses, and simultaneous inputs.
