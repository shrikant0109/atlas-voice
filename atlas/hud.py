"""Modern Windows 11-style floating pill & expandable Control Center HUD for Argon Voice."""

from __future__ import annotations

import datetime
import math
import platform
import queue
import threading
import tkinter as tk
from typing import Callable, Optional

STATE_COLORS = {
    "idle": "#38bdf8",       # calm cyan accent
    "listening": "#10b981",  # emerald
    "thinking": "#f59e0b",   # amber
    "speaking": "#22d3ee",   # bright sky/cyan
    "dictating": "#c084fc",  # purple
    "confirm": "#f43f5e",    # rose/red
    "paused": "#64748b",     # muted slate
    "error": "#ef4444",      # red
}

STATE_LABELS = {
    "idle": 'Say "Hey Argon"',
    "listening": "Listening...",
    "thinking": "Thinking...",
    "speaking": "Speaking...",
    "dictating": "Dictating — speak to type",
    "confirm": "Approval needed",
    "paused": "Microphone paused",
    "error": "Error",
}


class AtlasHUD:
    """Thread-safe floating desktop pill with animated waveform, live chat feed, mic meter, and quick controls."""

    def __init__(
        self,
        assistant_name: str = "Argon",
        activate_key: str = "F9",
        opacity: float = 0.96,
        tts_enabled: bool = True,
        start_hidden: bool = False,
        dock_top: bool = True,
        on_open_full: Optional[Callable[[], None]] = None,
        on_toggle_pause: Optional[Callable[[], None]] = None,
        on_toggle_tts: Optional[Callable[[], None]] = None,
        on_toggle_dictation: Optional[Callable[[], None]] = None,
        on_test_voice: Optional[Callable[[], None]] = None,
        on_trigger_listen: Optional[Callable[[], None]] = None,
        on_text_command: Optional[Callable[[str], None]] = None,
        on_reset_context: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
        on_confirm_choice: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._assistant_name = assistant_name
        self._activate_key = activate_key
        self.opacity = max(0.55, min(opacity, 1.0))
        self._tts_enabled = tts_enabled
        self._start_hidden = start_hidden
        self._dock_top = dock_top
        self.on_open_full = on_open_full

        self.on_toggle_pause = on_toggle_pause
        self.on_toggle_tts = on_toggle_tts
        self.on_toggle_dictation = on_toggle_dictation
        self.on_test_voice = on_test_voice
        self.on_trigger_listen = on_trigger_listen
        self.on_text_command = on_text_command
        self.on_reset_context = on_reset_context
        self.on_quit = on_quit
        self.on_confirm_choice = on_confirm_choice

        self._ui_q: queue.Queue[tuple] = queue.Queue()
        self._expanded = False
        self._slim_mode = False
        self._drag_offset = (0, 0)
        self._anim_phase = 0.0
        self._tick_count = 0
        self._current_state = "idle"
        self._mic_level = 0.0
        self._paused = False
        self._dictating = False

        # Palette — matched to the JARVIS holographic Command Center
        self._bg = "#030d1e"
        self._surface = "#061630"
        self._card = "#0b2246"
        self._border_idle = "#00b8d9"
        self._fg = "#e6f7ff"
        self._muted = "#7aa6c9"
        self._accent = "#00e5ff"

        # Tk widgets
        self.root: Optional[tk.Tk] = None
        self._outer: Optional[tk.Frame] = None
        self._bottom_trim: Optional[tk.Frame] = None
        self._main_bar: Optional[tk.Frame] = None
        self._slim_bar: Optional[tk.Frame] = None
        self._slim_dot: Optional[tk.Label] = None
        self._slim_lbl: Optional[tk.Label] = None
        self._wave_canvas: Optional[tk.Canvas] = None
        self._wave_bars: list[int] = []
        self._name_var: Optional[tk.StringVar] = None
        self._status_var: Optional[tk.StringVar] = None
        self._status_lbl: Optional[tk.Label] = None
        self._tts_btn: Optional[tk.Button] = None
        self._pause_btn: Optional[tk.Button] = None
        self._expand_btn: Optional[tk.Button] = None
        self._dictate_btn: Optional[tk.Button] = None
        self._drawer: Optional[tk.Frame] = None
        self._meter_canvas: Optional[tk.Canvas] = None
        self._meter_bar: Optional[int] = None
        self._meter_pct_var: Optional[tk.StringVar] = None
        self._chat: Optional[tk.Text] = None
        self._confirm_frame: Optional[tk.Frame] = None
        self._confirm_title_var: Optional[tk.StringVar] = None
        self._confirm_detail_var: Optional[tk.StringVar] = None
        self._entry: Optional[tk.Entry] = None
        self._placeholder_active = True

    # ── Thread-safe public API ───────────────────────────────────────────────
    def set_state(self, state: str, label: str = "") -> None:
        self._ui_q.put(("state", state, label))

    def set_assistant_name(self, name: str) -> None:
        self._ui_q.put(("name", name))

    def set_transcript(self, text: str) -> None:
        self._ui_q.put(("chat", "user", text))

    def set_reply(self, text: str) -> None:
        self._ui_q.put(("chat", "assistant", text))

    def set_action(self, text: str) -> None:
        self._ui_q.put(("chat", "action", text))

    def set_mic_level(self, level: float) -> None:
        self._ui_q.put(("level", max(0.0, min(1.0, float(level)))))

    def set_tts_enabled(self, enabled: bool) -> None:
        self._ui_q.put(("tts", bool(enabled)))

    def set_paused(self, paused: bool) -> None:
        self._ui_q.put(("paused", bool(paused)))

    def set_dictating(self, active: bool) -> None:
        self._ui_q.put(("dictating", bool(active)))

    def show_confirmation(self, title: str, detail: str) -> None:
        self._ui_q.put(("confirm_show", title, detail))

    def hide_confirmation(self) -> None:
        self._ui_q.put(("confirm_hide",))

    def clear_chat(self) -> None:
        self._ui_q.put(("clear_chat",))

    def show(self) -> None:
        self._ui_q.put(("show",))

    def hide(self) -> None:
        self._ui_q.put(("hide",))

    def stop(self) -> None:
        self._ui_q.put(("quit",))

    # ── Mainloop ─────────────────────────────────────────────────────────────
    def run(self) -> None:
        """Start the Tkinter event loop (call on main thread)."""
        if platform.system() == "Windows":
            try:
                import ctypes

                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
            except Exception:
                pass

        root = tk.Tk()
        self.root = root
        root.title(f"{self._assistant_name} Voice")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", self.opacity)
        except tk.TclError:
            pass

        # Dynamic accent border frame (flush top edge when docked)
        self._outer = tk.Frame(root, bg=self._border_idle, padx=2, pady=0)
        self._outer.pack(fill="both", expand=True)
        self._bottom_trim = tk.Frame(self._outer, bg=self._border_idle, height=2)
        self._bottom_trim.pack(side="bottom", fill="x")

        container = tk.Frame(self._outer, bg=self._bg)
        container.pack(fill="both", expand=True)

        # ── Ultra-slim Top Edge Handle (shown when collapsed with '–') ───────
        self._slim_bar = tk.Frame(container, bg=self._bg, padx=12, pady=3, cursor="hand2")
        self._slim_dot = tk.Label(
            self._slim_bar, text="●", bg=self._bg, fg=STATE_COLORS["idle"], font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        self._slim_dot.pack(side="left", padx=(0, 6))
        self._slim_lbl = tk.Label(
            self._slim_bar,
            text=f"{self._assistant_name.upper()}  •  {self._activate_key}",
            bg=self._bg,
            fg=self._fg,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        )
        self._slim_lbl.pack(side="left", padx=(0, 8))
        slim_mic = tk.Label(
            self._slim_bar, text="🎙", bg=self._bg, fg=self._accent, font=("Segoe UI", 9), cursor="hand2"
        )
        slim_mic.pack(side="left")
        for w in (self._slim_bar, self._slim_dot, self._slim_lbl):
            w.bind("<Button-1>", lambda _e: self._toggle_slim(False))
        slim_mic.bind("<Button-1>", lambda _e: self._safe_call(self.on_trigger_listen))

        # ── Compact Top Quick-Access Widget Bar ──────────────────────────────
        bar = tk.Frame(container, bg=self._bg, padx=12, pady=7)
        bar.pack(fill="x")
        self._main_bar = bar

        # Animated 5-bar waveform button (click to talk)
        self._wave_canvas = tk.Canvas(
            bar, width=30, height=22, bg=self._bg, highlightthickness=0, cursor="hand2"
        )
        self._wave_canvas.pack(side="left", padx=(0, 9))
        self._wave_bars = []
        for i in range(5):
            x0 = 2 + i * 6
            bar_id = self._wave_canvas.create_rectangle(
                x0, 9, x0 + 3, 15, fill=STATE_COLORS["idle"], outline=""
            )
            self._wave_bars.append(bar_id)
        self._wave_canvas.bind("<Button-1>", lambda _e: self._safe_call(self.on_trigger_listen))

        # Name + live status column (draggable; double-click snaps back to top-center)
        title_col = tk.Frame(bar, bg=self._bg)
        title_col.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self._name_var = tk.StringVar(value=self._assistant_name.upper())
        name_lbl = tk.Label(
            title_col,
            textvariable=self._name_var,
            bg=self._bg,
            fg=self._accent,
            font=("Segoe UI", 7, "bold"),
            anchor="w",
            cursor="fleur",
        )
        name_lbl.pack(fill="x")

        self._status_var = tk.StringVar(value=f'Press {self._activate_key} or "Hey {self._assistant_name}"')
        self._status_lbl = tk.Label(
            title_col,
            textvariable=self._status_var,
            bg=self._bg,
            fg=self._fg,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            width=22,
            cursor="fleur",
        )
        self._status_lbl.pack(fill="x")

        for w in (bar, title_col, name_lbl, self._status_lbl):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._on_drag)
            w.bind("<Double-Button-1>", lambda _e: self._snap_top_center())

        # Prominent one-click Activate button + crisp quick-access buttons
        self._make_action_btn(
            bar,
            f"🎙 {self._activate_key}",
            "#0ea5e9",
            "#38bdf8",
            "#0b1220",
            lambda: self._safe_call(self.on_trigger_listen),
        ).pack(side="left", padx=(0, 4))
        self._make_pill_btn(
            bar, "💬", "Check WhatsApp & reply", lambda: self._run_quick("read whatsapp")
        )
        self._make_pill_btn(
            bar, "🌐", "Open Chrome", lambda: self._run_quick("open chrome")
        )
        self._tts_btn = self._make_pill_btn(
            bar,
            "🔊" if self._tts_enabled else "🔇",
            "Toggle voice replies",
            lambda: self._safe_call(self.on_toggle_tts),
        )
        self._pause_btn = self._make_pill_btn(
            bar, "⏸", "Pause / resume mic", lambda: self._safe_call(self.on_toggle_pause)
        )
        if self.on_open_full is not None:
            self._make_pill_btn(
                bar, "⤢", "Open full Command Center", lambda: self._safe_call(self.on_open_full)
            )
        self._expand_btn = self._make_pill_btn(bar, "▾", "Open quick panel", self._toggle_drawer)
        self._make_pill_btn(bar, "–", "Collapse to slim top tab", lambda: self._toggle_slim(True))
        self._make_pill_btn(
            bar,
            "✕",
            "Hide widget" if self.on_open_full else "Close",
            self.hide if self.on_open_full else (lambda: self._safe_call(self.on_quit)),
            hover_bg="#7f1d1d",
        )

        # ── Confirmation Card (only visible for risky actions) ───────────────
        self._confirm_frame = tk.Frame(container, bg="#26111a", padx=14, pady=12)
        self._confirm_title_var = tk.StringVar(value="")
        self._confirm_detail_var = tk.StringVar(value="")
        tk.Label(
            self._confirm_frame,
            textvariable=self._confirm_title_var,
            bg="#26111a",
            fg="#fda4af",
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            self._confirm_frame,
            textvariable=self._confirm_detail_var,
            bg="#26111a",
            fg=self._fg,
            font=("Consolas", 9),
            wraplength=400,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(4, 10))
        c_row = tk.Frame(self._confirm_frame, bg="#26111a")
        c_row.pack(fill="x")
        self._make_action_btn(
            c_row, "✓  Approve (Yes)", "#059669", "#10b981", "#ffffff", lambda: self._safe_call(self.on_confirm_choice, True)
        ).pack(side="left", padx=(0, 8))
        self._make_action_btn(
            c_row, "✕  Cancel (No)", "#dc2626", "#ef4444", "#ffffff", lambda: self._safe_call(self.on_confirm_choice, False)
        ).pack(side="left")

        # ── Expandable Control Center Drawer ─────────────────────────────────
        self._drawer = tk.Frame(container, bg=self._surface, padx=14, pady=12)

        # Live mic level meter
        meter_row = tk.Frame(self._drawer, bg=self._surface)
        meter_row.pack(fill="x", pady=(0, 10))
        tk.Label(
            meter_row, text="MIC LEVEL", bg=self._surface, fg=self._muted, font=("Segoe UI", 7, "bold")
        ).pack(side="left", padx=(0, 8))
        self._meter_canvas = tk.Canvas(
            meter_row, height=8, bg="#0b1220", highlightthickness=0
        )
        self._meter_canvas.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._meter_bar = self._meter_canvas.create_rectangle(0, 0, 0, 8, fill="#10b981", outline="")
        self._meter_pct_var = tk.StringVar(value="0%")
        tk.Label(
            meter_row, textvariable=self._meter_pct_var, bg=self._surface, fg=self._muted, font=("Consolas", 8), width=4, anchor="e"
        ).pack(side="right")

        # Scrollable conversation feed
        chat_wrap = tk.Frame(self._drawer, bg=self._bg, padx=1, pady=1)
        chat_wrap.pack(fill="both", expand=True, pady=(0, 10))

        scroll = tk.Scrollbar(chat_wrap, bg=self._surface, troughcolor=self._bg, bd=0, width=8)
        scroll.pack(side="right", fill="y")

        self._chat = tk.Text(
            chat_wrap,
            height=9,
            width=48,
            bg=self._bg,
            fg=self._fg,
            font=("Segoe UI", 9),
            wrap="word",
            bd=0,
            padx=10,
            pady=8,
            state="disabled",
            yscrollcommand=scroll.set,
            cursor="arrow",
        )
        self._chat.pack(side="left", fill="both", expand=True)
        scroll.config(command=self._chat.yview)

        self._chat.tag_config("user_hdr", foreground="#10b981", font=("Segoe UI", 8, "bold"))
        self._chat.tag_config("user_msg", foreground="#e2e8f0", font=("Segoe UI", 9), spacing3=6)
        self._chat.tag_config("ai_hdr", foreground="#38bdf8", font=("Segoe UI", 8, "bold"))
        self._chat.tag_config("ai_msg", foreground="#f8fafc", font=("Segoe UI", 9), spacing3=6)
        self._chat.tag_config("action", foreground="#94a3b8", font=("Consolas", 8), spacing3=4)
        self._chat.tag_config("time", foreground="#475569", font=("Segoe UI", 7))

        # Quick action chips (2 rows x 4)
        tk.Label(
            self._drawer, text="QUICK CONTROLS", bg=self._surface, fg=self._muted, font=("Segoe UI", 7, "bold"), anchor="w"
        ).pack(fill="x", pady=(0, 4))

        chips1 = tk.Frame(self._drawer, bg=self._surface)
        chips1.pack(fill="x", pady=(0, 4))
        for label, cmd in (
            ("🌐 Chrome", "open chrome"),
            ("💬 WhatsApp", "read whatsapp"),
            ("💻 VS Code", "open vs code"),
            ("📝 Notepad", "open notepad"),
        ):
            self._make_chip(chips1, label, lambda c=cmd: self._run_quick(c)).pack(
                side="left", fill="x", expand=True, padx=2
            )

        chips2 = tk.Frame(self._drawer, bg=self._surface)
        chips2.pack(fill="x", pady=(0, 10))
        self._make_chip(chips2, "📸 Capture", lambda: self._run_quick("take a screenshot")).pack(
            side="left", fill="x", expand=True, padx=2
        )
        self._make_chip(chips2, "🔇 Mute", lambda: self._run_quick("mute")).pack(
            side="left", fill="x", expand=True, padx=2
        )
        self._make_chip(chips2, "🔋 Battery", lambda: self._run_quick("battery status")).pack(
            side="left", fill="x", expand=True, padx=2
        )
        self._dictate_btn = self._make_chip(
            chips2, "✍ Dictate", lambda: self._safe_call(self.on_toggle_dictation)
        )
        self._dictate_btn.pack(side="left", fill="x", expand=True, padx=2)

        # Command input bar
        in_wrap = tk.Frame(self._drawer, bg=self._card, padx=8, pady=5)
        in_wrap.pack(fill="x", pady=(0, 8))

        self._entry = tk.Entry(
            in_wrap,
            bg=self._card,
            fg=self._muted,
            insertbackground=self._fg,
            relief="flat",
            font=("Segoe UI", 9),
        )
        self._entry.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 6))
        self._entry.insert(0, "Type a command (e.g. open chrome)...")
        self._entry.bind("<FocusIn>", self._clear_placeholder)
        self._entry.bind("<FocusOut>", self._restore_placeholder)
        self._entry.bind("<Return>", self._submit_entry)

        self._make_action_btn(
            in_wrap, "Send", self._accent, "#7dd3fc", "#0b1220", self._submit_entry
        ).pack(side="right")

        # Footer utilities
        footer = tk.Frame(self._drawer, bg=self._surface)
        footer.pack(fill="x")
        self._make_link_btn(footer, "🔊 Test Voice", lambda: self._safe_call(self.on_test_voice), fg=self._accent).pack(side="left", padx=(0, 10))
        self._make_link_btn(footer, "Clear Chat", self.clear_chat).pack(side="left", padx=(0, 10))
        self._make_link_btn(footer, "Reset AI", lambda: self._safe_call(self.on_reset_context)).pack(side="left", padx=(0, 10))
        self._make_link_btn(footer, "Lock PC", lambda: self._run_quick("lock laptop")).pack(side="left")
        self._make_link_btn(footer, "Quit", lambda: self._safe_call(self.on_quit), fg="#f87171").pack(side="right")

        # Position centered near top of screen
        root.update_idletasks()
        sw = root.winfo_screenwidth()
        w = max(root.winfo_reqwidth(), 430)
        x = max(20, (sw - w) // 2)
        root.geometry(f"+{x}+20")

        # Seed welcome line in feed
        self._append_chat(
            "assistant",
            f'{self._assistant_name} ready. Press {self._activate_key} (or click 🎙 {self._activate_key}) or say "Hey {self._assistant_name}".',
        )

        if self._start_hidden:
            root.withdraw()

        root.after(60, self._poll_queue)
        root.after(65, self._animate_tick)
        root.mainloop()

    # ── Widget builders ──────────────────────────────────────────────────────
    def _make_pill_btn(
        self,
        parent: tk.Widget,
        text: str,
        _tooltip: str,
        command: Callable,
        hover_bg: str = "#1e293b",
    ) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=self._bg,
            fg=self._muted,
            activebackground=hover_bg,
            activeforeground=self._fg,
            bd=0,
            padx=7,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 10),
        )
        btn.pack(side="left", padx=1)
        btn.bind("<Enter>", lambda _e: btn.config(bg=hover_bg, fg=self._fg))
        btn.bind("<Leave>", lambda _e: btn.config(bg=self._bg, fg=self._muted))
        return btn

    def _make_chip(self, parent: tk.Widget, text: str, command: Callable) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=self._card,
            fg=self._fg,
            activebackground="#243656",
            activeforeground=self._fg,
            bd=0,
            padx=6,
            pady=6,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
        )
        btn.bind("<Enter>", lambda _e: btn.config(bg="#243656"))
        btn.bind("<Leave>", lambda _e: btn.config(bg=self._card if not (btn is self._dictate_btn and self._dictating) else "#581c87"))
        return btn

    def _make_action_btn(
        self,
        parent: tk.Widget,
        text: str,
        bg: str,
        hover_bg: str,
        fg: str,
        command: Callable,
    ) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=fg,
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
        )
        btn.bind("<Enter>", lambda _e: btn.config(bg=hover_bg))
        btn.bind("<Leave>", lambda _e: btn.config(bg=bg))
        return btn

    def _make_link_btn(
        self, parent: tk.Widget, text: str, command: Callable, fg: Optional[str] = None
    ) -> tk.Button:
        color = fg or self._muted
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=self._surface,
            fg=color,
            activebackground=self._surface,
            activeforeground=self._fg,
            bd=0,
            cursor="hand2",
            font=("Segoe UI", 8),
        )
        return btn

    # ── Queue & Animation ────────────────────────────────────────────────────
    def _poll_queue(self) -> None:
        if self.root is None:
            return
        try:
            while True:
                msg = self._ui_q.get_nowait()
                kind = msg[0]
                if kind == "state":
                    _, state, label = msg
                    self._current_state = state
                    color = STATE_COLORS.get(state, STATE_COLORS["idle"])
                    if self._outer:
                        self._outer.config(bg=color if state != "idle" else self._border_idle)
                    if self._bottom_trim:
                        self._bottom_trim.config(bg=color if state != "idle" else self._border_idle)
                    if self._slim_dot:
                        self._slim_dot.config(fg=color)
                    if state in {"listening", "thinking", "speaking", "confirm"} and self._slim_mode:
                        self._toggle_slim(False)
                    if self._status_var:
                        default_lbl = (
                            f'Press {self._activate_key} or "Hey {self._assistant_name}"'
                            if state == "idle"
                            else STATE_LABELS.get(state, state.title())
                        )
                        text_lbl = label or default_lbl
                        if len(text_lbl) > 36:
                            text_lbl = text_lbl[:33] + "..."
                        self._status_var.set(text_lbl)
                elif kind == "name":
                    self._assistant_name = msg[1]
                    if self._name_var:
                        self._name_var.set(self._assistant_name.upper())
                    if self._slim_lbl:
                        self._slim_lbl.config(text=f"{self._assistant_name.upper()}  •  {self._activate_key}")
                    if self.root:
                        self.root.title(f"{self._assistant_name} Voice")
                elif kind == "chat":
                    self._append_chat(msg[1], msg[2])
                elif kind == "level":
                    self._mic_level = msg[1]
                    self._draw_meter()
                elif kind == "tts":
                    self._tts_enabled = msg[1]
                    if self._tts_btn:
                        self._tts_btn.config(text="🔊" if self._tts_enabled else "🔇")
                elif kind == "paused":
                    self._paused = msg[1]
                    if self._pause_btn:
                        self._pause_btn.config(text="▶" if self._paused else "⏸")
                elif kind == "dictating":
                    self._dictating = msg[1]
                    if self._dictate_btn:
                        self._dictate_btn.config(
                            bg="#581c87" if self._dictating else self._card,
                            text="⏹ Dictating" if self._dictating else "✍ Dictate",
                        )
                elif kind == "confirm_show" and self._confirm_frame:
                    if self._slim_mode:
                        self._toggle_slim(False)
                    if self._confirm_title_var:
                        self._confirm_title_var.set(msg[1])
                    if self._confirm_detail_var:
                        self._confirm_detail_var.set(msg[2])
                    if self._expanded and self._drawer:
                        self._confirm_frame.pack(fill="x", before=self._drawer)
                    else:
                        self._confirm_frame.pack(fill="x")
                    self.root.deiconify()
                    self.root.attributes("-topmost", True)
                    self.root.lift()
                elif kind == "confirm_hide" and self._confirm_frame:
                    self._confirm_frame.pack_forget()
                elif kind == "clear_chat" and self._chat:
                    self._chat.config(state="normal")
                    self._chat.delete("1.0", "end")
                    self._chat.config(state="disabled")
                elif kind == "show":
                    self.root.deiconify()
                    self.root.attributes("-topmost", True)
                    self.root.lift()
                elif kind == "hide":
                    self.root.withdraw()
                elif kind == "quit":
                    self.root.destroy()
                    return
        except queue.Empty:
            pass
        self.root.after(60, self._poll_queue)

    def _animate_tick(self) -> None:
        if self.root is None or not self._wave_canvas:
            return
        self._anim_phase += 0.35
        self._tick_count += 1
        # Keep widget pinned on top across foreground app switches every ~5s
        if self._tick_count % 75 == 0:
            try:
                if self.root.state() == "normal":
                    self.root.attributes("-topmost", True)
            except tk.TclError:
                pass
        color = STATE_COLORS.get(self._current_state, STATE_COLORS["idle"])

        for i, bar_id in enumerate(self._wave_bars):
            if self._current_state == "listening":
                base = 4 + self._mic_level * 14
                wave = abs(math.sin(self._anim_phase * 1.4 + i * 0.9)) * (4 + self._mic_level * 6)
                h = max(4, min(20, base * 0.6 + wave))
            elif self._current_state == "speaking":
                h = 5 + abs(math.sin(self._anim_phase * 2.1 + i * 1.1)) * 14
            elif self._current_state == "thinking":
                h = 4 + abs(math.sin(self._anim_phase * 1.2 + i * 0.7)) * 9
            elif self._current_state == "dictating":
                h = 5 + abs(math.sin(self._anim_phase * 1.7 + i * 0.8)) * 12
            elif self._current_state == "confirm":
                h = 16 if int(self._anim_phase) % 2 == 0 else 7
            elif self._current_state == "paused":
                h = 4
            else:
                # Calm breathing wave
                h = 4 + abs(math.sin(self._anim_phase * 0.45 + i * 0.6)) * 5

            x0 = 2 + i * 6
            y0 = 11 - h / 2
            y1 = 11 + h / 2
            self._wave_canvas.coords(bar_id, x0, y0, x0 + 3, y1)
            self._wave_canvas.itemconfig(bar_id, fill=color)

        self.root.after(65, self._animate_tick)

    def _draw_meter(self) -> None:
        if not self._meter_canvas or self._meter_bar is None:
            return
        w = max(self._meter_canvas.winfo_width(), 180)
        fill_w = int(w * self._mic_level)
        color = "#10b981" if self._mic_level < 0.7 else ("#f59e0b" if self._mic_level < 0.9 else "#ef4444")
        self._meter_canvas.coords(self._meter_bar, 0, 0, fill_w, 8)
        self._meter_canvas.itemconfig(self._meter_bar, fill=color)
        if self._meter_pct_var:
            self._meter_pct_var.set(f"{int(self._mic_level * 100)}%")

    def _append_chat(self, role: str, text: str) -> None:
        if not self._chat:
            return
        stamp = datetime.datetime.now().strftime("%H:%M")
        self._chat.config(state="normal")
        if role == "user":
            self._chat.insert("end", "You  ", "user_hdr")
            self._chat.insert("end", f"{stamp}\n", "time")
            self._chat.insert("end", f"{text}\n", "user_msg")
        elif role == "assistant":
            self._chat.insert("end", f"{self._assistant_name}  ", "ai_hdr")
            self._chat.insert("end", f"{stamp}\n", "time")
            self._chat.insert("end", f"{text}\n", "ai_msg")
        else:
            self._chat.insert("end", f"⚡ {text}\n", "action")
        self._chat.see("end")
        self._chat.config(state="disabled")

    # ── UI interactions ──────────────────────────────────────────────────────
    def _toggle_slim(self, collapse: bool) -> None:
        if not self._main_bar or not self._slim_bar or not self.root:
            return
        if collapse == self._slim_mode:
            return
        self._slim_mode = collapse
        if collapse:
            if self._expanded and self._drawer:
                self._drawer.pack_forget()
                self._expanded = False
                if self._expand_btn:
                    self._expand_btn.config(text="▾")
            self._main_bar.pack_forget()
            self._slim_bar.pack(fill="x")
        else:
            self._slim_bar.pack_forget()
            self._main_bar.pack(fill="x")
        self.root.update_idletasks()
        self._snap_top_center()

    def _snap_top_center(self) -> None:
        if not self.root:
            return
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        w = max(self.root.winfo_reqwidth(), 150 if self._slim_mode else 460)
        x = max(10, (sw - w) // 2)
        y = 0 if self._dock_top else 20
        self.root.geometry(f"+{x}+{y}")

    def _toggle_drawer(self) -> None:
        if not self._drawer:
            return
        if self._expanded:
            self._drawer.pack_forget()
            if self._expand_btn:
                self._expand_btn.config(text="▾")
        else:
            self._drawer.pack(fill="both", expand=True)
            if self._expand_btn:
                self._expand_btn.config(text="▴")
        self._expanded = not self._expanded

    def _clear_placeholder(self, _event=None) -> None:
        if self._entry and self._placeholder_active:
            self._entry.delete(0, "end")
            self._entry.config(fg=self._fg)
            self._placeholder_active = False

    def _restore_placeholder(self, _event=None) -> None:
        if self._entry and not self._entry.get().strip():
            self._entry.insert(0, "Type a command (e.g. open chrome)...")
            self._entry.config(fg=self._muted)
            self._placeholder_active = True

    def _submit_entry(self, _event=None) -> None:
        if not self._entry or self._placeholder_active:
            return
        text = self._entry.get().strip()
        if not text:
            return
        self._entry.delete(0, "end")
        self._run_quick(text)

    def _run_quick(self, text: str) -> None:
        self.set_action(f"Running: {text}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(text,), daemon=True).start()

    def _start_drag(self, event) -> None:
        if self.root:
            self._drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag(self, event) -> None:
        if self.root:
            nx = event.x_root - self._drag_offset[0]
            ny = event.y_root - self._drag_offset[1]
            if self._dock_top and ny < 14:
                ny = 0
            self.root.geometry(f"+{nx}+{ny}")

    @staticmethod
    def _safe_call(fn, *args) -> None:
        if fn is not None:
            threading.Thread(target=fn, args=args, daemon=True).start()
