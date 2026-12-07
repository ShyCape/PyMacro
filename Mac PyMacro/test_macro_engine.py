"""Unit tests for macro_engine serialization, multi-key tracking, and persistence."""

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from pynput import keyboard

from macro_engine import (
    MacroConfig,
    MacroEngine,
    ScreenCheckConfig,
    StepLoopConfig,
    _dict_to_key,
    _key_identity,
    _key_to_dict,
    build_editor_blocks,
    compute_image_similarity,
    ensure_macos_keycode_context_cached,
    format_event_summary,
    get_block_style,
    parse_hotkey_name,
    resolve_step_loop_count,
)


class TestMacroEngine(unittest.TestCase):
    def test_key_roundtrip_special_and_char(self) -> None:
        for k in [keyboard.Key.shift, keyboard.Key.cmd, keyboard.KeyCode.from_char("a")]:
            d = _key_to_dict(k)
            restored = _dict_to_key(d)
            self.assertEqual(_key_identity(k), _key_identity(restored))

    def test_parse_hotkey_name(self) -> None:
        self.assertEqual(parse_hotkey_name("F9"), ("special", "f9"))
        self.assertEqual(parse_hotkey_name(" f10 "), ("special", "f10"))
        self.assertEqual(parse_hotkey_name("x"), ("char", "x"))
        self.assertIsNone(parse_hotkey_name(""))

    def test_save_and_load_macro(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.01, "x": 100.0, "y": 200.0},
            {"type": "click", "t": 0.05, "x": 100.0, "y": 200.0, "button": "left", "pressed": True},
            {"type": "move", "t": 0.10, "x": 250.0, "y": 300.0},
            {"type": "click", "t": 0.15, "x": 250.0, "y": 300.0, "button": "left", "pressed": False},
            {"type": "scroll", "t": 0.20, "x": 250.0, "y": 300.0, "dx": 0.0, "dy": -3.0},
            {"type": "key", "t": 0.25, "is_special": True, "name": "cmd", "char": None, "vk": None, "pressed": True},
            {"type": "key", "t": 0.27, "is_special": False, "name": None, "char": "c", "vk": None, "pressed": True},
            {"type": "key", "t": 0.30, "is_special": False, "name": None, "char": "c", "vk": None, "pressed": False},
            {"type": "key", "t": 0.32, "is_special": True, "name": "cmd", "char": None, "vk": None, "pressed": False},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "sample.json"
            engine.save_macro(file_path)

            loaded = MacroEngine()
            loaded.load_macro(file_path)
            self.assertEqual(len(loaded.events), 9)
            self.assertAlmostEqual(loaded.duration, 0.32)
            self.assertEqual(loaded.events[2]["type"], "move")
            self.assertEqual(loaded.events[5]["name"], "cmd")

    def test_step_loop_save_load_and_playback_order(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.01, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.02, "x": 30.0, "y": 30.0},
            {"type": "move", "t": 0.03, "x": 40.0, "y": 40.0},
        ]
        engine.config.step_loop = StepLoopConfig(enabled=True, start_step=2, end_step=3, loop_count=3)

        self.assertIn("#1", format_event_summary(1, engine.events[0]))
        self.assertIn("Move (10, 10)", format_event_summary(1, engine.events[0]))

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "loop.json"
            engine.save_macro(file_path)
            loaded = MacroEngine()
            loaded.load_macro(file_path)
            self.assertTrue(loaded.config.step_loop.enabled)
            self.assertEqual(loaded.config.step_loop.start_step, 2)
            self.assertEqual(loaded.config.step_loop.end_step, 3)
            self.assertEqual(loaded.config.step_loop.loop_count, 3)

        recorded_positions = []

        class FakeMouse:
            @property
            def position(self):
                return (0, 0)

            @position.setter
            def position(self, val):
                recorded_positions.append(val)

        with patch("macro_engine.mouse.Controller", return_value=FakeMouse()), patch(
            "macro_engine.keyboard.Controller"
        ):
            engine._playback_worker(
                engine.events, speed=10.0, repeat_count=1, step_loop=engine.config.step_loop
            )

        # Step 1 once, Steps 2..3 three times, Step 4 once
        self.assertEqual(
            recorded_positions,
            [
                (10.0, 10.0),
                (20.0, 20.0), (30.0, 30.0),
                (20.0, 20.0), (30.0, 30.0),
                (20.0, 20.0), (30.0, 30.0),
                (40.0, 40.0),
            ],
        )

    @unittest.skipUnless(sys.platform == "darwin", "macOS-specific HIToolbox main-thread guard")
    def test_macos_keycode_context_safe_in_background_thread(self) -> None:
        ensure_macos_keycode_context_cached()
        errors = []

        def worker() -> None:
            try:
                ctrl = keyboard.Controller()
                self.assertIsNotNone(ctrl)
                listener = keyboard.Listener(on_press=lambda k: None)
                listener.start()
                listener.wait()
                listener.stop()
            except Exception as exc:
                errors.append(exc)

        t = threading.Thread(target=worker)
        t.start()
        t.join(timeout=5.0)
        self.assertFalse(t.is_alive(), "Background listener thread hung")
        self.assertEqual(errors, [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS recording listener smoke test")
    def test_start_and_stop_recording_no_crash(self) -> None:
        engine = MacroEngine()
        engine.start_hotkey_listener()
        self.assertTrue(engine.start_recording())
        self.assertEqual(engine.state, "RECORDING")
        engine.stop_recording()
        self.assertEqual(engine.state, "IDLE")
        engine.stop_hotkey_listener()

    def test_export_and_import_macro_bundle(self) -> None:
        engine = MacroEngine()
        engine.config.playback_speed = 1.5
        engine.config.repeat_count = 3
        engine.config.step_loop = StepLoopConfig(enabled=True, start_step=1, end_step=2, loop_count=4)
        engine.events = [
            {"type": "move", "t": 0.1, "x": 100.0, "y": 150.0},
            {"type": "click", "t": 0.2, "x": 100.0, "y": 150.0, "button": "left", "pressed": True},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            export_path = Path(tmpdir) / "farm.tdsmacro.json"
            engine.export_macro(export_path, macro_name="farm-loop")

            imported = MacroEngine()
            meta = imported.import_macro(export_path)
            self.assertEqual(meta["name"], "farm-loop")
            self.assertEqual(len(imported.events), 2)
            self.assertAlmostEqual(imported.config.playback_speed, 1.5)
            self.assertEqual(imported.config.repeat_count, 3)
            self.assertTrue(imported.config.step_loop.enabled)
            self.assertEqual(imported.config.step_loop.end_step, 2)
            self.assertEqual(imported.config.step_loop.loop_count, 4)

    def test_import_macro_append_shifts_timestamps(self) -> None:
        base = MacroEngine()
        base.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.5, "x": 20.0, "y": 20.0},
        ]

        other = MacroEngine()
        other.events = [
            {"type": "move", "t": 0.0, "x": 30.0, "y": 30.0},
            {"type": "move", "t": 0.2, "x": 40.0, "y": 40.0},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            export_path = Path(tmpdir) / "part2.tdsmacro.json"
            other.export_macro(export_path, macro_name="part2")

            base.import_macro(export_path, append=True)
            self.assertEqual(len(base.events), 4)
            self.assertGreater(base.events[2]["t"], 0.5)
            self.assertAlmostEqual(base.events[3]["t"] - base.events[2]["t"], 0.2)

    def test_import_invalid_macro_raises_value_error(self) -> None:
        engine = MacroEngine()
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_path = Path(tmpdir) / "bad.tdsmacro.json"
            bad_path.write_text('{"events": "not-a-list"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                engine.import_macro(bad_path)

    def test_default_move_sample_ms_and_mouse_dedup(self) -> None:
        cfg = MacroConfig()
        self.assertGreaterEqual(cfg.move_sample_ms, 50.0)

        engine = MacroEngine()
        # Same-position or sub-2px moves should be ignored by _should_record_move
        self.assertTrue(engine._should_record_move(100.0, 100.0, 0.00))
        self.assertFalse(engine._should_record_move(101.0, 100.0, 0.10))  # < 2px
        self.assertFalse(engine._should_record_move(150.0, 150.0, 0.02))  # < 50ms
        self.assertTrue(engine._should_record_move(150.0, 150.0, 0.06))   # >= 50ms and >= 2px

    def test_windows_platform_does_not_call_macos_patch(self) -> None:
        with patch("macro_engine.sys.platform", "win32"):
            engine = MacroEngine()
            self.assertEqual(engine.state, "IDLE")

    def test_resolve_step_loop_count_finite_and_infinite(self) -> None:
        self.assertEqual(resolve_step_loop_count("infinite", "5"), 0)
        self.assertEqual(resolve_step_loop_count("finite", "4"), 4)
        with self.assertRaises(ValueError):
            resolve_step_loop_count("finite", "0")
        with self.assertRaises(ValueError):
            resolve_step_loop_count("finite", "abc")

    def test_step_loop_infinite_after_prefix_until_stopped(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.001, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.002, "x": 30.0, "y": 30.0},
            {"type": "move", "t": 0.003, "x": 40.0, "y": 40.0},
        ]
        step_loop = StepLoopConfig(enabled=True, start_step=2, end_step=3, loop_count=0)
        recorded_positions = []
        loop_end_hits = 0

        class FakeMouse:
            @property
            def position(self):
                return (0, 0)

            @position.setter
            def position(self, val):
                nonlocal loop_end_hits
                recorded_positions.append(val)
                if val == (30.0, 30.0):
                    loop_end_hits += 1
                    if loop_end_hits >= 3:
                        engine._stop_playback_event.set()

        engine._stop_playback_event.clear()
        with patch("macro_engine.mouse.Controller", return_value=FakeMouse()), patch(
            "macro_engine.keyboard.Controller"
        ):
            engine._playback_worker(
                engine.events, speed=10.0, repeat_count=1, step_loop=step_loop
            )

        self.assertEqual(
            recorded_positions,
            [
                (10.0, 10.0),
                (20.0, 20.0), (30.0, 30.0),
                (20.0, 20.0), (30.0, 30.0),
                (20.0, 20.0), (30.0, 30.0),
            ],
        )

    def test_compute_image_similarity_full_and_region(self) -> None:
        img_a = Image.new("RGB", (100, 100), color=(0, 0, 0))
        img_b = Image.new("RGB", (100, 100), color=(0, 0, 0))
        self.assertAlmostEqual(compute_image_similarity(img_a, img_b), 1.0)

        for x in range(10, 30):
            for y in range(10, 30):
                img_b.putpixel((x, y), (255, 0, 0))

        full_sim = compute_image_similarity(img_a, img_b)
        region_sim = compute_image_similarity(img_a, img_b, region=(10, 10, 30, 30))
        self.assertGreater(full_sim, 0.95)
        self.assertLess(region_sim, 0.75)

    def test_screen_check_mismatch_runs_recovery_and_restarts_from_step(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.001, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.002, "x": 30.0, "y": 30.0},
            {"type": "move", "t": 0.003, "x": 40.0, "y": 40.0},
        ]
        engine.config.screen_check = ScreenCheckConfig(
            enabled=True,
            reference_image="ref.png",
            region=(10, 10, 50, 50),
            threshold=0.95,
            restart_step=2,
            recovery_events=[{"type": "move", "t": 0.0, "x": 99.0, "y": 99.0}],
        )

        recorded_positions = []
        checks = iter([(False, 0.40), (True, 1.0)])

        class FakeMouse:
            @property
            def position(self):
                return (0, 0)

            @position.setter
            def position(self, val):
                recorded_positions.append(val)

        engine._stop_playback_event.clear()
        with patch.object(engine, "check_screen_match", side_effect=lambda cfg: next(checks)), patch(
            "macro_engine.mouse.Controller", return_value=FakeMouse()
        ), patch("macro_engine.keyboard.Controller"):
            engine._playback_worker(
                engine.events, speed=10.0, repeat_count=1, step_loop=StepLoopConfig()
            )

        self.assertEqual(
            recorded_positions,
            [(99.0, 99.0), (20.0, 20.0), (30.0, 30.0), (40.0, 40.0)],
        )

    def test_screen_check_save_and_load_roundtrip(self) -> None:
        engine = MacroEngine()
        engine.events = [{"type": "move", "t": 0.0, "x": 10.0, "y": 10.0}]
        engine.config.screen_check = ScreenCheckConfig(
            enabled=True,
            reference_image="MacroImages/ref.png",
            region=(5, 10, 55, 60),
            threshold=0.92,
            restart_step=3,
            recovery_events=[{"type": "move", "t": 0.0, "x": 77.0, "y": 88.0}],
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "sc.tdsmacro.json"
            engine.export_macro(p, macro_name="sc-test")
            loaded = MacroEngine()
            loaded.import_macro(p)
            sc = loaded.config.screen_check
            self.assertTrue(sc.enabled)
            self.assertEqual(sc.reference_image, "MacroImages/ref.png")
            self.assertEqual(sc.region, (5, 10, 55, 60))
            self.assertAlmostEqual(sc.threshold, 0.92)
            self.assertEqual(sc.restart_step, 3)
            self.assertEqual(len(sc.recovery_events), 1)

    def test_record_timeline_screenshot_inserts_event_and_formats_summary(self) -> None:
        engine = MacroEngine()
        engine._state = "RECORDING"
        engine._record_start_time = 0.0
        fake_img = Image.new("RGB", (64, 64), color=(10, 20, 30))

        with tempfile.TemporaryDirectory() as tmpdir:
            shot_path = Path(tmpdir) / "timeline_1.png"
            with patch("macro_engine.ImageGrab.grab", return_value=fake_img):
                ev = engine.record_timeline_screenshot(shot_path)
            self.assertTrue(shot_path.exists())
            self.assertEqual(ev["type"], "screenshot")
            self.assertEqual(len(engine.events), 1)
            summary = format_event_summary(1, ev)
            self.assertIn("Screenshot", summary)
            self.assertIn("timeline_1.png", summary)

    def test_scratch_block_style_mapping(self) -> None:
        colors = {get_block_style(t)["fill"] for t in ("move", "click", "scroll", "key", "screenshot")}
        self.assertEqual(len(colors), 5)

    def test_start_recording_appends_to_existing_events(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.5, "x": 20.0, "y": 20.0},
        ]
        self.assertTrue(engine.start_recording())
        self.assertEqual(len(engine.events), 2)

        fake_img = Image.new("RGB", (32, 32), color=(0, 0, 0))
        with tempfile.TemporaryDirectory() as tmpdir:
            shot_path = Path(tmpdir) / "append_shot.png"
            with patch("macro_engine.ImageGrab.grab", return_value=fake_img):
                ev = engine.record_timeline_screenshot(shot_path)
            self.assertGreater(ev["t"], 0.5)
        engine.stop_recording()
        self.assertEqual(len(engine.events), 3)

    def test_move_event_reorders_and_keeps_monotonic_timestamps(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.2, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.5, "x": 30.0, "y": 30.0},
        ]
        engine.move_event(2, 0)
        self.assertEqual([e["x"] for e in engine.events], [30.0, 10.0, 20.0])
        times = [e["t"] for e in engine.events]
        self.assertLessEqual(times[0], times[1])
        self.assertLessEqual(times[1], times[2])

    def test_delete_events_removes_selected_indices(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.2, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.5, "x": 30.0, "y": 30.0},
        ]
        removed = engine.delete_events({0, 2})
        self.assertEqual(removed, 2)
        self.assertEqual([e["x"] for e in engine.events], [20.0])

    def test_build_editor_blocks_pairs_key_down_and_up_with_duration(self) -> None:
        events = [
            {"type": "key", "t": 0.10, "is_special": False, "name": None, "char": "w", "vk": None, "pressed": True},
            {"type": "key", "t": 0.18, "is_special": False, "name": None, "char": "w", "vk": None, "pressed": False},
            {"type": "key", "t": 0.30, "is_special": True, "name": "shift", "char": None, "vk": None, "pressed": True},
            {"type": "key", "t": 1.80, "is_special": True, "name": "shift", "char": None, "vk": None, "pressed": False},
        ]
        blocks = build_editor_blocks(events)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0]["indices"], [0, 1])
        self.assertIn("80 ms", blocks[0]["summary"])
        self.assertNotIn("Key Down", blocks[0]["summary"])
        self.assertEqual(blocks[1]["indices"], [2, 3])
        self.assertIn("1.50 s", blocks[1]["summary"])

    def test_repeat_block_events_execute_finite(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "repeat_start", "t": 0.001, "count": 3},
            {"type": "move", "t": 0.002, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.003, "x": 30.0, "y": 30.0},
            {"type": "repeat_end", "t": 0.004},
            {"type": "move", "t": 0.005, "x": 40.0, "y": 40.0},
        ]
        recorded = []

        class FakeMouse:
            @property
            def position(self):
                return (0, 0)

            @position.setter
            def position(self, val):
                recorded.append(val)

        engine._stop_playback_event.clear()
        with patch("macro_engine.mouse.Controller", return_value=FakeMouse()), patch(
            "macro_engine.keyboard.Controller"
        ):
            engine._playback_worker(
                engine.events, speed=10.0, repeat_count=1, step_loop=StepLoopConfig()
            )

        self.assertEqual(
            recorded,
            [
                (10.0, 10.0),
                (20.0, 20.0), (30.0, 30.0),
                (20.0, 20.0), (30.0, 30.0),
                (20.0, 20.0), (30.0, 30.0),
                (40.0, 40.0),
            ],
        )

    def test_if_image_block_executes_body_only_when_matched(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "if_image", "t": 0.001, "image_path": "ref.png", "region": [0, 0, 10, 10], "threshold": 0.95},
            {"type": "move", "t": 0.002, "x": 20.0, "y": 20.0},
            {"type": "if_end", "t": 0.003},
            {"type": "move", "t": 0.004, "x": 30.0, "y": 30.0},
        ]
        recorded = []

        class FakeMouse:
            @property
            def position(self):
                return (0, 0)

            @position.setter
            def position(self, val):
                recorded.append(val)

        engine._stop_playback_event.clear()
        with patch.object(engine, "check_screen_match", return_value=(True, 0.99)), patch(
            "macro_engine.mouse.Controller", return_value=FakeMouse()
        ), patch("macro_engine.keyboard.Controller"):
            engine._playback_worker(engine.events, speed=10.0, repeat_count=1, step_loop=StepLoopConfig())
        self.assertEqual(recorded, [(10.0, 10.0), (20.0, 20.0), (30.0, 30.0)])

        recorded.clear()
        engine._stop_playback_event.clear()
        with patch.object(engine, "check_screen_match", return_value=(False, 0.20)), patch(
            "macro_engine.mouse.Controller", return_value=FakeMouse()
        ), patch("macro_engine.keyboard.Controller"):
            engine._playback_worker(engine.events, speed=10.0, repeat_count=1, step_loop=StepLoopConfig())
        self.assertEqual(recorded, [(10.0, 10.0), (30.0, 30.0)])

    def test_set_block_number_slot_updates_repeat_and_wait(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "repeat_start", "t": 0.0, "count": 2},
            {"type": "wait", "t": 0.01, "duration": 0.5},
            {"type": "repeat_end", "t": 0.02},
        ]
        self.assertTrue(engine.set_block_number_slot(0, "infinite"))
        self.assertEqual(engine.events[0]["count"], 0)
        self.assertTrue(engine.set_block_number_slot(0, 5))
        self.assertEqual(engine.events[0]["count"], 5)
        self.assertTrue(engine.set_block_number_slot(1, 1.25))
        self.assertAlmostEqual(engine.events[1]["duration"], 1.25)
        with self.assertRaises(ValueError):
            engine.set_block_number_slot(1, "infinite")

    def test_move_events_group_reorders_and_keeps_selection_order(self) -> None:
        engine = MacroEngine()
        engine.events = [
            {"type": "move", "t": 0.0, "x": 10.0, "y": 10.0},
            {"type": "move", "t": 0.1, "x": 20.0, "y": 20.0},
            {"type": "move", "t": 0.2, "x": 30.0, "y": 30.0},
            {"type": "move", "t": 0.3, "x": 40.0, "y": 40.0},
            {"type": "move", "t": 0.4, "x": 50.0, "y": 50.0},
        ]
        new_indices = engine.move_events({1, 2}, 4)
        self.assertEqual([e["x"] for e in engine.events], [10.0, 40.0, 50.0, 20.0, 30.0])
        self.assertEqual(new_indices, [3, 4])
        times = [e["t"] for e in engine.events]
        self.assertEqual(times, sorted(times))

        new_indices_up = engine.move_events({3, 4}, 0)
        self.assertEqual([e["x"] for e in engine.events], [20.0, 30.0, 10.0, 40.0, 50.0])
        self.assertEqual(new_indices_up, [0, 1])


if __name__ == "__main__":
    unittest.main()
