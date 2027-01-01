"""Sleek always-on-top floating pill HUD for Atlas Voice (stdlib Tkinter)."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from typing import Callable, Optional

STATE_COLORS = {
    "idle": "#64748b",       # slate
    "listening": "#10b981",  # emerald
    "thinking": "#f59e0b",   # amber
    "speaking": "#38bdf8",   # sky
    "dictating": "#a855f7",  # violet
    "confirm": "#ef4444",    # red
    "paused": "#475569",     # muted
    "error": "#f43f5e",      # rose
}

STATE_LABELS = {
    "idle": "Say \"Hey Atlas\"",
    "listening": "Listening...",
    "thinking": "Thinking...",
    "speaking": "Speaking...",
    "dictating": "Dictating...",
    "confirm": "Confirm action",
    "paused": "Mic paused",
    "error": "Error",
}


class AtlasHUD:
    """Thread-safe floating desktop pill with expandable drawer and confirmation bar."""

    def __init__(
        self,
        opacity: float = 0.94,
        on_toggle_pause: Optional[Callable[[], None]] = None,
        on_trigger_listen: Optional[Callable[[], None]] = None,
        on_text_command: Optional[Callable[[str], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
        on_confirm_choice: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self.opacity = max(0.5, min(opacity, 1.0))
        self.on_toggle_pause = on_toggle_pause
        self.on_trigger_listen = on_trigger_listen
        self.on_text_command = on_text_command
        self.on_quit = on_quit
        self.on_confirm_choice = on_confirm_choice

        self._ui_q: queue.Queue[tuple] = queue.Queue()
        self._expanded = False
        self._drag_offset = (0, 0)
        self._pulse_on = False
        self._current_state = "idle"

        self.root: Optional[tk.Tk] = None
        self._dot_id = None
        self._dot_canvas: Optional[tk.Canvas] = None
        self._status_var: Optional[tk.StringVar] = None
        self._transcript_var: Optional[tk.StringVar] = None
        self._reply_var: Optional[tk.StringVar] = None
        self._action_var: Optional[tk.StringVar] = None
        self._drawer: Optional[tk.Frame] = None
        self._confirm_frame: Optional[tk.Frame] = None
        self._confirm_title_var: Optional[tk.StringVar] = None
        self._confirm_detail_var: Optional[tk.StringVar] = None
        self._entry: Optional[tk.Entry] = None
        self._pause_btn: Optional[tk.Button] = None

    # ── Thread-safe public API ───────────────────────────────────────────────
    def set_state(self, state: str, label: str = "") -> None:
        self._ui_q.put(("state", state, label))

    def set_transcript(self, text: str) -> None:
        self._ui_q.put(("transcript", text))

    def set_reply(self, text: str) -> None:
        self._ui_q.put(("reply", text))

    def set_action(self, text: str) -> None:
        self._ui_q.put(("action", text))

    def show_confirmation(self, title: str, detail: str) -> None:
        self._ui_q.put(("confirm_show", title, detail))

    def hide_confirmation(self) -> None:
        self._ui_q.put(("confirm_hide",))

    def set_paused(self, paused: bool) -> None:
        self._ui_q.put(("paused", paused))

    def stop(self) -> None:
        self._ui_q.put(("quit",))

    # ── Mainloop ─────────────────────────────────────────────────────────────
    def run(self) -> None:
        """Start the Tkinter event loop (call on main thread)."""
        root = tk.Tk()
        self.root = root
        root.title("Atlas Voice")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", self.opacity)
        except tk.TclError:
            pass

        bg = "#0f172a"
        surface = "#1e293b"
        border = "#334155"
        fg = "#f1f5f9"
        muted = "#94a3b8"
        accent = "#38bdf8"

        root.configure(bg=border)
        container = tk.Frame(root, bg=bg, padx=1, pady=1)
        container.pack(fill="both", expand=True, padx=1, pady=1)

        # Compact top pill bar
        bar = tk.Frame(container, bg=bg, padx=12, pady=8)
        bar.pack(fill="x")

        self._dot_canvas = tk.Canvas(bar, width=16, height=16, bg=bg, highlightthickness=0, cursor="hand2")
        self._dot_canvas.pack(side="left", padx=(0, 8))
        self._dot_id = self._dot_canvas.create_oval(3, 3, 13, 13, fill=STATE_COLORS["idle"], outline="")
        self._dot_canvas.bind("<Button-1>", lambda _e: self._safe_call(self.on_trigger_listen))

        self._status_var = tk.StringVar(value=STATE_LABELS["idle"])
        status_lbl = tk.Label(
            bar,
            textvariable=self._status_var,
            bg=bg,
            fg=fg,
            font=("Segoe UI", 10, "bold"),
            cursor="fleur",
        )
        status_lbl.pack(side="left", padx=(0, 12))

        # Drag handle on bar & status label
        for widget in (bar, status_lbl):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._on_drag)

        # Mini controls
        btn_style = {"bg": bg, "fg": muted, "activebackground": surface, "activeforeground": fg, "bd": 0, "cursor": "hand2", "font": ("Segoe UI", 9)}

        mic_btn = tk.Button(bar, text="Mic", command=lambda: self._safe_call(self.on_trigger_listen), **btn_style)
        mic_btn.pack(side="left", padx=2)

        self._pause_btn = tk.Button(bar, text="Pause", command=lambda: self._safe_call(self.on_toggle_pause), **btn_style)
        self._pause_btn.pack(side="left", padx=2)

        expand_btn = tk.Button(bar, text="v", command=self._toggle_drawer, **btn_style)
        expand_btn.pack(side="left", padx=(4, 2))

        close_btn = tk.Button(bar, text="x", command=lambda: self._safe_call(self.on_quit), **btn_style)
        close_btn.pack(side="left", padx=(2, 0))

        # Confirmation banner (hidden unless risky action requested)
        self._confirm_frame = tk.Frame(container, bg="#2b1218", padx=12, pady=10)
        self._confirm_title_var = tk.StringVar(value="")
        self._confirm_detail_var = tk.StringVar(value="")
        tk.Label(self._confirm_frame, textvariable=self._confirm_title_var, bg="#2b1218", fg="#fca5a5", font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
        tk.Label(self._confirm_frame, textvariable=self._confirm_detail_var, bg="#2b1218", fg=fg, font=("Segoe UI", 8), wraplength=320, justify="left", anchor="w").pack(fill="x", pady=(2, 8))
        btn_row = tk.Frame(self._confirm_frame, bg="#2b1218")
        btn_row.pack(fill="x")
        tk.Button(
            btn_row,
            text="Approve (Yes)",
            bg="#059669",
            fg="#ffffff",
            activebackground="#10b981",
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
            command=lambda: self._safe_call(self.on_confirm_choice, True),
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            btn_row,
            text="Cancel (No)",
            bg="#dc2626",
            fg="#ffffff",
            activebackground="#ef4444",
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
            command=lambda: self._safe_call(self.on_confirm_choice, False),
        ).pack(side="left")

        # Expandable drawer (transcript, reply, action log, typed command fallback)
        self._drawer = tk.Frame(container, bg=surface, padx=12, pady=10)
        self._transcript_var = tk.StringVar(value="Heard: —")
        self._reply_var = tk.StringVar(value="Atlas: Ready.")
        self._action_var = tk.StringVar(value="Action: —")

        tk.Label(self._drawer, textvariable=self._transcript_var, bg=surface, fg=fg, font=("Segoe UI", 9), wraplength=320, justify="left", anchor="w").pack(fill="x", pady=(0, 4))
        tk.Label(self._drawer, textvariable=self._reply_var, bg=surface, fg=accent, font=("Segoe UI", 9), wraplength=320, justify="left", anchor="w").pack(fill="x", pady=(0, 4))
        tk.Label(self._drawer, textvariable=self._action_var, bg=surface, fg=muted, font=("Consolas", 8), wraplength=320, justify="left", anchor="w").pack(fill="x", pady=(0, 8))

        input_row = tk.Frame(self._drawer, bg=surface)
        input_row.pack(fill="x")
        self._entry = tk.Entry(input_row, bg=bg, fg=fg, insertbackground=fg, relief="flat", font=("Segoe UI", 9))
        self._entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        self._entry.bind("<Return>", self._submit_entry)
        tk.Button(
            input_row,
            text="Run",
            bg=accent,
            fg="#0f172a",
            bd=0,
            padx=10,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
            command=self._submit_entry,
        ).pack(side="left")

        # Position top-center of primary display
        root.update_idletasks()
        sw = root.winfo_screenwidth()
        w = max(root.winfo_reqwidth(), 290)
        x = max(20, (sw - w) // 2)
        root.geometry(f"+{x}+18")

        root.after(80, self._poll_queue)
        root.after(450, self._pulse_tick)
        root.mainloop()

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
                    if self._dot_canvas and self._dot_id is not None:
                        self._dot_canvas.itemconfig(self._dot_id, fill=color)
                    if self._status_var:
                        self._status_var.set(label or STATE_LABELS.get(state, state.title()))
                elif kind == "transcript" and self._transcript_var:
                    self._transcript_var.set(f"Heard: {msg[1]}")
                elif kind == "reply" and self._reply_var:
                    self._reply_var.set(f"Atlas: {msg[1]}")
                elif kind == "action" and self._action_var:
                    self._action_var.set(f"Action: {msg[1]}")
                elif kind == "confirm_show" and self._confirm_frame:
                    if self._confirm_title_var:
                        self._confirm_title_var.set(msg[1])
                    if self._confirm_detail_var:
                        self._confirm_detail_var.set(msg[2])
                    if self._expanded and self._drawer:
                        self._confirm_frame.pack(fill="x", before=self._drawer)
                    else:
                        self._confirm_frame.pack(fill="x")
                    self.root.deiconify()
                    self.root.lift()
                elif kind == "confirm_hide" and self._confirm_frame:
                    self._confirm_frame.pack_forget()
                elif kind == "paused" and self._pause_btn:
                    self._pause_btn.config(text="Resume" if msg[1] else "Pause")
                elif kind == "quit":
                    self.root.destroy()
                    return
        except queue.Empty:
            pass
        self.root.after(80, self._poll_queue)

    def _pulse_tick(self) -> None:
        if self.root is None:
            return
        if self._current_state in {"listening", "thinking", "dictating", "confirm"} and self._dot_canvas and self._dot_id is not None:
            self._pulse_on = not self._pulse_on
            pad = 2 if self._pulse_on else 4
            self._dot_canvas.coords(self._dot_id, pad, pad, 16 - pad, 16 - pad)
        elif self._dot_canvas and self._dot_id is not None:
            self._dot_canvas.coords(self._dot_id, 3, 3, 13, 13)
        self.root.after(420, self._pulse_tick)

    def _toggle_drawer(self) -> None:
        if not self._drawer:
            return
        if self._expanded:
            self._drawer.pack_forget()
        else:
            self._drawer.pack(fill="x")
        self._expanded = not self._expanded

    def _submit_entry(self, _event=None) -> None:
        if not self._entry:
            return
        text = self._entry.get().strip()
        if not text:
            return
        self._entry.delete(0, "end")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(text,), daemon=True).start()

    def _start_drag(self, event) -> None:
        if self.root:
            self._drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag(self, event) -> None:
        if self.root:
            x = event.x_root - self._drag_offset[0]
            y = event.y_root - self._drag_offset[1]
            self.root.geometry(f"+{x}+{y}")

    @staticmethod
    def _safe_call(fn, *args) -> None:
        if fn is not None:
            threading.Thread(target=fn, args=args, daemon=True).start()
