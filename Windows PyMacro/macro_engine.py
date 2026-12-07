"""Macro recording and playback engine using pynput.

Supports:
- Mouse movement (including simultaneous movement while keys/buttons are held)
- Mouse clicking (left, right, middle; press & release)
- Mouse dragging (press + move + release)
- Mouse scrolling (horizontal & vertical)
- Keyboard single & multi-key presses (chords/modifiers tracked via press/release)
- JSON serialization/deserialization
"""

from __future__ import annotations

import contextlib
import datetime
import json
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PIL import Image, ImageChops, ImageGrab
from pynput import keyboard, mouse


_DARWIN_KEYCODE_PATCHED = False


def ensure_macos_keycode_context_cached() -> None:
    """Cache HIToolbox keyboard layout on the main thread so pynput never calls
    TSMGetInputSourceProperty from a background listener/controller thread
    (which triggers SIGTRAP / _dispatch_assert_queue_fail on modern macOS).
    """
    global _DARWIN_KEYCODE_PATCHED
    if _DARWIN_KEYCODE_PATCHED or sys.platform != "darwin":
        return
    if threading.current_thread() is not threading.main_thread():
        return

    import pynput._util.darwin as darwin_util
    import pynput.keyboard._darwin as darwin_kb

    orig_ctx_fn = darwin_util.keycode_context
    with orig_ctx_fn() as ctx:
        cached_ctx = ctx

    @contextlib.contextmanager
    def _cached_keycode_context():
        yield cached_ctx

    darwin_util.keycode_context = _cached_keycode_context
    darwin_kb.keycode_context = _cached_keycode_context
    _DARWIN_KEYCODE_PATCHED = True


def _key_to_dict(key: Any) -> Dict[str, Any]:
    """Serialize a pynput Key or KeyCode to a JSON-safe dict."""
    if isinstance(key, keyboard.Key):
        return {
            "is_special": True,
            "name": key.name,
            "char": None,
            "vk": getattr(key.value, "vk", None) if hasattr(key, "value") else None,
        }
    # keyboard.KeyCode
    return {
        "is_special": False,
        "name": None,
        "char": getattr(key, "char", None),
        "vk": getattr(key, "vk", None),
    }


def _dict_to_key(data: Dict[str, Any]) -> Any:
    """Deserialize a dict back into a pynput Key or KeyCode."""
    if data.get("is_special") and data.get("name"):
        return getattr(keyboard.Key, data["name"])
    char = data.get("char")
    vk = data.get("vk")
    if char is not None:
        return keyboard.KeyCode.from_char(char)
    if vk is not None:
        return keyboard.KeyCode.from_vk(vk)
    return None


def _key_identity(key: Any) -> Tuple[str, Any]:
    """Return a hashable identity for a pynput key to track held keys."""
    if isinstance(key, keyboard.Key):
        return ("special", key.name)
    vk = getattr(key, "vk", None)
    char = getattr(key, "char", None)
    if vk is not None:
        return ("vk", vk)
    return ("char", char)


def format_key_label(key: Any) -> str:
    """Human-readable label for a pynput key."""
    if isinstance(key, keyboard.Key):
        return key.name.upper()
    char = getattr(key, "char", None)
    if char:
        return char.upper() if len(char) == 1 else char
    vk = getattr(key, "vk", None)
    return f"VK_{vk}" if vk is not None else "UNKNOWN"


def parse_hotkey_name(name: str) -> Optional[Tuple[str, Any]]:
    """Parse a user-entered hotkey string (e.g. 'f9', 'f10', 'esc') into a key identity."""
    cleaned = name.strip().lower()
    if not cleaned:
        return None
    if hasattr(keyboard.Key, cleaned):
        return ("special", cleaned)
    if len(cleaned) == 1:
        return ("char", cleaned)
    return None


def _button_to_str(button: mouse.Button) -> str:
    return button.name


def _str_to_button(name: str) -> mouse.Button:
    return getattr(mouse.Button, name, mouse.Button.left)


SCRATCH_BLOCK_STYLES: Dict[str, Dict[str, str]] = {
    "move": {"fill": "#4C97FF", "outline": "#3373CC", "category": "Motion"},
    "click": {"fill": "#9966FF", "outline": "#774DCB", "category": "Mouse"},
    "scroll": {"fill": "#5CB1D6", "outline": "#2E8EB8", "category": "Scroll"},
    "key": {"fill": "#FFAB19", "outline": "#CF8B17", "category": "Keyboard"},
    "screenshot": {"fill": "#59C059", "outline": "#389438", "category": "Timeline"},
    "repeat_start": {"fill": "#FFAB19", "outline": "#CF8B17", "category": "Control"},
    "repeat_end": {"fill": "#E69500", "outline": "#B87700", "category": "Control"},
    "if_image": {"fill": "#E6A817", "outline": "#B8840B", "category": "Control"},
    "if_end": {"fill": "#C98F0B", "outline": "#9C6E08", "category": "Control"},
    "wait": {"fill": "#FF8C1A", "outline": "#CC6B00", "category": "Control"},
}


def get_block_style(ev_type: str) -> Dict[str, str]:
    """Return Scratch-inspired block colors for a macro event type."""
    return SCRATCH_BLOCK_STYLES.get(
        ev_type, {"fill": "#7F8C8D", "outline": "#5D6D7E", "category": "Event"}
    )


def format_event_summary(index: int, ev: Dict[str, Any]) -> str:
    """Format a 1-based step summary for the UI step list."""
    t = ev.get("t", 0.0)
    ev_type = ev.get("type", "unknown")
    if ev_type == "move":
        detail = f"Move ({int(ev['x'])}, {int(ev['y'])})"
    elif ev_type == "click":
        action = "Down" if ev.get("pressed") else "Up"
        detail = f"Mouse {ev.get('button', 'left')} {action} ({int(ev['x'])}, {int(ev['y'])})"
    elif ev_type == "scroll":
        detail = f"Scroll ({ev.get('dx', 0):+.0f}, {ev.get('dy', 0):+.0f})"
    elif ev_type == "key":
        key_obj = _dict_to_key(ev)
        label = format_key_label(key_obj) if key_obj is not None else "UNKNOWN"
        action = "Down" if ev.get("pressed") else "Up"
        detail = f"Key {action}: {label}"
    elif ev_type == "screenshot":
        detail = f"Screenshot: {ev.get('label', Path(str(ev.get('image_path', ''))).name)}"
    elif ev_type == "repeat_start":
        cnt = int(ev.get("count", 0))
        detail = "repeat [ ∞ ]" if cnt == 0 else f"repeat [ {cnt} ] times"
    elif ev_type == "repeat_end":
        detail = "end repeat"
    elif ev_type == "if_image":
        img_name = Path(str(ev.get("image_path", ""))).name or "(none)"
        reg = ev.get("region")
        reg_str = f" ({reg[0]},{reg[1]})→({reg[2]},{reg[3]})" if reg else " (full)"
        detail = f"if screen matches {img_name}{reg_str}"
    elif ev_type == "if_end":
        detail = "end if"
    elif ev_type == "wait":
        detail = f"wait [ {float(ev.get('duration', 0.5)):.2f} ] s"
    else:
        detail = ev_type
    return f"#{index:<4d} [{t:6.2f}s] {detail}"


def _format_duration_human(dur_sec: float) -> str:
    if dur_sec < 1.0:
        return f"{int(round(dur_sec * 1000))} ms"
    return f"{dur_sec:.2f} s"


def build_editor_blocks(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group paired Key Down + Key Up events into readable Scratch editor blocks."""
    blocks: List[Dict[str, Any]] = []
    consumed: Set[int] = set()

    for idx, ev in enumerate(events):
        if idx in consumed:
            continue

        ev_type = ev.get("type", "unknown")
        block_num = len(blocks) + 1
        t_start = float(ev.get("t", 0.0))

        if ev_type == "key" and ev.get("pressed"):
            key_obj = _dict_to_key(ev)
            ident = _key_identity(key_obj) if key_obj is not None else None
            up_idx: Optional[int] = None
            if ident is not None:
                for j in range(idx + 1, len(events)):
                    if j in consumed:
                        continue
                    cand = events[j]
                    if cand.get("type") == "key" and not cand.get("pressed"):
                        cand_obj = _dict_to_key(cand)
                        if cand_obj is not None and _key_identity(cand_obj) == ident:
                            up_idx = j
                            break

            if up_idx is not None:
                consumed.add(up_idx)
                dur_sec = max(0.0, float(events[up_idx].get("t", t_start)) - t_start)
                label = format_key_label(key_obj)
                verb = "clicked" if dur_sec < 0.15 else "pressed"
                dur_str = _format_duration_human(dur_sec)
                summary = f"#{block_num:<4d} [{t_start:6.2f}s] Key {label} {verb} for {dur_str}"
                blocks.append({
                    "indices": [idx, up_idx],
                    "t": t_start,
                    "type": "key",
                    "summary": summary,
                    "event": ev,
                })
                continue

        blocks.append({
            "indices": [idx],
            "t": t_start,
            "type": ev_type,
            "summary": format_event_summary(block_num, ev),
            "event": ev,
        })

    return blocks


def resolve_step_loop_count(mode: str, raw_count: str) -> int:
    """Resolve UI step-loop mode ('finite' | 'infinite') and count string into an int (0 = infinite)."""
    if mode.strip().lower() == "infinite":
        return 0
    count = int(raw_count.strip())
    if count < 1:
        raise ValueError("Finite loop count must be at least 1.")
    return count


def compute_image_similarity(
    img_a: Image.Image,
    img_b: Image.Image,
    region: Optional[Tuple[int, int, int, int]] = None,
) -> float:
    """Compute normalized RGB similarity in [0.0, 1.0] between two images, optionally cropped to region."""
    a = img_a.convert("RGB")
    b = img_b.convert("RGB")
    if region is not None:
        x1, y1, x2, y2 = region
        box = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        if box[2] > box[0] and box[3] > box[1]:
            a = a.crop(box)
            b = b.crop(box)
    if a.size != b.size:
        b = b.resize(a.size, Image.Resampling.BILINEAR)
    max_dim = 640
    if max(a.size) > max_dim:
        scale = max_dim / max(a.size)
        new_size = (max(1, int(a.width * scale)), max(1, int(a.height * scale)))
        a = a.resize(new_size, Image.Resampling.BILINEAR)
        b = b.resize(new_size, Image.Resampling.BILINEAR)

    diff = ImageChops.difference(a, b)
    hist = diff.histogram()
    total_pixels = a.width * a.height * 3
    if total_pixels == 0:
        return 1.0
    total_diff = sum((i % 256) * count for i, count in enumerate(hist))
    return max(0.0, 1.0 - (total_diff / (total_pixels * 255.0)))


@dataclass
class ScreenCheckConfig:
    enabled: bool = False
    reference_image: str = ""
    region: Optional[Tuple[int, int, int, int]] = None  # (x1, y1, x2, y2) in image pixels
    threshold: float = 0.95
    restart_step: int = 1
    recovery_events: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class StepLoopConfig:
    enabled: bool = False
    start_step: int = 1   # 1-based inclusive
    end_step: int = 1     # 1-based inclusive
    loop_count: int = 2   # 0 means infinite loop on this step range


@dataclass
class MacroConfig:
    move_sample_ms: float = 50.0
    move_min_delta_px: float = 2.0
    record_moves: bool = True
    playback_speed: float = 1.0
    repeat_count: int = 1  # 0 means infinite loop until stopped
    record_hotkey: str = "f9"
    play_hotkey: str = "f10"
    screenshot_hotkey: str = "f8"
    timeline_shot_hotkey: str = "f7"
    step_loop: StepLoopConfig = field(default_factory=StepLoopConfig)
    screen_check: ScreenCheckConfig = field(default_factory=ScreenCheckConfig)


class MacroEngine:
    """Handles recording, playback, and persistence of mouse + keyboard macros."""

    def __init__(
        self,
        on_log: Optional[Callable[[str], None]] = None,
        on_state_change: Optional[Callable[[str], None]] = None,
        on_event_recorded: Optional[Callable[[int, float, str], None]] = None,
        on_playback_progress: Optional[Callable[[int, int, float, str], None]] = None,
        on_hotkey_action: Optional[Callable[[str], None]] = None,
    ) -> None:
        ensure_macos_keycode_context_cached()
        self.events: List[Dict[str, Any]] = []
        self.config = MacroConfig()

        self._on_log = on_log or (lambda msg: None)
        self._on_state_change = on_state_change or (lambda state: None)
        self._on_event_recorded = on_event_recorded or (lambda count, dur, desc: None)
        self._on_playback_progress = on_playback_progress or (lambda loop_idx, total, elapsed, desc: None)
        self._on_hotkey_action = on_hotkey_action or (lambda action: None)

        self._lock = threading.Lock()
        self._state: str = "IDLE"  # IDLE | RECORDING | PLAYING

        # Recording state
        self._record_start_time: float = 0.0
        self._record_base_offset: float = 0.0
        self._last_move_time: float = -1.0
        self._last_move_pos: Optional[Tuple[float, float]] = None
        self._last_ui_notify_time: float = 0.0
        self._pressed_keys: Set[Tuple[str, Any]] = set()
        self._pressed_buttons: Set[str] = set()
        self._mouse_listener: Optional[mouse.Listener] = None
        self._kb_listener: Optional[keyboard.Listener] = None

        # Playback state
        self._stop_playback_event = threading.Event()
        self._playback_thread: Optional[threading.Thread] = None

        # Global hotkey listener
        self._hotkey_listener: Optional[keyboard.Listener] = None
        self._last_hotkey_trigger: Dict[str, float] = {}

    @property
    def state(self) -> str:
        return self._state

    @property
    def duration(self) -> float:
        if not self.events:
            return 0.0
        return float(self.events[-1]["t"])

    def start_hotkey_listener(self) -> None:
        """Start background listener for global Record/Play hotkeys."""
        if self._hotkey_listener is not None:
            return

        def on_press(key: Any) -> None:
            ident = _key_identity(key)
            rec_ident = parse_hotkey_name(self.config.record_hotkey)
            play_ident = parse_hotkey_name(self.config.play_hotkey)
            shot_ident = parse_hotkey_name(self.config.screenshot_hotkey)
            tl_shot_ident = parse_hotkey_name(self.config.timeline_shot_hotkey)
            now = time.monotonic()

            if rec_ident and ident == rec_ident:
                if now - self._last_hotkey_trigger.get("record", 0.0) > 0.35:
                    self._last_hotkey_trigger["record"] = now
                    self._on_hotkey_action("toggle_record")
            elif play_ident and ident == play_ident:
                if now - self._last_hotkey_trigger.get("play", 0.0) > 0.35:
                    self._last_hotkey_trigger["play"] = now
                    self._on_hotkey_action("toggle_play")
            elif shot_ident and ident == shot_ident:
                if now - self._last_hotkey_trigger.get("screenshot", 0.0) > 0.35:
                    self._last_hotkey_trigger["screenshot"] = now
                    self._on_hotkey_action("screenshot")
            elif tl_shot_ident and ident == tl_shot_ident:
                if now - self._last_hotkey_trigger.get("timeline_shot", 0.0) > 0.35:
                    self._last_hotkey_trigger["timeline_shot"] = now
                    self._on_hotkey_action("timeline_screenshot")

        self._hotkey_listener = keyboard.Listener(on_press=on_press)
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()

    def stop_hotkey_listener(self) -> None:
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
            self._hotkey_listener = None

    def _set_state(self, new_state: str) -> None:
        self._state = new_state
        self._on_state_change(new_state)

    def _should_record_move(self, x: float, y: float, now: float) -> bool:
        """Throttle mouse move events by sample interval and minimum pixel delta."""
        min_dt = max(0.0, self.config.move_sample_ms / 1000.0)
        if self._last_move_time >= 0 and (now - self._last_move_time) < min_dt:
            return False
        if self._last_move_pos is not None:
            min_px = max(0.0, self.config.move_min_delta_px)
            if abs(x - self._last_move_pos[0]) < min_px and abs(y - self._last_move_pos[1]) < min_px:
                return False
        self._last_move_time = now
        self._last_move_pos = (float(x), float(y))
        return True

    def clear_events(self) -> None:
        if self._state != "IDLE":
            return
        with self._lock:
            self.events.clear()
        self._on_event_recorded(0, 0.0, "Macro cleared")
        self._on_log("Cleared recorded macro events.")

    def move_events(self, indices: Set[int] | List[int], to_index: int) -> List[int]:
        """Move a group of 0-based event indices to target position to_index, keeping timestamps monotonic."""
        if self._state != "IDLE":
            return []
        with self._lock:
            n = len(self.events)
            sel = sorted({i for i in indices if 0 <= i < n})
            if not sel or not (0 <= to_index < n):
                return []
            sel_set = set(sel)
            dts = [float(self.events[0]["t"])] + [
                max(0.0, float(self.events[i]["t"]) - float(self.events[i - 1]["t"]))
                for i in range(1, n)
            ]
            moving_evs = [self.events[i] for i in sel]
            moving_dts = [dts[i] for i in sel]
            rem_evs = [self.events[i] for i in range(n) if i not in sel_set]
            rem_dts = [dts[i] for i in range(n) if i not in sel_set]

            if to_index > sel[-1]:
                insert_pos = sum(1 for i in range(n) if i <= to_index and i not in sel_set)
            else:
                insert_pos = sum(1 for i in range(n) if i < to_index and i not in sel_set)

            self.events = rem_evs[:insert_pos] + moving_evs + rem_evs[insert_pos:]
            new_dts = rem_dts[:insert_pos] + moving_dts + rem_dts[insert_pos:]
            new_dts[0] = 0.0
            running_t = 0.0
            for i, step_dt in enumerate(new_dts):
                if i > 0:
                    running_t += step_dt
                self.events[i]["t"] = running_t
            dur = self.duration
            count = len(self.events)
            new_indices = list(range(insert_pos, insert_pos + len(moving_evs)))
        self._on_event_recorded(count, dur, f"Moved {len(moving_evs)} step(s)")
        self._on_log(f"Moved {len(moving_evs)} step(s) to position #{insert_pos + 1}.")
        return new_indices

    def move_event(self, from_index: int, to_index: int) -> bool:
        """Move a step from from_index to to_index (0-based) while keeping timestamps monotonic."""
        if from_index == to_index:
            return False
        return bool(self.move_events({from_index}, to_index))

    def delete_events(self, indices: Set[int] | List[int]) -> int:
        """Delete 0-based event indices from the macro and re-anchor timestamps."""
        if self._state != "IDLE":
            return 0
        with self._lock:
            n = len(self.events)
            valid = sorted({i for i in indices if 0 <= i < n}, reverse=True)
            if not valid:
                return 0
            for idx in valid:
                self.events.pop(idx)
            if self.events and float(self.events[0]["t"]) > 0.0:
                offset = float(self.events[0]["t"])
                for ev in self.events:
                    ev["t"] = max(0.0, float(ev["t"]) - offset)
            count = len(self.events)
            dur = self.duration
        removed = len(valid)
        self._on_event_recorded(count, dur, f"Deleted {removed} step(s)")
        self._on_log(f"Deleted {removed} step(s).")
        return removed

    def insert_events(self, index: int, new_events: List[Dict[str, Any]]) -> None:
        """Insert one or more events at 0-based index, keeping timestamps monotonic."""
        if self._state != "IDLE" or not new_events:
            return
        with self._lock:
            idx = max(0, min(len(self.events), index))
            base_t = float(self.events[idx - 1]["t"]) + 0.01 if idx > 0 else 0.0
            for offset, ev in enumerate(new_events):
                item = dict(ev)
                item["t"] = base_t + (offset * 0.01)
                self.events.insert(idx + offset, item)
            shift = len(new_events) * 0.01
            for j in range(idx + len(new_events), len(self.events)):
                self.events[j]["t"] = max(
                    float(self.events[j - 1]["t"]), float(self.events[j]["t"]) + shift
                )
            count = len(self.events)
            dur = self.duration
        self._on_event_recorded(count, dur, f"Inserted {len(new_events)} block(s)")

    def set_block_number_slot(self, index: int, value: int | float | str) -> bool:
        """Set the numeric or 'infinite' slot on a repeat_start or wait block."""
        if self._state != "IDLE":
            return False
        with self._lock:
            if not (0 <= index < len(self.events)):
                return False
            ev = self.events[index]
            ev_type = ev.get("type")
            is_inf = isinstance(value, str) and value.strip().lower() in ("infinite", "inf", "∞")
            if ev_type == "repeat_start":
                if is_inf or value == 0:
                    ev["count"] = 0
                else:
                    cnt = int(float(value))
                    if cnt < 1:
                        raise ValueError("Repeat count must be at least 1 (or Infinite).")
                    ev["count"] = cnt
            elif ev_type == "wait":
                if is_inf:
                    raise ValueError("Wait block requires a finite number of seconds.")
                dur = float(value)
                if dur <= 0:
                    raise ValueError("Wait duration must be greater than 0.")
                ev["duration"] = dur
            else:
                return False
        self._on_log(f"Updated step #{index + 1} slot to {value}.")
        return True

    def start_recording(self) -> bool:
        if self._state != "IDLE":
            self._on_log(f"Cannot start recording while state is {self._state}.")
            return False

        with self._lock:
            self._record_base_offset = (float(self.events[-1]["t"]) + 0.05) if self.events else 0.0
            existing_count = len(self.events)
            self._pressed_keys.clear()
            self._pressed_buttons.clear()
            self._record_start_time = time.perf_counter()
            self._last_move_time = -1.0
            self._last_move_pos = None
            self._last_ui_notify_time = 0.0

        rec_ident = parse_hotkey_name(self.config.record_hotkey)
        play_ident = parse_hotkey_name(self.config.play_hotkey)
        shot_ident = parse_hotkey_name(self.config.screenshot_hotkey)
        tl_shot_ident = parse_hotkey_name(self.config.timeline_shot_hotkey)

        def record_event(ev: Dict[str, Any], desc: str, force_ui: bool = True) -> None:
            if self._state != "RECORDING":
                return
            with self._lock:
                self.events.append(ev)
                count = len(self.events)
            now_mono = time.monotonic()
            if force_ui or (now_mono - self._last_ui_notify_time) >= 0.05:
                self._last_ui_notify_time = now_mono
                self._on_event_recorded(count, ev["t"], desc)

        def on_move(x: float, y: float) -> None:
            if self._state != "RECORDING" or not self.config.record_moves:
                return
            now = self._record_base_offset + (time.perf_counter() - self._record_start_time)
            if not self._should_record_move(x, y, now):
                return
            dragging = len(self._pressed_buttons) > 0
            label = f"Drag ({int(x)}, {int(y)})" if dragging else f"Move ({int(x)}, {int(y)})"
            record_event({"type": "move", "t": now, "x": float(x), "y": float(y)}, label, force_ui=False)

        def on_click(x: float, y: float, button: mouse.Button, pressed: bool) -> None:
            if self._state != "RECORDING":
                return
            now = self._record_base_offset + (time.perf_counter() - self._record_start_time)
            btn_name = _button_to_str(button)
            if pressed:
                self._pressed_buttons.add(btn_name)
            else:
                self._pressed_buttons.discard(btn_name)
            action = "Down" if pressed else "Up"
            record_event(
                {
                    "type": "click",
                    "t": now,
                    "x": float(x),
                    "y": float(y),
                    "button": btn_name,
                    "pressed": pressed,
                },
                f"Mouse {btn_name} {action} ({int(x)}, {int(y)})",
            )

        def on_scroll(x: float, y: float, dx: float, dy: float) -> None:
            if self._state != "RECORDING":
                return
            now = self._record_base_offset + (time.perf_counter() - self._record_start_time)
            record_event(
                {
                    "type": "scroll",
                    "t": now,
                    "x": float(x),
                    "y": float(y),
                    "dx": float(dx),
                    "dy": float(dy),
                },
                f"Scroll ({dx:+.0f}, {dy:+.0f}) at ({int(x)}, {int(y)})",
            )

        def on_key_press(key: Any) -> None:
            if self._state != "RECORDING":
                return
            ident = _key_identity(key)
            if ident in (rec_ident, play_ident, shot_ident, tl_shot_ident):
                return
            if ident in self._pressed_keys:
                # Ignore OS key-repeat while key is held down
                return
            self._pressed_keys.add(ident)
            now = self._record_base_offset + (time.perf_counter() - self._record_start_time)
            data = _key_to_dict(key)
            data.update({"type": "key", "t": now, "pressed": True})
            record_event(data, f"Key Down: {format_key_label(key)}")

        def on_key_release(key: Any) -> None:
            if self._state != "RECORDING":
                return
            ident = _key_identity(key)
            if ident in (rec_ident, play_ident, shot_ident, tl_shot_ident):
                return
            if ident not in self._pressed_keys:
                return
            self._pressed_keys.discard(ident)
            now = self._record_base_offset + (time.perf_counter() - self._record_start_time)
            data = _key_to_dict(key)
            data.update({"type": "key", "t": now, "pressed": False})
            record_event(data, f"Key Up: {format_key_label(key)}")

        self._set_state("RECORDING")
        self._mouse_listener = mouse.Listener(
            on_move=on_move, on_click=on_click, on_scroll=on_scroll
        )
        self._kb_listener = keyboard.Listener(
            on_press=on_key_press, on_release=on_key_release
        )
        self._mouse_listener.start()
        self._kb_listener.start()
        self._on_log("Recording started (mouse moves, drags, clicks, scroll, multi-key).")
        return True

    def stop_recording(self) -> None:
        if self._state != "RECORDING":
            return
        self._set_state("IDLE")
        if self._mouse_listener is not None:
            self._mouse_listener.stop()
            self._mouse_listener = None
        if self._kb_listener is not None:
            self._kb_listener.stop()
            self._kb_listener = None

        with self._lock:
            count = len(self.events)
            dur = self.duration
        self._on_event_recorded(count, dur, "Recording stopped")
        self._on_log(f"Recording stopped: {count} event(s), {dur:.2f}s duration.")

    def start_playback(self) -> bool:
        if self._state != "IDLE":
            self._on_log(f"Cannot start playback while state is {self._state}.")
            return False
        if not self.events:
            self._on_log("No recorded events to play.")
            return False

        events_snapshot = list(self.events)
        speed = max(0.05, float(self.config.playback_speed))
        repeat_count = max(0, int(self.config.repeat_count))
        step_loop = StepLoopConfig(
            enabled=self.config.step_loop.enabled,
            start_step=self.config.step_loop.start_step,
            end_step=self.config.step_loop.end_step,
            loop_count=max(0, int(self.config.step_loop.loop_count)),
        )

        self._stop_playback_event.clear()
        self._set_state("PLAYING")
        loop_desc = (
            f", step-loop={step_loop.start_step}..{step_loop.end_step} x"
            f"{'∞' if step_loop.loop_count == 0 else step_loop.loop_count}"
            if step_loop.enabled
            else ""
        )
        self._on_log(
            f"Playback started ({len(events_snapshot)} events, speed={speed:.2f}x, "
            f"loops={'∞' if repeat_count == 0 else repeat_count}{loop_desc})."
        )

        self._playback_thread = threading.Thread(
            target=self._playback_worker,
            args=(events_snapshot, speed, repeat_count, step_loop),
            daemon=True,
        )
        self._playback_thread.start()
        return True

    def stop_playback(self) -> None:
        if self._state != "PLAYING":
            return
        self._stop_playback_event.set()
        self._on_log("Stopping playback...")

    @staticmethod
    def _find_matching_end(
        segment: List[Dict[str, Any]], start_idx: int, open_type: str, close_type: str
    ) -> int:
        depth = 0
        for j in range(start_idx, len(segment)):
            t = segment[j].get("type")
            if t == open_type:
                depth += 1
            elif t == close_type:
                depth -= 1
                if depth == 0:
                    return j
        return len(segment) - 1

    def _execute_segment(
        self,
        segment: List[Dict[str, Any]],
        base_t: float,
        speed: float,
        loop_idx: int,
        repeat_count: int,
        play_start: float,
        mouse_ctrl: mouse.Controller,
        kb_ctrl: keyboard.Controller,
        held_buttons: Set[str],
        held_keys: Dict[Tuple[str, Any], Any],
    ) -> None:
        """Play a contiguous slice of events using relative delta timing from base_t."""
        prev_t = base_t
        last_ui_ts = 0.0
        i = 0
        while i < len(segment):
            if self._stop_playback_event.is_set():
                break

            ev = segment[i]
            delta_sec = max(0.0, (ev["t"] - prev_t) / speed)
            prev_t = ev["t"]
            if delta_sec > 0 and self._stop_playback_event.wait(delta_sec):
                break

            ev_type = ev["type"]
            elapsed = time.perf_counter() - play_start

            if ev_type == "repeat_start":
                end_i = self._find_matching_end(segment, i, "repeat_start", "repeat_end")
                inner = segment[i + 1 : end_i]
                cnt = max(0, int(ev.get("count", 0)))
                sub_iter = 0
                while not self._stop_playback_event.is_set():
                    if cnt > 0 and sub_iter >= cnt:
                        break
                    sub_iter += 1
                    inner_base = ev["t"] if sub_iter == 1 else (inner[0]["t"] if inner else ev["t"])
                    self._execute_segment(
                        inner, inner_base, speed, loop_idx, repeat_count, play_start,
                        mouse_ctrl, kb_ctrl, held_buttons, held_keys,
                    )
                    self._release_all(mouse_ctrl, kb_ctrl, held_buttons, held_keys)
                    if not inner and self._stop_playback_event.wait(0.05):
                        break
                prev_t = segment[end_i]["t"]
                i = end_i + 1
                continue

            if ev_type == "if_image":
                end_i = self._find_matching_end(segment, i, "if_image", "if_end")
                inner = segment[i + 1 : end_i]
                raw_reg = ev.get("region")
                reg = tuple(int(v) for v in raw_reg) if isinstance(raw_reg, (list, tuple)) and len(raw_reg) == 4 else None
                sc_cfg = ScreenCheckConfig(
                    enabled=True,
                    reference_image=str(ev.get("image_path", "")),
                    region=reg,  # type: ignore[arg-type]
                    threshold=float(ev.get("threshold", 0.95)),
                )
                matched, sim = self.check_screen_match(sc_cfg)
                if matched:
                    self._execute_segment(
                        inner, ev["t"], speed, loop_idx, repeat_count, play_start,
                        mouse_ctrl, kb_ctrl, held_buttons, held_keys,
                    )
                else:
                    self._on_playback_progress(
                        loop_idx, repeat_count, elapsed, f"If-Image false ({sim * 100:.1f}%)"
                    )
                prev_t = segment[end_i]["t"]
                i = end_i + 1
                continue

            if ev_type == "wait":
                wait_dur = max(0.0, float(ev.get("duration", 0.5)) / speed)
                self._on_playback_progress(loop_idx, repeat_count, elapsed, f"Wait {wait_dur:.2f}s")
                if wait_dur > 0:
                    self._stop_playback_event.wait(wait_dur)
                i += 1
                continue

            if ev_type == "move":
                mouse_ctrl.position = (ev["x"], ev["y"])
                now_mono = time.monotonic()
                if (now_mono - last_ui_ts) >= 0.05:
                    last_ui_ts = now_mono
                    self._on_playback_progress(
                        loop_idx, repeat_count, elapsed, f"Move ({int(ev['x'])}, {int(ev['y'])})"
                    )
            elif ev_type == "click":
                mouse_ctrl.position = (ev["x"], ev["y"])
                btn = _str_to_button(ev["button"])
                if ev["pressed"]:
                    mouse_ctrl.press(btn)
                    held_buttons.add(ev["button"])
                else:
                    mouse_ctrl.release(btn)
                    held_buttons.discard(ev["button"])
                action = "Down" if ev["pressed"] else "Up"
                self._on_playback_progress(
                    loop_idx,
                    repeat_count,
                    elapsed,
                    f"Mouse {ev['button']} {action}",
                )
            elif ev_type == "scroll":
                mouse_ctrl.position = (ev["x"], ev["y"])
                mouse_ctrl.scroll(ev["dx"], ev["dy"])
                self._on_playback_progress(
                    loop_idx,
                    repeat_count,
                    elapsed,
                    f"Scroll ({ev['dx']:+.0f}, {ev['dy']:+.0f})",
                )
            elif ev_type == "key":
                key_obj = _dict_to_key(ev)
                if key_obj is not None:
                    ident = _key_identity(key_obj)
                    if ev["pressed"]:
                        kb_ctrl.press(key_obj)
                        held_keys[ident] = key_obj
                    else:
                        kb_ctrl.release(key_obj)
                        held_keys.pop(ident, None)
                    action = "Down" if ev["pressed"] else "Up"
                    self._on_playback_progress(
                        loop_idx,
                        repeat_count,
                        elapsed,
                        f"Key {action}: {format_key_label(key_obj)}",
                    )
            elif ev_type == "screenshot":
                self._on_playback_progress(
                    loop_idx,
                    repeat_count,
                    elapsed,
                    f"Screenshot: {ev.get('label', 'marker')}",
                )
            i += 1

    def record_timeline_screenshot(self, save_path: str | Path) -> Dict[str, Any]:
        """Capture the screen, save PNG, and insert a screenshot marker into the macro timeline."""
        path = Path(save_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        img = ImageGrab.grab()
        img.save(path, format="PNG")
        now = (
            (self._record_base_offset + (time.perf_counter() - self._record_start_time))
            if self._state == "RECORDING"
            else (self.duration + 0.05 if self.events else 0.0)
        )
        ev = {
            "type": "screenshot",
            "t": float(now),
            "image_path": str(path),
            "label": path.name,
        }
        with self._lock:
            self.events.append(ev)
            count = len(self.events)
        self._on_event_recorded(count, ev["t"], f"Screenshot: {path.name}")
        self._on_log(f"Timeline screenshot saved ({img.width}x{img.height}): {path.name}.")
        return ev

    def capture_reference_screenshot(self, save_path: str | Path) -> Path:
        """Capture the full screen, save as PNG, and set as the active screen-check reference."""
        path = Path(save_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        img = ImageGrab.grab()
        img.save(path, format="PNG")
        self.config.screen_check.reference_image = str(path)
        self._on_log(f"Saved reference screenshot ({img.width}x{img.height}) to {path.name}.")
        return path

    def check_screen_match(self, cfg: ScreenCheckConfig) -> Tuple[bool, float]:
        """Compare the live screen against cfg.reference_image (optionally cropped to cfg.region)."""
        ref_path = Path(cfg.reference_image)
        if not cfg.reference_image or not ref_path.exists():
            self._on_log("Screen check skipped: reference screenshot not found.")
            return True, 1.0
        with Image.open(ref_path) as ref_img:
            curr_img = ImageGrab.grab()
            sim = compute_image_similarity(ref_img, curr_img, region=cfg.region)
        return (sim >= cfg.threshold), sim

    def _playback_worker(
        self,
        events: List[Dict[str, Any]],
        speed: float,
        repeat_count: int,
        step_loop: StepLoopConfig,
    ) -> None:
        mouse_ctrl = mouse.Controller()
        kb_ctrl = keyboard.Controller()
        held_keys: Dict[Tuple[str, Any], Any] = {}
        held_buttons: Set[str] = set()
        play_start = time.perf_counter()
        screen_check = self.config.screen_check

        try:
            loop_idx = 0
            while not self._stop_playback_event.is_set():
                if repeat_count > 0 and loop_idx >= repeat_count:
                    break
                loop_idx += 1

                active_events = events
                base_start_t = 0.0
                if screen_check.enabled and screen_check.reference_image:
                    matched, sim = self.check_screen_match(screen_check)
                    had_mismatch = False
                    while not matched and not self._stop_playback_event.is_set():
                        had_mismatch = True
                        self._on_log(
                            f"Screen mismatch ({sim * 100:.1f}% < {screen_check.threshold * 100:.1f}%) — "
                            f"running recovery & restarting from step #{screen_check.restart_step}."
                        )
                        if screen_check.recovery_events:
                            self._execute_segment(
                                screen_check.recovery_events, 0.0, speed, loop_idx, repeat_count,
                                play_start, mouse_ctrl, kb_ctrl, held_buttons, held_keys,
                            )
                            self._release_all(mouse_ctrl, kb_ctrl, held_buttons, held_keys)
                        else:
                            if self._stop_playback_event.wait(0.2):
                                break
                        matched, sim = self.check_screen_match(screen_check)

                    if self._stop_playback_event.is_set():
                        break
                    if had_mismatch and events:
                        restart_idx = max(0, min(len(events) - 1, screen_check.restart_step - 1))
                        active_events = events[restart_idx:]
                        base_start_t = active_events[0]["t"]

                if step_loop.enabled and active_events:
                    start_idx = max(0, min(len(active_events) - 1, step_loop.start_step - 1))
                    end_idx = max(start_idx, min(len(active_events) - 1, step_loop.end_step - 1))
                    prefix = active_events[:start_idx]
                    loop_slice = active_events[start_idx : end_idx + 1]
                    suffix = active_events[end_idx + 1 :]

                    if prefix:
                        self._execute_segment(
                            prefix, base_start_t, speed, loop_idx, repeat_count, play_start,
                            mouse_ctrl, kb_ctrl, held_buttons, held_keys,
                        )
                        prev_t = prefix[-1]["t"]
                    else:
                        prev_t = base_start_t

                    sub_iter = 0
                    while not self._stop_playback_event.is_set():
                        if step_loop.loop_count > 0 and sub_iter >= step_loop.loop_count:
                            break
                        sub_iter += 1
                        base_t = prev_t if sub_iter == 1 else loop_slice[0]["t"]
                        self._execute_segment(
                            loop_slice, base_t, speed, loop_idx, repeat_count, play_start,
                            mouse_ctrl, kb_ctrl, held_buttons, held_keys,
                        )
                        self._release_all(mouse_ctrl, kb_ctrl, held_buttons, held_keys)

                    if suffix and not self._stop_playback_event.is_set():
                        self._execute_segment(
                            suffix, loop_slice[-1]["t"], speed, loop_idx, repeat_count,
                            play_start, mouse_ctrl, kb_ctrl, held_buttons, held_keys,
                        )
                else:
                    self._execute_segment(
                        active_events, base_start_t, speed, loop_idx, repeat_count, play_start,
                        mouse_ctrl, kb_ctrl, held_buttons, held_keys,
                    )

                # Release any lingering held keys/buttons at the end of a loop
                self._release_all(mouse_ctrl, kb_ctrl, held_buttons, held_keys)
        except Exception as exc:
            self._on_log(f"Playback error: {exc}")
        finally:
            self._release_all(mouse_ctrl, kb_ctrl, held_buttons, held_keys)
            was_stopped = self._stop_playback_event.is_set()
            self._set_state("IDLE")
            self._on_log("Playback stopped." if was_stopped else "Playback completed.")

    @staticmethod
    def _release_all(
        mouse_ctrl: mouse.Controller,
        kb_ctrl: keyboard.Controller,
        held_buttons: Set[str],
        held_keys: Dict[Tuple[str, Any], Any],
    ) -> None:
        for btn_name in list(held_buttons):
            try:
                mouse_ctrl.release(_str_to_button(btn_name))
            except Exception:
                pass
        held_buttons.clear()

        for ident, key_obj in list(held_keys.items()):
            try:
                kb_ctrl.release(key_obj)
            except Exception:
                pass
            held_keys.pop(ident, None)

    @staticmethod
    def _serialize_screen_check(sc: ScreenCheckConfig) -> Dict[str, Any]:
        return {
            "enabled": sc.enabled,
            "reference_image": sc.reference_image,
            "region": list(sc.region) if sc.region is not None else None,
            "threshold": sc.threshold,
            "restart_step": sc.restart_step,
            "recovery_events": sc.recovery_events,
        }

    @staticmethod
    def _deserialize_screen_check(data: Optional[Dict[str, Any]]) -> ScreenCheckConfig:
        sc = data or {}
        raw_region = sc.get("region")
        region = tuple(int(v) for v in raw_region) if isinstance(raw_region, list) and len(raw_region) == 4 else None
        return ScreenCheckConfig(
            enabled=bool(sc.get("enabled", False)),
            reference_image=str(sc.get("reference_image", "")),
            region=region,  # type: ignore[arg-type]
            threshold=float(sc.get("threshold", 0.95)),
            restart_step=int(sc.get("restart_step", 1)),
            recovery_events=list(sc.get("recovery_events") or []),
        )

    def save_macro(self, file_path: str | Path) -> None:
        path = Path(file_path)
        payload = {
            "version": 1,
            "duration": self.duration,
            "event_count": len(self.events),
            "step_loop": {
                "enabled": self.config.step_loop.enabled,
                "start_step": self.config.step_loop.start_step,
                "end_step": self.config.step_loop.end_step,
                "loop_count": self.config.step_loop.loop_count,
            },
            "screen_check": self._serialize_screen_check(self.config.screen_check),
            "events": self.events,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._on_log(f"Saved {len(self.events)} events to {path.name}.")

    def load_macro(self, file_path: str | Path) -> None:
        if self._state != "IDLE":
            self._on_log("Stop recording or playback before loading a macro.")
            return
        path = Path(file_path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        events = payload.get("events", [])
        sl = payload.get("step_loop") or {}
        self.config.step_loop = StepLoopConfig(
            enabled=bool(sl.get("enabled", False)),
            start_step=int(sl.get("start_step", 1)),
            end_step=int(sl.get("end_step", max(1, len(events)))),
            loop_count=int(sl.get("loop_count", 2)),
        )
        self.config.screen_check = self._deserialize_screen_check(payload.get("screen_check"))
        with self._lock:
            self.events = events
        self._on_event_recorded(len(self.events), self.duration, f"Loaded {path.name}")
        self._on_log(f"Loaded {len(self.events)} events ({self.duration:.2f}s) from {path.name}.")

    def export_macro(self, file_path: str | Path, macro_name: str = "macro") -> None:
        """Export a self-contained, shareable macro bundle (.pymacro.json)."""
        if not self.events:
            raise ValueError("Cannot export an empty macro.")
        path = Path(file_path)
        payload = {
            "format": "pymacro",
            "version": 2,
            "name": macro_name.strip() or path.stem,
            "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "duration": self.duration,
            "event_count": len(self.events),
            "settings": {
                "playback_speed": self.config.playback_speed,
                "repeat_count": self.config.repeat_count,
                "move_sample_ms": self.config.move_sample_ms,
                "record_moves": self.config.record_moves,
                "record_hotkey": self.config.record_hotkey,
                "play_hotkey": self.config.play_hotkey,
                "screenshot_hotkey": self.config.screenshot_hotkey,
            },
            "step_loop": {
                "enabled": self.config.step_loop.enabled,
                "start_step": self.config.step_loop.start_step,
                "end_step": self.config.step_loop.end_step,
                "loop_count": self.config.step_loop.loop_count,
            },
            "screen_check": self._serialize_screen_check(self.config.screen_check),
            "events": self.events,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._on_log(f"Exported macro '{payload['name']}' ({len(self.events)} events) to {path.name}.")

    def import_macro(self, file_path: str | Path, append: bool = False) -> Dict[str, Any]:
        """Import a macro file (exported bundle or legacy JSON). Optionally appends to current events."""
        if self._state != "IDLE":
            raise RuntimeError("Stop recording or playback before importing a macro.")
        path = Path(file_path)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"Invalid macro JSON: {exc}") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
            raise ValueError("Macro file must contain an 'events' list.")

        raw_events = payload["events"]
        for ev in raw_events:
            if not isinstance(ev, dict) or "type" not in ev or "t" not in ev:
                raise ValueError("Each macro event must be an object with 'type' and 't'.")

        imported_events = [dict(ev) for ev in raw_events]
        name = str(payload.get("name") or path.stem.replace(".pymacro", "").replace(".tdsmacro", ""))

        if append and self.events:
            base_offset = self.duration + 0.05
            first_t = float(imported_events[0]["t"]) if imported_events else 0.0
            for ev in imported_events:
                ev["t"] = base_offset + max(0.0, float(ev["t"]) - first_t)
            with self._lock:
                self.events.extend(imported_events)
            action_label = f"Appended {len(imported_events)} events from {path.name}"
        else:
            settings = payload.get("settings") or {}
            if "playback_speed" in settings:
                self.config.playback_speed = float(settings["playback_speed"])
            if "repeat_count" in settings:
                self.config.repeat_count = int(settings["repeat_count"])
            if "move_sample_ms" in settings:
                self.config.move_sample_ms = float(settings["move_sample_ms"])
            if "record_moves" in settings:
                self.config.record_moves = bool(settings["record_moves"])
            if "record_hotkey" in settings:
                self.config.record_hotkey = str(settings["record_hotkey"])
            if "play_hotkey" in settings:
                self.config.play_hotkey = str(settings["play_hotkey"])
            if "screenshot_hotkey" in settings:
                self.config.screenshot_hotkey = str(settings["screenshot_hotkey"])

            sl = payload.get("step_loop") or {}
            self.config.step_loop = StepLoopConfig(
                enabled=bool(sl.get("enabled", False)),
                start_step=int(sl.get("start_step", 1)),
                end_step=int(sl.get("end_step", max(1, len(imported_events)))),
                loop_count=int(sl.get("loop_count", 2)),
            )
            self.config.screen_check = self._deserialize_screen_check(payload.get("screen_check"))
            with self._lock:
                self.events = imported_events
            action_label = f"Imported {name} ({len(imported_events)} events)"

        self._on_event_recorded(len(self.events), self.duration, action_label)
        self._on_log(action_label + ".")
        return {"name": name, "event_count": len(imported_events), "appended": append}
