"""UI tests for PyMacro Steps window."""

import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import ttk
import unittest

from addons import AddonManager
from app import MacroApp, compute_scroll_units


def _collect_button_texts(widget: tk.Misc) -> list[str]:
    texts = []
    for child in widget.winfo_children():
        if child.winfo_class() in ("TButton", "Button"):
            texts.append(str(child.cget("text")))
        texts.extend(_collect_button_texts(child))
    return texts


class TestMacroAppUI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = tk.Tk()
        self.root.withdraw()
        mgr = AddonManager(Path(self._tmpdir.name))
        mgr.download_addon("scratch_editor")
        mgr.download_addon("screenshot_tools")
        self.app = MacroApp(self.root, addon_manager=mgr)

    def tearDown(self) -> None:
        self.app.engine.stop_hotkey_listener()
        self.root.destroy()
        self._tmpdir.cleanup()

    def test_steps_window_has_save_load_import_export_buttons(self) -> None:
        self.app.open_steps_window()
        self.assertIsNotNone(self.app.steps_window)
        texts = _collect_button_texts(self.app.steps_window)
        for label in ("Save", "Load", "Import", "Export", "Delete Selected", "Refresh", "Close"):
            self.assertIn(label, texts)
        self.assertNotIn("Loop Selected Steps", texts)

    def test_screen_editor_opens_with_region_and_recovery_controls(self) -> None:
        self.app.open_screen_editor()
        self.assertIsNotNone(self.app.screen_editor_window)
        texts = _collect_button_texts(self.app.screen_editor_window)
        for label in ("Take Screenshot", "Clear Region", "Load Recovery Macro", "Use Current Macro", "Close"):
            self.assertIn(label, texts)

    def test_steps_window_renders_scratch_blocks(self) -> None:
        self.app.engine.events = [
            {"type": "move", "t": 0.05, "x": 100.0, "y": 200.0},
            {"type": "click", "t": 0.10, "x": 100.0, "y": 200.0, "button": "left", "pressed": True},
            {"type": "key", "t": 0.20, "is_special": False, "name": None, "char": "w", "vk": None, "pressed": True},
            {"type": "screenshot", "t": 0.30, "image_path": "MacroImages/shot.png", "label": "shot.png"},
        ]
        self.app.open_steps_window()
        self.assertIsNotNone(self.app.steps_canvas)
        self.assertGreater(len(self.app.steps_canvas.find_all()), 0)

    def test_buttons_use_full_hit_area_theme_and_full_cell_sticky(self) -> None:
        self.root.update_idletasks()
        self.assertEqual(ttk.Style().theme_use(), "clam")
        self.assertGreaterEqual(self.app.record_btn.winfo_reqwidth(), 80)
        self.assertIn("e", self.app.record_btn.grid_info()["sticky"])
        self.assertIn("w", self.app.record_btn.grid_info()["sticky"])

    def test_steps_window_has_delete_button_and_deletes_selected_step(self) -> None:
        self.app.engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.2, "x": 20.0, "y": 20.0},
        ]
        self.app.open_steps_window()
        texts = _collect_button_texts(self.app.steps_window)
        self.assertIn("Delete Selected", texts)
        self.app._selected_step_indices = {0}
        self.app._delete_selected_steps()
        self._delete_res = self.app.engine.events
        self.assertEqual(len(self.app.engine.events), 1)
        self.assertEqual(self.app.engine.events[0]["x"], 20.0)

    def test_steps_window_has_scratch_block_palette_and_insertable_blocks(self) -> None:
        self.app.open_steps_window()
        texts = _collect_button_texts(self.app.steps_window)
        for label in ("+ Repeat [ ]", "+ If Match Image", "+ Wait [ ]s", "Apply"):
            self.assertIn(label, texts)
        for removed in ("+ Repeat (∞)", "+ Repeat (N)", "+ Number", "+ Infinite (∞)"):
            self.assertNotIn(removed, texts)

        self.app._insert_repeat_block(count=2)
        self.app._inspector_mode_var.set("infinite")
        self.app._apply_inspector_amount()
        self.assertEqual(self.app.engine.events[0]["count"], 0)
        self.app._inspector_mode_var.set("finite")
        self.app._inspector_amount_var.set("7")
        self.app._apply_inspector_amount()
        self.assertEqual(self.app.engine.events[0]["count"], 7)

        self.app._insert_if_image_block()
        types = [ev["type"] for ev in self.app.engine.events]
        self.assertEqual(types, ["repeat_start", "if_image", "if_end", "repeat_end"])
        self.assertEqual(len(self.app._editor_blocks), 4)

    def test_clicking_right_side_of_block_and_drag_select_range(self) -> None:
        self.app.engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.1, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.2, "x": 30.0, "y": 30.0},
        ]
        self.app.open_steps_window()
        self.root.update_idletasks()
        self.assertEqual(len(self.app._block_y_bounds), 3)

        _, y1_mid_top, y1_mid_bot = self.app._block_y_bounds[1]
        mid_y = int((y1_mid_top + y1_mid_bot) / 2)

        class FakeEvent:
            def __init__(self, x: int, y: int, state: int = 0) -> None:
                self.x = x
                self.y = y
                self.state = state

        # Click far on the right side of block 1
        self.app._on_canvas_press(FakeEvent(420, mid_y))
        self.app._on_canvas_release(FakeEvent(420, mid_y))
        self.assertEqual(self.app._selected_step_indices, {1})

        # Marquee drag-select from left margin spanning blocks 0..2
        _, y0_top, _ = self.app._block_y_bounds[0]
        _, _, y2_bot = self.app._block_y_bounds[2]
        self.app._on_canvas_press(FakeEvent(4, int(y0_top)))
        self.app._on_canvas_drag(FakeEvent(420, int(y2_bot)))
        self.app._on_canvas_release(FakeEvent(420, int(y2_bot)))
        self.assertEqual(self.app._selected_step_indices, {0, 1, 2})

    def test_compute_scroll_units_macos_and_windows(self) -> None:
        self.assertEqual(compute_scroll_units(-1, is_windows=False), 1)
        self.assertEqual(compute_scroll_units(1, is_windows=False), -1)
        self.assertEqual(compute_scroll_units(-3, is_windows=False), 3)
        self.assertEqual(compute_scroll_units(-120, is_windows=True), 1)
        self.assertEqual(compute_scroll_units(240, is_windows=True), -2)
        self.assertEqual(compute_scroll_units(0, is_windows=False), 0)

    def test_clicking_outside_entry_unfocuses_entry(self) -> None:
        class FakeClick:
            def __init__(self, widget: tk.Misc) -> None:
                self.widget = widget

        self.app._on_global_click_focus(FakeClick(self.app.status_badge))
        self.assertNotIn(
            str(self.root.focus_get().winfo_class()) if self.root.focus_get() else "",
            ("Entry", "TEntry", "Text"),
        )

    def test_backspace_inside_inspector_entry_does_not_delete_selected_step(self) -> None:
        self.app.engine.events = [
            {"type": "repeat_start", "t": 0.0, "count": 2},
            {"type": "repeat_end", "t": 0.01},
        ]
        self.app.open_steps_window()
        self.app._selected_step_indices = {0}

        class FakeKeyEvent:
            def __init__(self, widget: tk.Misc) -> None:
                self.widget = widget

        self.app._on_steps_delete_key(FakeKeyEvent(self.app._inspector_amount_entry))
        self.assertEqual(len(self.app.engine.events), 2)

        self.app._on_steps_delete_key(FakeKeyEvent(self.app.steps_canvas))
        self.assertEqual(len(self.app.engine.events), 1)

    def test_preferences_addons_window_and_optional_scratch_toggle(self) -> None:
        texts = _collect_button_texts(self.root)
        self.assertIn("Preferences", texts)

        self.app.open_preferences_window()
        self.assertIsNotNone(self.app.prefs_window)

        # Turn off scratch_editor -> Steps opens lightweight basic list
        self.app.addon_manager.set_enabled("scratch_editor", False)
        self.app._apply_addon_visibility()
        self.app.open_steps_window()
        self.assertIsNone(self.app.steps_canvas)
        self.assertIsNotNone(self.app.steps_listbox)

    def test_ui_overhaul_addon_in_place_save_and_preferences_keybinds(self) -> None:
        self.app.addon_manager.download_addon("ui_overhaul")
        self.app._apply_addon_visibility()

        root_btns = _collect_button_texts(self.root)
        self.assertIn("Open Scratch Editor", root_btns)
        self.assertNotIn("View Steps", root_btns)
        self.assertEqual(self.app.screen_check_btn.winfo_manager(), "")

        # Verify Loop Steps was removed from main window
        def collect_labels(w: tk.Misc) -> list[str]:
            res = []
            for c in w.winfo_children():
                if c.winfo_class() in ("Label", "TLabel", "Checkbutton"):
                    res.append(str(c.cget("text")))
                res.extend(collect_labels(c))
            return res

        self.assertNotIn("Loop Steps:", collect_labels(self.root))

        # Verify Save updates currently open file in-place when ui_overhaul is active
        macro_path = Path(self._tmpdir.name) / "open_macro.json"
        self.app.engine.events = [{"type": "move", "t": 0.0, "x": 10.0, "y": 10.0}]
        self.app.engine.save_macro(macro_path)
        self.app._current_macro_path = macro_path
        self.app.engine.events.append({"type": "move", "t": 0.1, "x": 20.0, "y": 20.0})
        self.app.save_macro()
        import json
        saved = json.loads(macro_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["event_count"], 2)

        # Verify Preferences has Keybinds tab/section
        self.app.open_preferences_window()
        texts = _collect_button_texts(self.app.prefs_window)
        self.assertIn("Apply Keybinds", texts)


if __name__ == "__main__":
    unittest.main()
