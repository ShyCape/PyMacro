"""PyMacro — Cross-platform Python Macro Recorder & Player.

Records mouse moves, drags, clicks, scrolls, single & multi-key presses,
and simultaneous inputs with a dark-mode Tkinter UI.
"""

from __future__ import annotations

import datetime
import json
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

from addons import ADDON_CATALOG, AddonManager
from updater import AppUpdater
from macro_engine import (
    MacroEngine,
    ScreenCheckConfig,
    StepLoopConfig,
    build_editor_blocks,
    format_event_summary,
    get_block_style,
    resolve_step_loop_count,
)


IS_WINDOWS = sys.platform.startswith("win")
FONT_DISPLAY = ("Segoe UI", 17, "bold") if IS_WINDOWS else ("SF Pro Display", 18, "bold")
FONT_TEXT = "Segoe UI" if IS_WINDOWS else "SF Pro Text"
FONT_MONO = "Consolas" if IS_WINDOWS else "Menlo"
CURSOR_HAND = "hand2" if IS_WINDOWS else "pointinghand"
MAX_LOG_LINES = 500


BG_DARK = "#2e2e2e"
BG_INPUT = "#454545"
BG_LOG = "#141414"
FG_PRIMARY = "#f0f0f0"
FG_MUTED = "#9e9e9e"
FG_BLUE = "#4da6ff"
BORDER_COLOR = "#4a4a4a"

BADGE_COLORS = {
    "IDLE": "#d94f43",
    "RECORDING": "#e67e22",
    "PLAYING": "#2e9e5b",
}


def _format_hms(seconds: float) -> str:
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}h {mins}m {secs}s"


def compute_scroll_units(delta: int, is_windows: bool = IS_WINDOWS) -> int:
    """Convert Tkinter MouseWheel delta into non-zero yview_scroll units for macOS & Windows."""
    if delta == 0:
        return 0
    if is_windows:
        step = int(-delta / 120)
        return step if step != 0 else (-1 if delta > 0 else 1)
    return -int(delta)


class MacroApp:
    def __init__(
        self, root: tk.Tk, addon_manager: Optional[AddonManager] = None
    ) -> None:
        self.root = root
        self.root.title("PyMacro")
        self.root.configure(bg=BG_DARK)
        self.root.geometry("680x720")
        self.root.minsize(620, 640)

        self.addon_manager = addon_manager or AddonManager(
            Path(__file__).resolve().parent,
            repo_raw_base="https://raw.githubusercontent.com/ShyCape/PyMacro/main",
        )
        self.updater = AppUpdater(Path(__file__).resolve().parent)
        self._elapsed_timer_id: Optional[str] = None
        self._active_start_ts: Optional[float] = None
        self.prefs_window: Optional[tk.Toplevel] = None
        self._current_macro_path: Optional[Path] = None
        self.open_file_var = tk.StringVar(value="(Unsaved)")
        self.steps_window: Optional[tk.Toplevel] = None
        self.steps_canvas: Optional[tk.Canvas] = None
        self.steps_listbox: Optional[tk.Listbox] = None
        self._steps_file_buttons: list[ttk.Button] = []
        self._selected_step_indices: set[int] = set()
        self._last_clicked_step: Optional[int] = None
        self._block_y_bounds: list[tuple[int, float, float]] = []
        self._block_x_bounds: list[tuple[int, float, float]] = []
        self._editor_blocks: list[dict] = []
        self._block_drag_idx: Optional[int] = None
        self._block_drag_start_y: int = 0
        self._block_drag_moved: bool = False
        self._drop_line_id: Optional[int] = None
        self._marquee_start: Optional[tuple[float, float]] = None
        self._marquee_rect_id: Optional[int] = None
        self._step_preview_canvas: Optional[tk.Canvas] = None
        self._step_preview_photo: Optional[ImageTk.PhotoImage] = None
        self._step_detail_var = tk.StringVar(value="Click any block to inspect.\nShift-click to select a loop range.")
        self._inspector_mode_var = tk.StringVar(value="finite")
        self._inspector_amount_var = tk.StringVar(value="2")
        self._inspector_amount_widgets: list[tk.Widget] = []
        self._inspector_inf_radio: Optional[tk.Radiobutton] = None
        self.screen_editor_window: Optional[tk.Toplevel] = None
        self._editor_canvas: Optional[tk.Canvas] = None
        self._editor_photo: Optional[ImageTk.PhotoImage] = None
        self._editor_scale: float = 1.0
        self._drag_start: Optional[tuple[int, int]] = None
        self._drag_rect_id: Optional[int] = None

        self.engine = MacroEngine(
            on_log=lambda msg: self.root.after(0, self.append_log, msg),
            on_state_change=lambda st: self.root.after(0, self._handle_state_change, st),
            on_event_recorded=lambda c, d, desc: self.root.after(
                0, self._handle_event_recorded, c, d, desc
            ),
            on_playback_progress=lambda l, t, e, desc: self.root.after(
                0, self._handle_playback_progress, l, t, e, desc
            ),
            on_hotkey_action=lambda act: self.root.after(0, self._handle_hotkey_action, act),
        )

        # Tk Variables
        self.macro_name_var = tk.StringVar(value="default-macro")
        self.record_hotkey_var = tk.StringVar(value="f9")
        self.play_hotkey_var = tk.StringVar(value="f10")
        self.screenshot_hotkey_var = tk.StringVar(value="f8")
        self.timeline_shot_hotkey_var = tk.StringVar(value="f7")
        self.repeat_count_var = tk.StringVar(value="1")
        self.speed_var = tk.StringVar(value="1.0")
        self.sample_ms_var = tk.StringVar(value="50")
        self.record_moves_var = tk.BooleanVar(value=True)

        self.step_loop_enabled_var = tk.BooleanVar(value=False)
        self.step_loop_start_var = tk.StringVar(value="1")
        self.step_loop_end_var = tk.StringVar(value="1")
        self.step_loop_count_var = tk.StringVar(value="0")
        self.step_loop_mode_var = tk.StringVar(value="infinite")
        self.step_loop_finite_var = tk.StringVar(value="2")

        self.screen_check_enabled_var = tk.BooleanVar(value=False)
        self.screen_check_threshold_var = tk.StringVar(value="95")
        self.screen_check_restart_var = tk.StringVar(value="1")
        self.screen_check_region_var = tk.StringVar(value="Full Screen")
        self.screen_check_recovery_var = tk.StringVar(value="0 recovery action(s)")

        self.events_count_var = tk.StringVar(value="0")
        self.duration_var = tk.StringVar(value="0.00 s")
        self.loop_var = tk.StringVar(value="0 / 1")
        self.elapsed_var = tk.StringVar(value="0h 0m 0s")
        self.last_event_var = tk.StringVar(value="Ready — press Record or F9 to capture.")

        self._configure_styles()
        self._build_ui()
        self._apply_addon_visibility()
        self._log_startup_messages()

        self.engine.start_hotkey_listener()
        self.root.bind_all("<Button-1>", self._on_global_click_focus, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        if addon_manager is None:
            threading.Thread(target=self._run_background_update_check, daemon=True).start()

    def _run_background_update_check(self) -> None:
        base_res = self.updater.check_and_update_base()
        addons_updated = self.updater.update_installed_addons(self.addon_manager)
        if base_res.get("updated"):
            self.root.after(
                0,
                self.append_log,
                f"Updated PyMacro base to v{base_res['new_version']} (restart to apply).",
            )
        if addons_updated:
            self.root.after(
                0,
                self.append_log,
                f"Updated addon(s): {', '.join(addons_updated)}.",
            )
            self.root.after(0, self._render_preferences_addons)

    def _on_global_click_focus(self, event: tk.Event) -> None:
        """Exit focus from any text box when clicking anywhere else."""
        widget = getattr(event, "widget", None)
        if widget is None or not isinstance(widget, tk.Misc):
            return
        try:
            if widget.winfo_class() not in ("Entry", "TEntry", "Text"):
                widget.winfo_toplevel().focus_set()
        except tk.TclError:
            pass

    def _configure_styles(self) -> None:
        """Use the 'clam' theme so ttk.Button spans and accepts clicks across its full area on macOS."""
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(
            "TButton",
            background="#555555",
            foreground="#ffffff",
            bordercolor="#686868",
            lightcolor="#5f5f5f",
            darkcolor="#444444",
            focuscolor=FG_BLUE,
            padding=(10, 6),
            font=(FONT_TEXT, 11),
            anchor="center",
        )
        style.map(
            "TButton",
            background=[("active", "#686868"), ("pressed", "#424242"), ("disabled", "#383838")],
            foreground=[("disabled", "#888888")],
            bordercolor=[("active", "#808080"), ("disabled", "#444444")],
        )
        style.configure(
            "Vertical.TScrollbar",
            background="#4a4a4a",
            troughcolor="#1e1e1e",
            bordercolor="#2e2e2e",
            arrowcolor="#d0d0d0",
        )
        style.configure("TNotebook", background=BG_DARK, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background="#3c3c3c",
            foreground="#d0d0d0",
            padding=(12, 5),
            font=(FONT_TEXT, 10, "bold"),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#555555")],
            foreground=[("selected", "#ffffff")],
        )

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=BG_DARK, padx=14, pady=10)
        outer.pack(fill="both", expand=True)

        # --- Top Header ---
        header = tk.Frame(outer, bg=BG_DARK)
        header.pack(fill="x", pady=(0, 8))

        tk.Label(
            header,
            text="PyMacro",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("SF Pro Display", 18, "bold"),
        ).pack(side="left")

        self.status_badge = tk.Label(
            header,
            text="IDLE",
            bg=BADGE_COLORS["IDLE"],
            fg="#ffffff",
            font=("SF Pro Text", 10, "bold"),
            padx=16,
            pady=4,
        )
        self.status_badge.pack(side="right")

        ttk.Button(
            header, text="Preferences", command=self.open_preferences_window
        ).pack(side="right", padx=(0, 8))

        # --- Section 1: Configuration & Hotkeys ---
        cfg_box = tk.LabelFrame(
            outer,
            text=" Macro Configuration & Hotkeys ",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("SF Pro Text", 11),
            padx=14,
            pady=10,
            bd=1,
            relief="groove",
        )
        cfg_box.pack(fill="x", pady=(0, 6))
        cfg_box.columnconfigure(1, weight=1)
        cfg_box.columnconfigure(3, weight=1)

        self._add_label(cfg_box, "Macro Name:", 0, 0)
        self._add_entry(cfg_box, self.macro_name_var, 0, 1)
        self._add_label(cfg_box, "Open File:", 0, 2)
        tk.Label(
            cfg_box,
            textvariable=self.open_file_var,
            bg=BG_DARK,
            fg=FG_BLUE,
            font=(FONT_MONO, 10),
            anchor="w",
        ).grid(row=0, column=3, sticky="ew", padx=(0, 10), pady=4)

        self._add_label(cfg_box, "Repeat Count:", 1, 0)
        self._add_entry(cfg_box, self.repeat_count_var, 1, 1)
        self._add_label(cfg_box, "Playback Speed (x):", 1, 2)
        self._add_entry(cfg_box, self.speed_var, 1, 3)

        self._add_label(cfg_box, "Move Sample (ms):", 2, 0)
        self._add_entry(cfg_box, self.sample_ms_var, 2, 1)

        moves_chk = tk.Checkbutton(
            cfg_box,
            text="Record Mouse Moves",
            variable=self.record_moves_var,
            bg=BG_DARK,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_DARK,
            activeforeground=FG_PRIMARY,
            font=(FONT_TEXT, 11),
            anchor="w",
            cursor=CURSOR_HAND,
        )
        moves_chk.grid(row=2, column=2, columnspan=2, sticky="ew", padx=(10, 0), pady=4)

        self._main_hotkeys_frame = tk.Frame(cfg_box, bg=BG_DARK)
        self._main_hotkeys_frame.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(2, 0))
        self._main_hotkeys_frame.columnconfigure(1, weight=1)
        self._main_hotkeys_frame.columnconfigure(3, weight=1)

        self._add_label(self._main_hotkeys_frame, "Record Hotkey:", 0, 0)
        self._add_entry(self._main_hotkeys_frame, self.record_hotkey_var, 0, 1)
        self._add_label(self._main_hotkeys_frame, "Play / Stop Hotkey:", 0, 2)
        self._add_entry(self._main_hotkeys_frame, self.play_hotkey_var, 0, 3)

        self._add_label(self._main_hotkeys_frame, "Screenshot Hotkey:", 1, 0)
        self._add_entry(self._main_hotkeys_frame, self.screenshot_hotkey_var, 1, 1)
        screen_chk = tk.Checkbutton(
            self._main_hotkeys_frame,
            text="Enable Screen Match Check",
            variable=self.screen_check_enabled_var,
            bg=BG_DARK,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_DARK,
            activeforeground=FG_PRIMARY,
            font=(FONT_TEXT, 11),
            anchor="w",
            cursor=CURSOR_HAND,
        )
        screen_chk.grid(row=1, column=2, columnspan=2, sticky="ew", padx=(10, 0), pady=4)

        self._add_label(self._main_hotkeys_frame, "Timeline Shot Key:", 2, 0)
        self._add_entry(self._main_hotkeys_frame, self.timeline_shot_hotkey_var, 2, 1)
        tk.Label(
            self._main_hotkeys_frame,
            text="Saves screen into timeline (F7)",
            bg=BG_DARK,
            fg=FG_MUTED,
            font=(FONT_TEXT, 10),
            anchor="w",
        ).grid(row=2, column=2, columnspan=2, sticky="w", padx=(10, 0), pady=4)

        tk.Label(
            outer,
            text="Global hotkeys & input capture require macOS Accessibility permission for Python / Terminal. Repeat 0 = infinite loop.",
            bg=BG_DARK,
            fg=FG_MUTED,
            font=("SF Pro Text", 10),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        # --- Action Buttons Row ---
        btn_row = tk.Frame(outer, bg=BG_DARK)
        btn_row.pack(fill="x", pady=(0, 12))
        btn_row.columnconfigure(0, weight=2)
        btn_row.columnconfigure(1, weight=2)
        btn_row.columnconfigure(2, weight=1)
        btn_row.columnconfigure(3, weight=1)
        btn_row.columnconfigure(4, weight=1)
        btn_row.columnconfigure(5, weight=1)

        self.record_btn = ttk.Button(
            btn_row, text="Record (F9)", command=self.toggle_record
        )
        self.record_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))

        self.play_btn = ttk.Button(
            btn_row, text="Play (F10)", command=self.toggle_play
        )
        self.play_btn.grid(row=0, column=1, sticky="ew", padx=(0, 5))

        self.save_btn = ttk.Button(btn_row, text="Save", command=self.save_macro)
        self.save_btn.grid(row=0, column=2, sticky="ew", padx=(0, 5))

        self.load_btn = ttk.Button(btn_row, text="Load", command=self.load_macro)
        self.load_btn.grid(row=0, column=3, sticky="ew", padx=(0, 5))

        self.export_btn = ttk.Button(btn_row, text="Export", command=self.export_macro)
        self.export_btn.grid(row=0, column=4, sticky="ew", padx=(0, 5))

        self.import_btn = ttk.Button(btn_row, text="Import", command=self.import_macro)
        self.import_btn.grid(row=0, column=5, sticky="ew")

        # --- Section 2: Real-Time Telemetry & Macro Health ---
        tel_box = tk.LabelFrame(
            outer,
            text=" Real-Time Telemetry & Macro Health ",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("SF Pro Text", 11),
            padx=14,
            pady=10,
            bd=1,
            relief="groove",
        )
        tel_box.pack(fill="x", pady=(0, 10))
        tel_box.columnconfigure(1, weight=1)
        tel_box.columnconfigure(3, weight=1)

        self._add_telemetry_pair(tel_box, "Events Recorded:", self.events_count_var, 0, 0)
        self._add_telemetry_pair(tel_box, "Macro Duration:", self.duration_var, 0, 2)
        self._add_telemetry_pair(tel_box, "Playback Loop:", self.loop_var, 1, 0)
        self._add_telemetry_pair(tel_box, "Elapsed Time:", self.elapsed_var, 1, 2)

        tk.Label(
            tel_box,
            text="Last Event:",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("SF Pro Text", 11, "bold"),
            anchor="w",
        ).grid(row=2, column=0, sticky="w", pady=(10, 0))

        tk.Label(
            tel_box,
            textvariable=self.last_event_var,
            bg=BG_DARK,
            fg=FG_BLUE,
            font=("SF Pro Text", 11, "bold"),
            anchor="w",
        ).grid(row=2, column=1, columnspan=3, sticky="ew", padx=(6, 0), pady=(10, 0))

        tel_actions = tk.Frame(tel_box, bg=BG_DARK)
        tel_actions.grid(row=3, column=0, columnspan=4, sticky="e", pady=(8, 0))
        self.screen_check_btn = ttk.Button(
            tel_actions, text="Screen Check", command=self.open_screen_editor
        )
        self.screen_check_btn.pack(side="left", padx=(0, 6))
        self.view_steps_btn = ttk.Button(
            tel_actions, text="View Steps", command=self.open_steps_window
        )
        self.view_steps_btn.pack(side="left", padx=(0, 6))
        self.clear_btn = ttk.Button(
            tel_actions, text="Clear Macro", command=self.clear_macro
        )
        self.clear_btn.pack(side="left")

        # --- Section 3: Activity Log ---
        log_box = tk.LabelFrame(
            outer,
            text=" Activity Log ",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("SF Pro Text", 11),
            padx=10,
            pady=8,
            bd=1,
            relief="groove",
        )
        log_box.pack(fill="both", expand=True)

        log_inner = tk.Frame(log_box, bg=BG_LOG)
        log_inner.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            log_inner,
            bg=BG_LOG,
            fg="#d4d4d4",
            insertbackground="#ffffff",
            font=("Menlo", 11),
            bd=0,
            padx=8,
            pady=8,
            wrap="word",
            state="disabled",
            height=10,
        )
        scrollbar = ttk.Scrollbar(log_inner, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _add_label(self, parent: tk.Widget, text: str, row: int, col: int) -> None:
        tk.Label(
            parent,
            text=text,
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("SF Pro Text", 11),
            anchor="e",
        ).grid(row=row, column=col, sticky="e", padx=(0, 8), pady=4)

    def _add_entry(
        self, parent: tk.Widget, var: tk.StringVar, row: int, col: int, colspan: int = 1
    ) -> None:
        entry = tk.Entry(
            parent,
            textvariable=var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground="#ffffff",
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER_COLOR,
            highlightcolor=FG_BLUE,
            font=("SF Pro Text", 11),
        )
        entry.grid(row=row, column=col, columnspan=colspan, sticky="ew", padx=(0, 10), pady=4, ipady=3)

    def _add_inline_entry(self, parent: tk.Widget, var: tk.StringVar, width: int = 8) -> None:
        entry = tk.Entry(
            parent,
            textvariable=var,
            width=width,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground="#ffffff",
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER_COLOR,
            highlightcolor=FG_BLUE,
            font=("SF Pro Text", 11),
        )
        entry.pack(side="left", ipady=3)

    def _add_telemetry_pair(
        self, parent: tk.Widget, label: str, var: tk.StringVar, row: int, col: int
    ) -> None:
        tk.Label(
            parent,
            text=label,
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("SF Pro Text", 11, "bold"),
            anchor="w",
        ).grid(row=row, column=col, sticky="w", padx=(0, 8), pady=3)
        tk.Label(
            parent,
            textvariable=var,
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=("Menlo", 11),
            anchor="w",
        ).grid(row=row, column=col + 1, sticky="w", padx=(0, 16), pady=3)

    def _log_startup_messages(self) -> None:
        self.append_log("PyMacro ready.")
        self.append_log("Capture supports mouse moves, drags, clicks, scroll & multi-key chords.")
        self.append_log("Hotkeys: Record=F9 | Play/Stop=F10.")

    def append_log(self, message: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{ts}] {message}\n")
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > MAX_LOG_LINES:
            self.log_text.delete("1.0", f"{line_count - MAX_LOG_LINES + 1}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _sync_config_from_ui(self) -> bool:
        try:
            repeat = int(self.repeat_count_var.get().strip() or "1")
            speed = float(self.speed_var.get().strip() or "1.0")
            sample_ms = float(self.sample_ms_var.get().strip() or "50")
            step_start = int(self.step_loop_start_var.get().strip() or "1")
            step_end = int(self.step_loop_end_var.get().strip() or "1")
            step_times = int(self.step_loop_count_var.get().strip() or "2")
            threshold_pct = float(self.screen_check_threshold_var.get().strip() or "95")
            restart_step = int(self.screen_check_restart_var.get().strip() or "1")
            if repeat < 0 or speed <= 0 or sample_ms < 0:
                raise ValueError("Values must be non-negative (speed > 0).")
            if step_start < 1 or step_end < step_start or step_times < 0:
                raise ValueError("Step loop range must satisfy 1 <= From <= To and Times >= 0.")
            if not (1.0 <= threshold_pct <= 100.0) or restart_step < 1:
                raise ValueError("Match threshold must be 1–100% and Restart Step >= 1.")
        except ValueError as exc:
            messagebox.showerror("Invalid Configuration", f"Please check your numeric settings:\n{exc}")
            return False

        self.engine.config.repeat_count = repeat
        self.engine.config.playback_speed = speed
        self.engine.config.move_sample_ms = sample_ms
        self.engine.config.record_moves = bool(self.record_moves_var.get())
        self.engine.config.record_hotkey = self.record_hotkey_var.get().strip().lower() or "f9"
        self.engine.config.play_hotkey = self.play_hotkey_var.get().strip().lower() or "f10"
        self.engine.config.screenshot_hotkey = self.screenshot_hotkey_var.get().strip().lower() or "f8"
        self.engine.config.timeline_shot_hotkey = self.timeline_shot_hotkey_var.get().strip().lower() or "f7"
        self.engine.config.step_loop = StepLoopConfig(
            enabled=bool(self.step_loop_enabled_var.get()),
            start_step=step_start,
            end_step=step_end,
            loop_count=step_times,
        )
        self.engine.config.screen_check.enabled = bool(self.screen_check_enabled_var.get())
        self.engine.config.screen_check.threshold = threshold_pct / 100.0
        self.engine.config.screen_check.restart_step = restart_step
        return True

    def _apply_addon_visibility(self) -> None:
        """Enable or disable optional addon UI controls based on AddonManager state."""
        shot_active = self.addon_manager.is_active("screenshot_tools")
        scratch_active = self.addon_manager.is_active("scratch_editor")
        ui_overhaul = self.addon_manager.is_active("ui_overhaul")

        if hasattr(self, "screen_check_btn") and self.screen_check_btn.winfo_exists():
            if ui_overhaul:
                self.screen_check_btn.pack_forget()
            else:
                if not self.screen_check_btn.winfo_manager():
                    self.screen_check_btn.pack(
                        side="left", padx=(0, 6), before=self.view_steps_btn
                    )
                self.screen_check_btn.configure(state="normal" if shot_active else "disabled")

        if hasattr(self, "view_steps_btn") and self.view_steps_btn.winfo_exists():
            self.view_steps_btn.configure(
                text="Open Scratch Editor" if (ui_overhaul and scratch_active) else "View Steps"
            )

        if not shot_active:
            self.screen_check_enabled_var.set(False)
            self.engine.config.screen_check.enabled = False

        if hasattr(self, "_main_hotkeys_frame") and self._main_hotkeys_frame.winfo_exists():
            if ui_overhaul:
                self._main_hotkeys_frame.grid_remove()
            else:
                self._main_hotkeys_frame.grid()

    def open_preferences_window(self) -> None:
        """Open Preferences (Addons & Keybinds) to manage optional addons and hotkeys."""
        if self.prefs_window is not None and self.prefs_window.winfo_exists():
            self.prefs_window.lift()
            self.prefs_window.focus_force()
            self._render_preferences_addons()
            return

        win = tk.Toplevel(self.root)
        win.title("PyMacro — Preferences (Addons & Keybinds)")
        win.configure(bg=BG_DARK)
        win.geometry("640x480")
        win.minsize(540, 380)
        self.prefs_window = win

        container = tk.Frame(win, bg=BG_DARK, padx=14, pady=12)
        container.pack(fill="both", expand=True)

        notebook = ttk.Notebook(container)
        notebook.pack(fill="both", expand=True)

        addons_tab = tk.Frame(notebook, bg=BG_DARK, padx=8, pady=8)
        keybinds_tab = tk.Frame(notebook, bg=BG_DARK, padx=14, pady=14)
        notebook.add(addons_tab, text="Addons")
        notebook.add(keybinds_tab, text="Keybinds")

        self._prefs_list_frame = tk.Frame(addons_tab, bg=BG_DARK)
        self._prefs_list_frame.pack(fill="both", expand=True)

        keybinds_tab.columnconfigure(1, weight=1)
        self._add_label(keybinds_tab, "Record Hotkey:", 0, 0)
        self._add_entry(keybinds_tab, self.record_hotkey_var, 0, 1)
        self._add_label(keybinds_tab, "Play / Stop Hotkey:", 1, 0)
        self._add_entry(keybinds_tab, self.play_hotkey_var, 1, 1)
        self._add_label(keybinds_tab, "Screenshot Hotkey:", 2, 0)
        self._add_entry(keybinds_tab, self.screenshot_hotkey_var, 2, 1)
        self._add_label(keybinds_tab, "Timeline Shot Key:", 3, 0)
        self._add_entry(keybinds_tab, self.timeline_shot_hotkey_var, 3, 1)

        tk.Checkbutton(
            keybinds_tab,
            text="Enable Screen Match Check",
            variable=self.screen_check_enabled_var,
            bg=BG_DARK,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_DARK,
            activeforeground=FG_PRIMARY,
            font=(FONT_TEXT, 11),
            anchor="w",
            cursor=CURSOR_HAND,
        ).grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 12))

        ttk.Button(
            keybinds_tab, text="Apply Keybinds", command=self._apply_preferences_keybinds
        ).grid(row=5, column=0, columnspan=2, sticky="ew")

        bottom = tk.Frame(container, bg=BG_DARK)
        bottom.pack(fill="x", pady=(10, 0))
        ttk.Button(
            bottom,
            text="Check for Updates",
            command=lambda: threading.Thread(target=self._run_background_update_check, daemon=True).start(),
        ).pack(side="left")
        ttk.Button(bottom, text="Close", command=self._close_preferences_window).pack(side="right")

        win.protocol("WM_DELETE_WINDOW", self._close_preferences_window)
        self._render_preferences_addons()

    def _apply_preferences_keybinds(self) -> None:
        if self._sync_config_from_ui():
            self._handle_state_change(self.engine.state)
            self.append_log("Updated keybinds from Preferences.")

    def _close_preferences_window(self) -> None:
        if self.prefs_window is not None and self.prefs_window.winfo_exists():
            self.prefs_window.destroy()
        self.prefs_window = None

    def _render_preferences_addons(self) -> None:
        if not hasattr(self, "_prefs_list_frame") or not self._prefs_list_frame.winfo_exists():
            return
        for child in self._prefs_list_frame.winfo_children():
            child.destroy()

        for addon_id, meta in ADDON_CATALOG.items():
            installed = self.addon_manager.is_installed(addon_id)
            enabled = self.addon_manager.is_enabled(addon_id)

            card = tk.LabelFrame(
                self._prefs_list_frame,
                text=f" {meta['name']} (v{meta['version']}) ",
                bg=BG_DARK,
                fg=FG_PRIMARY,
                font=(FONT_TEXT, 11, "bold"),
                padx=10,
                pady=8,
                bd=1,
                relief="groove",
            )
            card.pack(fill="x", pady=(0, 8))

            tk.Label(
                card,
                text=meta["description"],
                bg=BG_DARK,
                fg=FG_MUTED,
                font=(FONT_TEXT, 10),
                wraplength=540,
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(0, 6))

            row = tk.Frame(card, bg=BG_DARK)
            row.pack(fill="x")
            status_txt = "Not Downloaded" if not installed else ("Enabled" if enabled else "Disabled")
            status_col = FG_MUTED if not installed else ("#2e9e5b" if enabled else "#e67e22")
            tk.Label(
                row, text=f"Status: {status_txt}", bg=BG_DARK, fg=status_col, font=(FONT_TEXT, 10, "bold")
            ).pack(side="left")

            if not installed:
                ttk.Button(
                    row,
                    text="Download & Install",
                    command=lambda aid=addon_id: self._download_addon_ui(aid),
                ).pack(side="right")
            else:
                ttk.Button(
                    row,
                    text="Uninstall",
                    command=lambda aid=addon_id: self._uninstall_addon_ui(aid),
                ).pack(side="right")
                toggle_lbl = "Turn Off" if enabled else "Turn On"
                ttk.Button(
                    row,
                    text=toggle_lbl,
                    command=lambda aid=addon_id, en=not enabled: self._toggle_addon_ui(aid, en),
                ).pack(side="right", padx=(0, 6))

    def _download_addon_ui(self, addon_id: str) -> None:
        self.addon_manager.download_addon(addon_id)
        self.append_log(f"Downloaded & enabled addon: {ADDON_CATALOG[addon_id]['name']}.")
        self._apply_addon_visibility()
        self._render_preferences_addons()
        self._reopen_steps_if_open()

    def _toggle_addon_ui(self, addon_id: str, enabled: bool) -> None:
        self.addon_manager.set_enabled(addon_id, enabled)
        state_str = "enabled" if enabled else "disabled"
        self.append_log(f"Addon '{ADDON_CATALOG[addon_id]['name']}' {state_str}.")
        self._apply_addon_visibility()
        self._render_preferences_addons()
        self._reopen_steps_if_open()

    def _uninstall_addon_ui(self, addon_id: str) -> None:
        self.addon_manager.uninstall_addon(addon_id)
        self.append_log(f"Uninstalled addon: {ADDON_CATALOG[addon_id]['name']}.")
        self._apply_addon_visibility()
        self._render_preferences_addons()
        self._reopen_steps_if_open()

    def _reopen_steps_if_open(self) -> None:
        if self.steps_window is not None and self.steps_window.winfo_exists():
            self._close_steps_window()
            self.open_steps_window()

    def open_steps_window(self) -> None:
        """Open or focus the Recorded Steps window (Scratch Workspace if addon active, else basic list)."""
        use_scratch = self.addon_manager.is_active("scratch_editor")
        if self.steps_window is not None and self.steps_window.winfo_exists():
            mode_matches = (self.steps_canvas is not None) == use_scratch
            if mode_matches:
                self.steps_window.lift()
                self.steps_window.focus_force()
                self._refresh_steps_list()
                return
            self._close_steps_window()

        if not use_scratch:
            self._open_basic_steps_window()
            return

        win = tk.Toplevel(self.root)
        win.title("PyMacro — Scratch Steps Workspace")
        win.configure(bg=BG_DARK)
        win.geometry("1040x640")
        win.minsize(820, 480)
        self.steps_window = win

        container = tk.Frame(win, bg=BG_DARK, padx=12, pady=10)
        container.pack(fill="both", expand=True)

        legend = tk.Frame(container, bg=BG_DARK)
        legend.pack(fill="x", pady=(0, 6))
        tk.Label(
            legend,
            text="Scratch Timeline (click block to inspect, Shift-click for range):",
            bg=BG_DARK,
            fg=FG_MUTED,
            font=(FONT_TEXT, 10),
        ).pack(side="left", padx=(0, 10))
        for cat_type, label in (
            ("move", "Motion"),
            ("click", "Click"),
            ("scroll", "Scroll"),
            ("key", "Keys"),
            ("screenshot", "Screenshot"),
        ):
            st = get_block_style(cat_type)
            tk.Label(
                legend,
                text=f" {label} ",
                bg=st["fill"],
                fg="#ffffff",
                font=(FONT_TEXT, 9, "bold"),
                padx=4,
                pady=1,
            ).pack(side="left", padx=2)

        workspace = tk.Frame(container, bg=BG_DARK)
        workspace.pack(fill="both", expand=True)

        # Left-hand Scratch Block Menu / Palette
        palette = tk.Frame(workspace, bg="#252830", width=185, padx=8, pady=8)
        palette.pack(side="left", fill="y", padx=(0, 8))
        palette.pack_propagate(False)

        tk.Label(
            palette,
            text="Block Menu",
            bg="#252830",
            fg=FG_PRIMARY,
            font=(FONT_TEXT, 11, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        tk.Label(
            palette, text="Control", bg="#252830", fg="#FFAB19", font=(FONT_TEXT, 10, "bold"), anchor="w"
        ).pack(fill="x", pady=(2, 4))

        ttk.Button(
            palette, text="+ Repeat [ ]", command=lambda: self._insert_repeat_block(2)
        ).pack(fill="x", pady=(0, 4))
        ttk.Button(
            palette, text="+ If Match Image", command=self._insert_if_image_block
        ).pack(fill="x", pady=(0, 4))
        ttk.Button(
            palette, text="+ Wait [ ]s", command=lambda: self._insert_wait_block(0.5)
        ).pack(fill="x", pady=(0, 10))

        tk.Label(
            palette, text="Sensing & Screen", bg="#252830", fg="#59C059", font=(FONT_TEXT, 10, "bold"), anchor="w"
        ).pack(fill="x", pady=(2, 4))
        ttk.Button(
            palette, text="Select Screen Region", command=self.open_screen_editor
        ).pack(fill="x", pady=(0, 4))

        canvas_frame = tk.Frame(workspace, bg="#1c1f26")
        canvas_frame.pack(side="left", fill="both", expand=True)

        canvas = tk.Canvas(
            canvas_frame,
            bg="#1c1f26",
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER_COLOR,
        )
        scroll = ttk.Scrollbar(canvas_frame, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._last_canvas_width: int = 0
        canvas.bind("<Configure>", self._on_steps_canvas_resize)
        canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        canvas.bind("<B1-Motion>", self._on_canvas_drag)
        canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        canvas.bind("<MouseWheel>", self._on_steps_mousewheel)
        canvas.bind("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
        canvas.bind("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))
        win.bind("<MouseWheel>", self._on_steps_mousewheel)
        self.steps_canvas = canvas

        # Right-hand Inspector & Screenshot Preview
        inspector = tk.Frame(workspace, bg=BG_DARK, width=250, padx=10)
        inspector.pack(side="right", fill="y")
        inspector.pack_propagate(False)

        tk.Label(
            inspector,
            text="Block Inspector",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=(FONT_TEXT, 11, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        tk.Label(
            inspector,
            textvariable=self._step_detail_var,
            bg="#22252b",
            fg=FG_PRIMARY,
            font=(FONT_MONO, 10),
            justify="left",
            anchor="nw",
            wraplength=220,
            padx=8,
            pady=8,
        ).pack(fill="x", pady=(0, 8))

        amt_box = tk.LabelFrame(
            inspector,
            text=" Repeat / Action Amount ",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            font=(FONT_TEXT, 10, "bold"),
            padx=8,
            pady=6,
            bd=1,
            relief="groove",
        )
        amt_box.pack(fill="x", pady=(0, 8))

        amt_num_row = tk.Frame(amt_box, bg=BG_DARK)
        amt_num_row.pack(fill="x", pady=(0, 4))
        num_radio = tk.Radiobutton(
            amt_num_row,
            text="Number:",
            variable=self._inspector_mode_var,
            value="finite",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_DARK,
            activeforeground=FG_PRIMARY,
            font=(FONT_TEXT, 10),
            state="disabled",
        )
        num_radio.pack(side="left")
        amt_entry = tk.Entry(
            amt_num_row,
            textvariable=self._inspector_amount_var,
            width=7,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground="#ffffff",
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER_COLOR,
            highlightcolor=FG_BLUE,
            font=(FONT_TEXT, 10),
            state="disabled",
        )
        amt_entry.pack(side="left", padx=(4, 0), ipady=2)
        amt_entry.bind("<Return>", lambda e: self._apply_inspector_amount())

        inf_radio = tk.Radiobutton(
            amt_box,
            text="Infinite (∞)",
            variable=self._inspector_mode_var,
            value="infinite",
            bg=BG_DARK,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_DARK,
            activeforeground=FG_PRIMARY,
            font=(FONT_TEXT, 10),
            state="disabled",
        )
        inf_radio.pack(anchor="w", pady=(0, 4))
        apply_btn = ttk.Button(
            amt_box, text="Apply", command=self._apply_inspector_amount, state="disabled"
        )
        apply_btn.pack(fill="x")
        self._inspector_amount_widgets = [num_radio, amt_entry, inf_radio, apply_btn]
        self._inspector_inf_radio = inf_radio
        self._inspector_amount_entry = amt_entry

        tk.Label(
            inspector,
            text="Screenshot Preview",
            bg=BG_DARK,
            fg=FG_MUTED,
            font=(FONT_TEXT, 10),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        preview_canvas = tk.Canvas(
            inspector,
            width=230,
            height=160,
            bg=BG_LOG,
            highlightthickness=1,
            highlightbackground=BORDER_COLOR,
        )
        preview_canvas.pack(fill="x")
        self._step_preview_canvas = preview_canvas

        ttk.Button(
            inspector,
            text="+ Timeline Shot (F7)",
            command=self.capture_timeline_screenshot,
        ).pack(fill="x", pady=(10, 0))

        file_actions = tk.Frame(container, bg=BG_DARK)
        file_actions.pack(fill="x", pady=(8, 0))
        btn_state = "normal" if self.engine.state == "IDLE" else "disabled"
        self._steps_file_buttons = []
        for label, cmd in (
            ("Save", self.save_macro),
            ("Load", self.load_macro),
            ("Import", self.import_macro),
            ("Export", self.export_macro),
            ("Delete Selected", self._delete_selected_steps),
        ):
            btn = ttk.Button(file_actions, text=label, command=cmd, state=btn_state)
            btn.pack(side="left", padx=(0, 6))
            self._steps_file_buttons.append(btn)

        ttk.Button(file_actions, text="Close", command=self._close_steps_window).pack(side="right")
        ttk.Button(file_actions, text="Refresh", command=self._refresh_steps_list).pack(
            side="right", padx=(0, 6)
        )

        win.bind("<Delete>", self._on_steps_delete_key)
        win.bind("<BackSpace>", self._on_steps_delete_key)
        win.protocol("WM_DELETE_WINDOW", self._close_steps_window)
        self._refresh_steps_list()

    def _open_basic_steps_window(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("PyMacro — Recorded Steps")
        win.configure(bg=BG_DARK)
        win.geometry("620x480")
        win.minsize(480, 340)
        self.steps_window = win
        self.steps_canvas = None

        container = tk.Frame(win, bg=BG_DARK, padx=12, pady=10)
        container.pack(fill="both", expand=True)

        tk.Label(
            container,
            text="Basic Steps List (enable 'Scratch Steps Workspace' in Preferences → Addons for blocks)",
            bg=BG_DARK,
            fg=FG_MUTED,
            font=(FONT_TEXT, 10),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        list_frame = tk.Frame(container, bg=BG_LOG)
        list_frame.pack(fill="both", expand=True)
        listbox = tk.Listbox(
            list_frame,
            bg=BG_LOG,
            fg="#d4d4d4",
            selectbackground="#2f6fb3",
            selectforeground="#ffffff",
            font=(FONT_MONO, 11),
            bd=0,
            highlightthickness=0,
            selectmode="extended",
        )
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=listbox.yview)
        listbox.configure(yscrollcommand=scroll.set)
        listbox.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.steps_listbox = listbox

        file_actions = tk.Frame(container, bg=BG_DARK)
        file_actions.pack(fill="x", pady=(8, 0))
        btn_state = "normal" if self.engine.state == "IDLE" else "disabled"
        self._steps_file_buttons = []
        for label, cmd in (
            ("Save", self.save_macro),
            ("Load", self.load_macro),
            ("Import", self.import_macro),
            ("Export", self.export_macro),
            ("Delete Selected", self._delete_basic_selected_steps),
        ):
            btn = ttk.Button(file_actions, text=label, command=cmd, state=btn_state)
            btn.pack(side="left", padx=(0, 6))
            self._steps_file_buttons.append(btn)

        ttk.Button(file_actions, text="Close", command=self._close_steps_window).pack(side="right")
        ttk.Button(file_actions, text="Refresh", command=self._refresh_steps_list).pack(side="right", padx=(0, 6))
        win.protocol("WM_DELETE_WINDOW", self._close_steps_window)
        self._refresh_steps_list()

    def _delete_basic_selected_steps(self) -> None:
        if self.steps_listbox is None or not self.steps_listbox.winfo_exists():
            return
        sel = set(self.steps_listbox.curselection())
        if sel and self.engine.delete_events(sel):
            self._refresh_steps_list()

    def _close_steps_window(self) -> None:
        if self.steps_window is not None and self.steps_window.winfo_exists():
            self.steps_window.destroy()
        self.steps_window = None
        self.steps_canvas = None
        self.steps_listbox = None
        self._step_preview_canvas = None
        self._step_preview_photo = None
        self._steps_file_buttons = []

    def _on_steps_mousewheel(self, event: tk.Event) -> None:
        if self.steps_canvas is None or not self.steps_canvas.winfo_exists():
            return
        units = compute_scroll_units(int(getattr(event, "delta", 0)))
        if units != 0:
            self.steps_canvas.yview_scroll(units, "units")

    def _on_steps_canvas_resize(self, event: tk.Event) -> None:
        if abs(event.width - self._last_canvas_width) >= 12:
            self._last_canvas_width = event.width
            self._refresh_steps_list()

    def _refresh_steps_list(self) -> None:
        if self.steps_listbox is not None and self.steps_listbox.winfo_exists():
            self.steps_listbox.delete(0, "end")
            if self.engine.events:
                summaries = [
                    format_event_summary(idx, ev) for idx, ev in enumerate(self.engine.events, start=1)
                ]
                self.steps_listbox.insert("end", *summaries)
            return
        if self.steps_canvas is None or not self.steps_canvas.winfo_exists():
            return
        canvas = self.steps_canvas
        canvas.delete("all")

        events = self.engine.events
        if not events:
            canvas.create_text(
                280, 140,
                text="No steps recorded yet.\nPress Record (F9) to capture actions\nor F7 to insert a Timeline Screenshot.",
                fill=FG_MUTED,
                font=(FONT_TEXT, 11),
                justify="center",
            )
            canvas.configure(scrollregion=(0, 0, 560, 300))
            return

        loop_enabled = bool(self.step_loop_enabled_var.get())
        try:
            loop_start = int(self.step_loop_start_var.get() or "1")
            loop_end = int(self.step_loop_end_var.get() or "1")
            loop_times = int(self.step_loop_count_var.get() or "0")
        except ValueError:
            loop_enabled = False
            loop_start, loop_end, loop_times = 1, 1, 0

        y = 14
        block_h = 34
        gap = 5
        block_w = max(420, canvas.winfo_width() - 40)
        self._block_y_bounds = []
        self._block_x_bounds = []
        self._drop_line_id = None
        self._marquee_rect_id = None
        blocks = build_editor_blocks(events)
        self._editor_blocks = blocks

        indent_level = 0
        for b_idx, blk in enumerate(blocks):
            indices = blk["indices"]
            first_ev_idx = indices[0]
            last_ev_idx = indices[-1]
            step_num = first_ev_idx + 1
            end_step_num = last_ev_idx + 1
            blk_type = blk["type"]

            if blk_type in ("repeat_end", "if_end"):
                indent_level = max(0, indent_level - 1)

            in_loop = loop_enabled and (loop_start <= step_num <= loop_end)

            if in_loop and step_num == loop_start:
                hdr_txt = "repeat ∞" if loop_times == 0 else f"repeat {loop_times} times"
                canvas.create_rectangle(
                    14, y, 14 + block_w + 18, y + 24,
                    fill="#FFAB19", outline="#CF8B17", width=2,
                )
                canvas.create_text(
                    26, y + 12, text=hdr_txt, anchor="w",
                    fill="#ffffff", font=(FONT_TEXT, 10, "bold"),
                )
                y += 26

            x_left = 18 + (indent_level * 22) + (16 if in_loop else 0)
            if in_loop:
                canvas.create_rectangle(
                    14, y - 2, 26, y + block_h + gap,
                    fill="#FFAB19", outline="#CF8B17", width=1,
                )
            for lvl in range(indent_level):
                bar_x = 18 + (lvl * 22)
                canvas.create_rectangle(
                    bar_x, y - 2, bar_x + 8, y + block_h + gap,
                    fill="#FFAB19", outline="#CF8B17", width=1,
                )

            style = get_block_style(blk_type)
            is_selected = any(i in self._selected_step_indices for i in indices)
            outline_col = "#ffffff" if is_selected else style["outline"]
            outline_w = 3 if is_selected else 1

            draw_w = max(280, block_w - (indent_level * 22))
            tag = f"step_{b_idx}"
            canvas.create_rectangle(
                x_left, y, x_left + draw_w, y + block_h,
                fill=style["fill"], outline=outline_col, width=outline_w, tags=(tag,),
            )
            canvas.create_rectangle(
                x_left + 16, y - 3, x_left + 44, y + 3,
                fill=style["fill"], outline=outline_col, width=1, tags=(tag,),
            )

            canvas.create_text(
                x_left + 12, y + block_h // 2,
                text=blk["summary"],
                anchor="w",
                fill="#ffffff",
                font=(FONT_MONO, 10, "bold"),
                tags=(tag,),
            )
            self._block_y_bounds.append((b_idx, float(y), float(y + block_h)))
            self._block_x_bounds.append((b_idx, float(x_left), float(x_left + draw_w)))

            y += block_h + gap

            if blk_type in ("repeat_start", "if_image"):
                indent_level += 1

            if in_loop and end_step_num >= loop_end and step_num <= loop_end:
                canvas.create_rectangle(
                    14, y - 2, 14 + block_w + 18, y + 14,
                    fill="#FFAB19", outline="#CF8B17", width=2,
                )
                y += 20

        canvas.configure(scrollregion=(0, 0, block_w + 60, y + 20))

    def _target_index_for_canvas_y(self, cy: float) -> int:
        if not self._block_y_bounds:
            return 0
        for b_idx, y1, y2 in self._block_y_bounds:
            mid = (y1 + y2) / 2.0
            if cy < mid:
                return b_idx
        return self._block_y_bounds[-1][0]

    def _block_index_at_point(self, cx: float, cy: float) -> Optional[int]:
        for idx_pos, (b_idx, y1, y2) in enumerate(self._block_y_bounds):
            if y1 <= cy <= y2:
                _, x1, x2 = self._block_x_bounds[idx_pos]
                if x1 <= cx <= x2:
                    return b_idx
        return None

    def _on_canvas_press(self, event: tk.Event) -> None:
        if self.steps_canvas is None:
            return
        cx = self.steps_canvas.canvasx(event.x)
        cy = self.steps_canvas.canvasy(event.y)
        shift_held = bool(event.state & 0x0001)
        hit = self._block_index_at_point(cx, cy)

        if hit is None or shift_held:
            self._block_drag_idx = None
            self._marquee_start = (cx, cy)
            if not shift_held:
                self._selected_step_indices.clear()
        else:
            self._marquee_start = None
            self._on_block_press(event, hit)

    def _on_canvas_drag(self, event: tk.Event) -> None:
        if self.steps_canvas is None:
            return
        if self._marquee_start is not None:
            cx = self.steps_canvas.canvasx(event.x)
            cy = self.steps_canvas.canvasy(event.y)
            x0, y0 = self._marquee_start
            if self._marquee_rect_id is not None:
                self.steps_canvas.delete(self._marquee_rect_id)
            self._marquee_rect_id = self.steps_canvas.create_rectangle(
                x0, y0, cx, cy, outline=FG_BLUE, width=2, dash=(4, 2)
            )
            return
        self._on_block_drag(event)

    def _on_canvas_release(self, event: tk.Event) -> None:
        if self.steps_canvas is None:
            return
        if self._marquee_start is not None:
            cx = self.steps_canvas.canvasx(event.x)
            cy = self.steps_canvas.canvasy(event.y)
            _, y0 = self._marquee_start
            self._marquee_start = None
            if self._marquee_rect_id is not None:
                self.steps_canvas.delete(self._marquee_rect_id)
                self._marquee_rect_id = None

            lo_y, hi_y = min(y0, cy), max(y0, cy)
            shift_held = bool(event.state & 0x0001)
            if abs(hi_y - lo_y) < 4 and shift_held and self._last_clicked_step is not None:
                hit = self._block_index_at_point(cx, cy)
                if hit is not None and hit < len(self._editor_blocks):
                    blk = self._editor_blocks[hit]
                    lo = min(self._last_clicked_step, min(blk["indices"]))
                    hi = max(self._last_clicked_step, max(blk["indices"]))
                    self._selected_step_indices = set(range(lo, hi + 1))
            else:
                selected: set[int] = set(self._selected_step_indices) if shift_held else set()
                for b_idx, y1, y2 in self._block_y_bounds:
                    if y2 >= lo_y and y1 <= hi_y and b_idx < len(self._editor_blocks):
                        selected.update(self._editor_blocks[b_idx]["indices"])
                self._selected_step_indices = selected
            self._refresh_steps_list()
            return
        self._on_block_release(event)

    def _on_block_press(self, event: tk.Event, b_idx: int) -> None:
        self._block_drag_idx = b_idx
        self._block_drag_start_y = event.y
        self._block_drag_moved = False

    def _on_block_drag(self, event: tk.Event) -> None:
        if self._block_drag_idx is None or self.steps_canvas is None:
            return
        if abs(event.y - self._block_drag_start_y) < 6 and not self._block_drag_moved:
            return
        self._block_drag_moved = True
        cy = self.steps_canvas.canvasy(event.y)
        target_b_idx = self._target_index_for_canvas_y(cy)
        if 0 <= target_b_idx < len(self._block_y_bounds):
            _, y1, y2 = self._block_y_bounds[target_b_idx]
            line_y = y1 - 2 if cy < (y1 + y2) / 2.0 else y2 + 2
            w = max(460, self.steps_canvas.winfo_width() - 40)
            if self._drop_line_id is not None:
                self.steps_canvas.delete(self._drop_line_id)
            self._drop_line_id = self.steps_canvas.create_line(
                14, line_y, w, line_y, fill="#ffffff", width=3
            )

    def _on_block_release(self, event: tk.Event) -> None:
        b_idx = self._block_drag_idx
        moved = self._block_drag_moved
        self._block_drag_idx = None
        self._block_drag_moved = False
        if self.steps_canvas is not None and self._drop_line_id is not None:
            self.steps_canvas.delete(self._drop_line_id)
            self._drop_line_id = None
        if b_idx is None or b_idx >= len(self._editor_blocks):
            return

        blk = self._editor_blocks[b_idx]
        if moved and self.steps_canvas is not None:
            cy = self.steps_canvas.canvasy(event.y)
            to_b_idx = self._target_index_for_canvas_y(cy)
            if 0 <= to_b_idx < len(self._editor_blocks):
                target_blk = self._editor_blocks[to_b_idx]
                to_ev = (
                    target_blk["indices"][-1]
                    if target_blk["indices"][0] > blk["indices"][0]
                    else target_blk["indices"][0]
                )
                drag_indices = (
                    set(self._selected_step_indices)
                    if any(i in self._selected_step_indices for i in blk["indices"])
                    else set(blk["indices"])
                )
                new_indices = self.engine.move_events(drag_indices, to_ev)
                if new_indices:
                    self._selected_step_indices = set(new_indices)
                    self._last_clicked_step = new_indices[0]
                    self._inspect_step(new_indices[0])
                    self._refresh_steps_list()
            return

        shift_held = bool(event.state & 0x0001)
        if shift_held and self._last_clicked_step is not None:
            lo = min(self._last_clicked_step, min(blk["indices"]))
            hi = max(self._last_clicked_step, max(blk["indices"]))
            self._selected_step_indices = set(range(lo, hi + 1))
        else:
            self._selected_step_indices = set(blk["indices"])
            self._last_clicked_step = blk["indices"][0]

        self._inspect_step(blk["indices"][0], summary_override=blk["summary"])
        self._refresh_steps_list()

    def _on_steps_delete_key(self, event: tk.Event) -> None:
        """Delete selected blocks only when not typing inside a text box."""
        widget = getattr(event, "widget", None)
        if widget is not None and isinstance(widget, tk.Misc):
            try:
                if widget.winfo_class() in ("Entry", "TEntry", "Text"):
                    return
            except tk.TclError:
                pass
        if self.steps_window is not None and self.steps_window.winfo_exists():
            focus_w = self.steps_window.focus_get()
            if focus_w is not None and focus_w.winfo_class() in ("Entry", "TEntry", "Text"):
                return
        self._delete_selected_steps()

    def _delete_selected_steps(self) -> None:
        if not self._selected_step_indices:
            return
        if self.engine.state != "IDLE":
            return
        removed = self.engine.delete_events(self._selected_step_indices)
        if removed:
            self._selected_step_indices.clear()
            self._last_clicked_step = None
            self._step_detail_var.set("Click any block to inspect.\nDrag a block to reorder it.")
            self._refresh_steps_list()

    def _inspect_step(self, idx: int, summary_override: Optional[str] = None) -> None:
        if idx < 0 or idx >= len(self.engine.events):
            return
        ev = self.engine.events[idx]
        style = get_block_style(ev.get("type", ""))
        self._step_detail_var.set(
            f"Step #{idx + 1} ({style['category']})\n"
            f"Time: {ev.get('t', 0.0):.2f}s\n"
            f"{summary_override or format_event_summary(idx + 1, ev)}"
        )
        ev_type = ev.get("type", "")
        if ev_type == "repeat_start":
            cnt = int(ev.get("count", 2))
            if cnt == 0:
                self._inspector_mode_var.set("infinite")
            else:
                self._inspector_mode_var.set("finite")
                self._inspector_amount_var.set(str(cnt))
            for w in self._inspector_amount_widgets:
                w.configure(state="normal")
        elif ev_type == "wait":
            self._inspector_mode_var.set("finite")
            self._inspector_amount_var.set(f"{float(ev.get('duration', 0.5)):g}")
            for w in self._inspector_amount_widgets:
                w.configure(state="normal")
            if self._inspector_inf_radio is not None:
                self._inspector_inf_radio.configure(state="disabled")
        else:
            for w in self._inspector_amount_widgets:
                w.configure(state="disabled")
        if self._step_preview_canvas is None or not self._step_preview_canvas.winfo_exists():
            return
        self._step_preview_canvas.delete("all")
        self._step_preview_photo = None
        if ev.get("type") in ("screenshot", "if_image"):
            raw_path = str(ev.get("image_path", "")).strip()
            img_path = Path(raw_path) if raw_path else None
            if img_path is not None and img_path.is_file():
                with Image.open(img_path) as img:
                    scale = min(226 / img.width, 156 / img.height, 1.0)
                    resized = img.resize(
                        (max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                        Image.Resampling.BILINEAR,
                    )
                    self._step_preview_photo = ImageTk.PhotoImage(resized)
                self._step_preview_canvas.create_image(115, 80, image=self._step_preview_photo)
                return
        self._step_preview_canvas.create_text(
            115, 80, text="No screenshot\nfor this block", fill=FG_MUTED, font=(FONT_TEXT, 10), justify="center"
        )

    def _apply_selected_steps_to_loop(self) -> None:
        if not self._selected_step_indices:
            messagebox.showinfo("Loop Selected Steps", "Click a block (or Shift-click a range) in the Scratch workspace first.")
            return
        try:
            loop_count = resolve_step_loop_count(
                self.step_loop_mode_var.get(), self.step_loop_finite_var.get()
            )
        except ValueError as exc:
            messagebox.showerror("Invalid Loop Count", str(exc))
            return

        start_step = min(self._selected_step_indices) + 1
        end_step = max(self._selected_step_indices) + 1
        self.step_loop_start_var.set(str(start_step))
        self.step_loop_end_var.set(str(end_step))
        self.step_loop_count_var.set(str(loop_count))
        self.step_loop_enabled_var.set(True)
        mode_desc = "infinite" if loop_count == 0 else f"{loop_count} time(s)"
        self.append_log(f"Step loop set to steps #{start_step}..#{end_step} ({mode_desc}).")
        self._refresh_steps_list()

    def _palette_insert_index(self) -> int:
        if self._selected_step_indices:
            return max(self._selected_step_indices) + 1
        return len(self.engine.events)

    def _insert_repeat_block_finite(self) -> None:
        try:
            cnt = resolve_step_loop_count("finite", self.step_loop_finite_var.get())
        except ValueError:
            cnt = 2
        self._insert_repeat_block(count=cnt)

    def _insert_repeat_block(self, count: int = 0) -> None:
        if self.engine.state != "IDLE":
            return
        idx = self._palette_insert_index()
        self.engine.insert_events(
            idx,
            [
                {"type": "repeat_start", "t": 0.0, "count": int(count)},
                {"type": "repeat_end", "t": 0.01},
            ],
        )
        self._selected_step_indices = {idx}
        self._inspect_step(idx)
        self._refresh_steps_list()

    def _insert_if_image_block(self) -> None:
        if self.engine.state != "IDLE":
            return
        sc = self.engine.config.screen_check
        idx = self._palette_insert_index()
        try:
            thresh = float(self.screen_check_threshold_var.get().strip() or "95") / 100.0
        except ValueError:
            thresh = sc.threshold
        self.engine.insert_events(
            idx,
            [
                {
                    "type": "if_image",
                    "t": 0.0,
                    "image_path": sc.reference_image,
                    "region": list(sc.region) if sc.region is not None else None,
                    "threshold": thresh,
                },
                {"type": "if_end", "t": 0.01},
            ],
        )
        self._selected_step_indices = {idx}
        self._inspect_step(idx)
        self._refresh_steps_list()

    def _insert_wait_block(self, duration: float = 0.5) -> None:
        if self.engine.state != "IDLE":
            return
        idx = self._palette_insert_index()
        self.engine.insert_events(idx, [{"type": "wait", "t": 0.0, "duration": float(duration)}])
        self._selected_step_indices = {idx}
        self._inspect_step(idx)
        self._refresh_steps_list()

    def _apply_inspector_amount(self) -> None:
        if not self._selected_step_indices:
            messagebox.showinfo("Repeat / Action Amount", "Select a Repeat [ ] or Wait [ ]s block first.")
            return
        target_idx = min(self._selected_step_indices)
        value = "infinite" if self._inspector_mode_var.get() == "infinite" else self._inspector_amount_var.get()
        try:
            ok = self.engine.set_block_number_slot(target_idx, value)
        except ValueError as exc:
            messagebox.showerror("Invalid Amount", str(exc))
            return
        if not ok:
            messagebox.showinfo("Repeat / Action Amount", "Selected block does not use a repeat/action amount.")
            return
        self._inspect_step(target_idx)
        self._refresh_steps_list()

    def toggle_record(self) -> None:
        if self.engine.state == "RECORDING":
            self.engine.stop_recording()
        elif self.engine.state == "IDLE":
            if self._sync_config_from_ui():
                self.engine.start_recording()

    def toggle_play(self) -> None:
        if self.engine.state == "PLAYING":
            self.engine.stop_playback()
        elif self.engine.state == "IDLE":
            if self._sync_config_from_ui():
                self.engine.start_playback()

    def clear_macro(self) -> None:
        if self.engine.state != "IDLE":
            return
        self.engine.clear_events()
        self._current_macro_path = None
        self.open_file_var.set("(Unsaved)")
        self._refresh_steps_list()
        self.loop_var.set(f"0 / {self.repeat_count_var.get().strip() or '1'}")
        self.elapsed_var.set("0h 0m 0s")

    def save_macro(self) -> None:
        if not self.engine.events:
            messagebox.showinfo("Save Macro", "No recorded events to save.")
            return
        self._sync_config_from_ui()
        if self.addon_manager.is_active("ui_overhaul") and self._current_macro_path is not None:
            self.engine.save_macro(self._current_macro_path)
            self.open_file_var.set(self._current_macro_path.name)
            return
        default_name = (self.macro_name_var.get().strip() or "macro") + ".json"
        path = filedialog.asksaveasfilename(
            title="Save Macro",
            defaultextension=".json",
            initialfile=default_name,
            filetypes=[("JSON Macro Files", "*.json"), ("All Files", "*.*")],
        )
        if path:
            self._current_macro_path = Path(path)
            self.open_file_var.set(self._current_macro_path.name)
            self.engine.save_macro(path)

    def load_macro(self) -> None:
        if self.engine.state != "IDLE":
            return
        path = filedialog.askopenfilename(
            title="Load Macro",
            filetypes=[("JSON Macro Files", "*.json"), ("All Files", "*.*")],
        )
        if path:
            try:
                self.engine.load_macro(path)
                self._current_macro_path = Path(path)
                self.open_file_var.set(self._current_macro_path.name)
                self._sync_ui_from_config(macro_name=self._current_macro_path.stem)
                self._refresh_steps_list()
            except Exception as exc:
                messagebox.showerror("Load Error", f"Failed to load macro:\n{exc}")

    def _sync_ui_from_config(self, macro_name: Optional[str] = None) -> None:
        cfg = self.engine.config
        if macro_name:
            self.macro_name_var.set(macro_name)
        self.speed_var.set(str(cfg.playback_speed))
        self.repeat_count_var.set(str(cfg.repeat_count))
        self.sample_ms_var.set(str(cfg.move_sample_ms))
        self.record_moves_var.set(cfg.record_moves)
        self.record_hotkey_var.set(cfg.record_hotkey)
        self.play_hotkey_var.set(cfg.play_hotkey)
        self.screenshot_hotkey_var.set(cfg.screenshot_hotkey)
        self.timeline_shot_hotkey_var.set(cfg.timeline_shot_hotkey)
        sl = cfg.step_loop
        self.step_loop_enabled_var.set(sl.enabled)
        self.step_loop_start_var.set(str(sl.start_step))
        self.step_loop_end_var.set(str(sl.end_step))
        self.step_loop_count_var.set(str(sl.loop_count))
        if sl.loop_count == 0:
            self.step_loop_mode_var.set("infinite")
        else:
            self.step_loop_mode_var.set("finite")
            self.step_loop_finite_var.set(str(sl.loop_count))
        sc = cfg.screen_check
        self.screen_check_enabled_var.set(sc.enabled)
        self.screen_check_threshold_var.set(f"{sc.threshold * 100:.0f}")
        self.screen_check_restart_var.set(str(sc.restart_step))
        self._update_region_label()
        self.screen_check_recovery_var.set(f"{len(sc.recovery_events)} recovery action(s)")

    def export_macro(self) -> None:
        if not self.engine.events:
            messagebox.showinfo("Export Macro", "No recorded events to export.")
            return
        if not self._sync_config_from_ui():
            return
        name = self.macro_name_var.get().strip() or "macro"
        path = filedialog.asksaveasfilename(
            title="Export Macro",
            defaultextension=".pymacro.json",
            initialfile=f"{name}.pymacro.json",
            filetypes=[("PyMacro Bundle", "*.pymacro.json"), ("JSON Files", "*.json"), ("All Files", "*.*")],
        )
        if path:
            try:
                self.engine.export_macro(path, macro_name=name)
            except Exception as exc:
                messagebox.showerror("Export Error", f"Failed to export macro:\n{exc}")

    def import_macro(self) -> None:
        if self.engine.state != "IDLE":
            return
        path = filedialog.askopenfilename(
            title="Import Macro",
            filetypes=[("PyMacro Files", "*.pymacro.json *.tdsmacro.json *.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        append = False
        if self.engine.events:
            choice = messagebox.askyesnocancel(
                "Import Macro",
                "Append imported steps to the current macro?\n\n"
                "Yes = Append after current steps\n"
                "No = Replace current macro",
            )
            if choice is None:
                return
            append = bool(choice)
        try:
            meta = self.engine.import_macro(path, append=append)
            if not append:
                self._sync_ui_from_config(macro_name=meta.get("name"))
            self._refresh_steps_list()
        except Exception as exc:
            messagebox.showerror("Import Error", f"Failed to import macro:\n{exc}")

    def _handle_hotkey_action(self, action: str) -> None:
        # Keep config synced so updated hotkeys work immediately
        self.engine.config.record_hotkey = self.record_hotkey_var.get().strip().lower() or "f9"
        self.engine.config.play_hotkey = self.play_hotkey_var.get().strip().lower() or "f10"
        self.engine.config.screenshot_hotkey = self.screenshot_hotkey_var.get().strip().lower() or "f8"
        self.engine.config.timeline_shot_hotkey = self.timeline_shot_hotkey_var.get().strip().lower() or "f7"
        if action == "toggle_record":
            self.toggle_record()
        elif action == "toggle_play":
            self.toggle_play()
        elif action == "screenshot":
            if self.addon_manager.is_active("screenshot_tools"):
                self.capture_screenshot()
        elif action == "timeline_screenshot":
            if self.addon_manager.is_active("screenshot_tools"):
                self.capture_timeline_screenshot()

    def capture_timeline_screenshot(self) -> None:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        img_dir = Path(__file__).resolve().parent.parent / "MacroImages"
        save_path = img_dir / f"timeline_{stamp}.png"
        try:
            self.engine.record_timeline_screenshot(save_path)
            self._refresh_steps_list()
        except Exception as exc:
            messagebox.showerror("Timeline Screenshot Error", f"Failed to capture timeline screenshot:\n{exc}")

    def capture_screenshot(self) -> None:
        name = (self.macro_name_var.get().strip() or "screen_check").replace(" ", "_")
        img_dir = Path(__file__).resolve().parent.parent / "MacroImages"
        save_path = img_dir / f"{name}_ref.png"
        try:
            self.engine.capture_reference_screenshot(save_path)
            self._render_editor_screenshot()
        except Exception as exc:
            messagebox.showerror("Screenshot Error", f"Failed to capture screen:\n{exc}")

    def _update_region_label(self) -> None:
        reg = self.engine.config.screen_check.region
        if reg is None:
            self.screen_check_region_var.set("Full Screen")
        else:
            self.screen_check_region_var.set(f"({reg[0]}, {reg[1]}) → ({reg[2]}, {reg[3]})")

    def open_screen_editor(self) -> None:
        """Open or focus the Screen Match Editor to select the screen region and recovery actions."""
        if self.screen_editor_window is not None and self.screen_editor_window.winfo_exists():
            self.screen_editor_window.lift()
            self.screen_editor_window.focus_force()
            self._render_editor_screenshot()
            return

        win = tk.Toplevel(self.root)
        win.title("PyMacro — Screen Match Editor")
        win.configure(bg=BG_DARK)
        win.geometry("860x660")
        win.minsize(720, 540)
        self.screen_editor_window = win

        container = tk.Frame(win, bg=BG_DARK, padx=12, pady=10)
        container.pack(fill="both", expand=True)

        top_bar = tk.Frame(container, bg=BG_DARK)
        top_bar.pack(fill="x", pady=(0, 8))

        ttk.Button(top_bar, text="Take Screenshot", command=self.capture_screenshot).pack(side="left", padx=(0, 6))
        ttk.Button(top_bar, text="Clear Region", command=self._clear_screen_region).pack(side="left", padx=(0, 12))

        tk.Checkbutton(
            top_bar,
            text="Enabled",
            variable=self.screen_check_enabled_var,
            bg=BG_DARK,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_DARK,
            activeforeground=FG_PRIMARY,
            font=(FONT_TEXT, 10),
        ).pack(side="left", padx=(0, 10))

        tk.Label(top_bar, text="Match %:", bg=BG_DARK, fg=FG_PRIMARY, font=(FONT_TEXT, 10)).pack(side="left")
        self._add_inline_entry(top_bar, self.screen_check_threshold_var, width=5)

        tk.Label(top_bar, text="Restart Step:", bg=BG_DARK, fg=FG_PRIMARY, font=(FONT_TEXT, 10)).pack(side="left", padx=(10, 4))
        self._add_inline_entry(top_bar, self.screen_check_restart_var, width=5)

        tk.Label(
            top_bar,
            textvariable=self.screen_check_region_var,
            bg=BG_DARK,
            fg=FG_BLUE,
            font=(FONT_MONO, 10),
        ).pack(side="right")

        canvas = tk.Canvas(container, bg=BG_LOG, highlightthickness=1, highlightbackground=BORDER_COLOR, cursor="crosshair")
        canvas.pack(fill="both", expand=True)
        canvas.bind("<ButtonPress-1>", self._on_editor_drag_start)
        canvas.bind("<B1-Motion>", self._on_editor_drag_move)
        canvas.bind("<ButtonRelease-1>", self._on_editor_drag_end)
        self._editor_canvas = canvas

        bottom = tk.Frame(container, bg=BG_DARK)
        bottom.pack(fill="x", pady=(8, 0))
        ttk.Button(bottom, text="Load Recovery Macro", command=self._load_recovery_macro).pack(side="left", padx=(0, 6))
        ttk.Button(bottom, text="Use Current Macro", command=self._use_current_as_recovery).pack(side="left", padx=(0, 10))
        tk.Label(
            bottom,
            textvariable=self.screen_check_recovery_var,
            bg=BG_DARK,
            fg=FG_MUTED,
            font=(FONT_TEXT, 10),
        ).pack(side="left")
        ttk.Button(bottom, text="Close", command=self._close_screen_editor).pack(side="right")

        win.protocol("WM_DELETE_WINDOW", self._close_screen_editor)
        self._render_editor_screenshot()

    def _close_screen_editor(self) -> None:
        if self.screen_editor_window is not None and self.screen_editor_window.winfo_exists():
            self.screen_editor_window.destroy()
        self.screen_editor_window = None
        self._editor_canvas = None
        self._editor_photo = None

    def _clear_screen_region(self) -> None:
        self.engine.config.screen_check.region = None
        self._update_region_label()
        self._render_editor_screenshot()

    def _render_editor_screenshot(self) -> None:
        if self._editor_canvas is None or not self._editor_canvas.winfo_exists():
            return
        canvas = self._editor_canvas
        canvas.delete("all")
        ref_path = self.engine.config.screen_check.reference_image
        if not ref_path or not Path(ref_path).exists():
            canvas.create_text(
                400, 220,
                text="No reference screenshot yet.\nPress Take Screenshot or your Screenshot Hotkey (F8).",
                fill=FG_MUTED,
                font=(FONT_TEXT, 12),
                justify="center",
            )
            return

        with Image.open(ref_path) as img:
            max_w, max_h = 820, 500
            scale = min(max_w / img.width, max_h / img.height, 1.0)
            self._editor_scale = scale
            disp_w = max(1, int(img.width * scale))
            disp_h = max(1, int(img.height * scale))
            resized = img.resize((disp_w, disp_h), Image.Resampling.BILINEAR)
            self._editor_photo = ImageTk.PhotoImage(resized)

        canvas.create_image(0, 0, anchor="nw", image=self._editor_photo)
        reg = self.engine.config.screen_check.region
        if reg is not None:
            s = self._editor_scale
            self._drag_rect_id = canvas.create_rectangle(
                reg[0] * s, reg[1] * s, reg[2] * s, reg[3] * s,
                outline="#2e9e5b", width=2,
            )

    def _on_editor_drag_start(self, event: tk.Event) -> None:
        if self._editor_canvas is None:
            return
        self._drag_start = (event.x, event.y)
        if self._drag_rect_id is not None:
            self._editor_canvas.delete(self._drag_rect_id)
        self._drag_rect_id = self._editor_canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline=FG_BLUE, width=2
        )

    def _on_editor_drag_move(self, event: tk.Event) -> None:
        if self._editor_canvas is None or self._drag_start is None or self._drag_rect_id is None:
            return
        self._editor_canvas.coords(
            self._drag_rect_id, self._drag_start[0], self._drag_start[1], event.x, event.y
        )

    def _on_editor_drag_end(self, event: tk.Event) -> None:
        if self._drag_start is None or self._editor_scale <= 0:
            return
        x1, y1 = self._drag_start
        x2, y2 = event.x, event.y
        self._drag_start = None
        if abs(x2 - x1) < 5 or abs(y2 - y1) < 5:
            return
        s = self._editor_scale
        rx1, ry1 = int(min(x1, x2) / s), int(min(y1, y2) / s)
        rx2, ry2 = int(max(x1, x2) / s), int(max(y1, y2) / s)
        self.engine.config.screen_check.region = (rx1, ry1, rx2, ry2)
        self._update_region_label()
        self._render_editor_screenshot()
        self.append_log(f"Screen check region set to ({rx1}, {ry1}) -> ({rx2}, {ry2}).")

    def _load_recovery_macro(self) -> None:
        path = filedialog.askopenfilename(
            title="Select Recovery Macro",
            filetypes=[("PyMacro Files", "*.pymacro.json *.tdsmacro.json *.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            events = payload.get("events", [])
            if not isinstance(events, list):
                raise ValueError("Invalid macro file.")
            self.engine.config.screen_check.recovery_events = events
            self.screen_check_recovery_var.set(f"{len(events)} recovery action(s)")
            self.append_log(f"Loaded {len(events)} recovery action(s) from {Path(path).name}.")
        except Exception as exc:
            messagebox.showerror("Recovery Load Error", f"Failed to load recovery macro:\n{exc}")

    def _use_current_as_recovery(self) -> None:
        if not self.engine.events:
            messagebox.showinfo("Use Current Macro", "Record or load a macro first to use as recovery actions.")
            return
        self.engine.config.screen_check.recovery_events = list(self.engine.events)
        count = len(self.engine.config.screen_check.recovery_events)
        self.screen_check_recovery_var.set(f"{count} recovery action(s)")
        self.append_log(f"Set {count} current action(s) as screen-mismatch recovery.")

    def _handle_state_change(self, state: str) -> None:
        self.status_badge.configure(text=state, bg=BADGE_COLORS.get(state, "#666666"))
        rec_hk = (self.record_hotkey_var.get().strip() or "F9").upper()
        play_hk = (self.play_hotkey_var.get().strip() or "F10").upper()

        if state == "RECORDING":
            self.record_btn.configure(text=f"Stop Recording ({rec_hk})")
            self.play_btn.configure(state="disabled")
            self.save_btn.configure(state="disabled")
            self.load_btn.configure(state="disabled")
            self.export_btn.configure(state="disabled")
            self.import_btn.configure(state="disabled")
            self.clear_btn.configure(state="disabled")
        elif state == "PLAYING":
            self.play_btn.configure(text=f"Stop Playback ({play_hk})")
            self.record_btn.configure(state="disabled")
            self.save_btn.configure(state="disabled")
            self.load_btn.configure(state="disabled")
            self.export_btn.configure(state="disabled")
            self.import_btn.configure(state="disabled")
            self.clear_btn.configure(state="disabled")
        else:
            self.record_btn.configure(text=f"Record ({rec_hk})", state="normal")
            self.play_btn.configure(text=f"Play ({play_hk})", state="normal")
            self.save_btn.configure(state="normal")
            self.load_btn.configure(state="normal")
            self.export_btn.configure(state="normal")
            self.import_btn.configure(state="normal")
            self.clear_btn.configure(state="normal")
            self._refresh_steps_list()

        step_btn_state = "normal" if state == "IDLE" else "disabled"
        for btn in self._steps_file_buttons:
            if btn.winfo_exists():
                btn.configure(state=step_btn_state)

    def _handle_event_recorded(self, count: int, duration: float, desc: str) -> None:
        self.events_count_var.set(str(count))
        self.duration_var.set(f"{duration:.2f} s")
        self.elapsed_var.set(_format_hms(duration))
        self.last_event_var.set(desc)

    def _handle_playback_progress(
        self, loop_idx: int, total_loops: int, elapsed: float, desc: str
    ) -> None:
        total_str = "∞" if total_loops == 0 else str(total_loops)
        self.loop_var.set(f"{loop_idx} / {total_str}")
        self.elapsed_var.set(_format_hms(elapsed))
        self.last_event_var.set(desc)

    def _on_close(self) -> None:
        if self.engine.state == "RECORDING":
            self.engine.stop_recording()
        elif self.engine.state == "PLAYING":
            self.engine.stop_playback()
        self.engine.stop_hotkey_listener()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    MacroApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
