"""Get More — space-themed desktop UI (Tkinter) by AArpotech1."""
from __future__ import annotations

import os
import random
import threading
import time
import tkinter as tk
import urllib.parse
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import updater
from .analyzer import PacketAnalyzer
from .clipwatch import ClipboardLinkCatcher
from .config import Config
from .engine import (
    APP_NAME,
    AUTHOR,
    VERSION,
    BandwidthLimiter,
    Download,
    default_filename,
    sha256_file,
)
from .linkscan import fetch_links, is_media_link
from .shadowzip_tool import build_args, is_linux, missing_tools, run_subzero
from .uploader import UploadError, upload_file, write_upload_receipt

BG = "#05060f"
PANEL = "#0c1024"
PANEL2 = "#131a36"
TEXT = "#e8ecff"
MUTED = "#8a93b8"
ACCENT = "#59d0ff"
ACCENT2 = "#b388ff"
GOOD = "#5cf29a"
WARN = "#ffcb6b"
ERR = "#ff6b81"
FONT = ("Segoe UI", 10) if os.name == "nt" else ("DejaVu Sans", 10)
FONT_BOLD = (FONT[0], 10, "bold")
FONT_TITLE = ("Segoe UI", 22, "bold") if os.name == "nt" else ("DejaVu Sans", 22, "bold")


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #


def human_bytes(n: float | int | None) -> str:
    if n is None:
        return "?"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_speed(bps: float) -> str:
    return f"{human_bytes(bps)}/s"


def human_time(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "--:--"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# --------------------------------------------------------------------------- #
# Download task
# --------------------------------------------------------------------------- #


class Task:
    def __init__(self, app: "App", url: str, dest: str):
        self.app = app
        self.url = url
        self.dest = dest
        self.dl = Download(
            url,
            dest,
            segments=app.config.get("segments"),
            limiter=app.limiter,
            analyzer=app.analyzer,
        )
        self.thread: threading.Thread | None = None
        self.row: DownloadRow | None = None
        self.status = "queued"
        self.speed = 0.0
        self.last_done = 0
        self.last_time = time.monotonic()
        self.upload_status = ""
        self.upload_progress = 0.0

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self.dl.run, daemon=True)
        self.thread.start()

    def pause(self) -> None:
        self.dl.pause()

    def cancel(self) -> None:
        self.dl.cancel()

    def alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive())


# --------------------------------------------------------------------------- #
# Download row widget (the meter)
# --------------------------------------------------------------------------- #


class DownloadRow(tk.Frame):
    def __init__(self, parent, task: Task):
        super().__init__(parent, bg=PANEL, highlightbackground=PANEL2, highlightthickness=1)
        self.task = task
        self.name_label = tk.Label(
            self, text=task.dl.snapshot()["name"], bg=PANEL, fg=TEXT, font=FONT_BOLD,
            anchor="w", wraplength=520, justify="left",
        )
        self.name_label.pack(fill="x", padx=12, pady=(10, 2))

        self.url_label = tk.Label(
            self, text=task.url, bg=PANEL, fg=MUTED, font=("TkFixedFont", 9), anchor="w"
        )
        self.url_label.pack(fill="x", padx=12)

        style = ttk.Style()
        self.bar = ttk.Progressbar(
            self, style="Space.Horizontal.TProgressbar", mode="determinate", maximum=1000
        )
        self.bar.pack(fill="x", padx=12, pady=(8, 4))

        self.meter_label = tk.Label(
            self, text="waiting for launch…", bg=PANEL, fg=ACCENT, font=FONT, anchor="w"
        )
        self.meter_label.pack(fill="x", padx=12)

        buttons = tk.Frame(self, bg=PANEL)
        buttons.pack(fill="x", padx=8, pady=(4, 8))
        self.pause_btn = tk.Button(
            buttons, text="Pause", command=self._toggle_pause, bg=PANEL2, fg=TEXT,
            activebackground=ACCENT, activeforeground=BG, relief="flat", font=FONT, padx=10,
        )
        self.pause_btn.pack(side="left", padx=4)
        tk.Button(
            buttons, text="Cancel", command=self._cancel, bg=PANEL2, fg=TEXT,
            activebackground=ERR, activeforeground=BG, relief="flat", font=FONT, padx=10,
        ).pack(side="left", padx=4)
        self.upload_btn = tk.Button(
            buttons, text="Upload", command=self._upload, bg=PANEL2, fg=TEXT,
            activebackground=ACCENT2, activeforeground=BG, relief="flat", font=FONT, padx=10,
            state="disabled",
        )
        self.upload_btn.pack(side="left", padx=4)
        self.copy_btn = tk.Button(
            buttons, text="Copy SHA-256", command=self._copy_digest, bg=PANEL2, fg=TEXT,
            activebackground=GOOD, activeforeground=BG, relief="flat", font=FONT, padx=10,
            state="disabled",
        )
        self.copy_btn.pack(side="left", padx=4)

    def _toggle_pause(self) -> None:
        if self.task.alive():
            self.task.pause()
            self.pause_btn.configure(text="Pause")
        else:
            self.task.start()

    def _cancel(self) -> None:
        self.task.cancel()

    def _upload(self) -> None:
        self.task.app.upload_task(self.task)

    def _copy_digest(self) -> None:
        snap = self.task.dl.snapshot()
        if snap.get("digest"):
            self.clipboard_clear()
            self.clipboard_append(snap["digest"])
            self.task.app.clipcat.note_own_copy(snap["digest"])

    def refresh(self, snap: dict, speed: float) -> None:
        done = snap["done"]
        total = snap["total"]
        status = snap["status"]
        self.task.status = status
        if total:
            self.bar.configure(value=min(1000, int(done * 1000 / total)))
            pct = f"{done * 100 / total:4.1f}%"
        elif done:
            self.bar.configure(value=0)
            pct = "streaming"
        else:
            self.bar.configure(value=0)
            pct = "0%"

        segments = snap.get("segments", 1)
        if status == "complete":
            self.meter_label.configure(
                text=f"✓ complete · {human_bytes(total or done)} · SHA-256 {(snap.get('digest') or '')[:16]}…",
                fg=GOOD,
            )
            self.pause_btn.configure(text="Pause", state="disabled")
            self.upload_btn.configure(state="normal")
            self.copy_btn.configure(state="normal")
        elif status == "error":
            self.meter_label.configure(text=f"✗ {snap['error']}", fg=ERR)
            self.pause_btn.configure(text="Retry")
        elif status == "retrying":
            self.meter_label.configure(
                text=f"{pct} · {human_bytes(done)} / {human_bytes(total)} · reconnecting…",
                fg=WARN,
            )
            self.pause_btn.configure(text="Pause")
        elif status == "paused":
            self.meter_label.configure(
                text=f"{pct} · {human_bytes(done)} / {human_bytes(total)} · paused", fg=WARN
            )
            self.pause_btn.configure(text="Resume")
        elif status == "verifying":
            self.meter_label.configure(text="hashing file for SHA-256 receipt…", fg=ACCENT2)
        elif status == "cancelled":
            self.meter_label.configure(text="cancelled", fg=MUTED)
        else:
            eta = (total - done) / speed if (speed > 0 and total) else None
            self.meter_label.configure(
                text=(
                    f"{pct} · {human_bytes(done)} / {human_bytes(total)} · "
                    f"{human_speed(speed)} · ETA {human_time(eta)} · {segments} seg"
                ),
                fg=ACCENT,
            )
            self.pause_btn.configure(text="Pause")

        if self.task.upload_status:
            self.meter_label.configure(text=self.task.upload_status, fg=ACCENT2)


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} — by {AUTHOR}")
        self.configure(bg=BG)
        self.geometry("980x720")
        self.minsize(820, 600)

        self.config = Config()
        self.limiter = BandwidthLimiter(self.config.get("bandwidth_kbps") * 1024.0)
        self.analyzer = PacketAnalyzer()
        self.tasks: list[Task] = []
        self._link_results: list[tuple[str, list[str] | str]] = []
        self._analyzer_last_events = 0
        self._analyzer_last_table = 0.0
        self._queue_dirty = False
        self._speed_history: list[float] = []
        self._speed_peak = 0.0
        self.clipcat = ClipboardLinkCatcher()
        self._clip_offer: str | None = None
        self._known_download_urls: set[str] = set()

        self._setup_style()
        self._build_ui()
        self._restore_queue()
        self._build_clipboard_prompt()
        self._clip_seed()
        self.after(200, self._tick)
        self.after(500, self._poll_clipboard)
        self.after(1500, self._auto_update_check)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # -- styling ----------------------------------------------------------- #

    def _setup_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=TEXT, fieldbackground=PANEL2, font=FONT)
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=TEXT, font=FONT)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=FONT)
        style.configure(
            "TButton", background=PANEL2, foreground=TEXT, bordercolor=PANEL2,
            lightcolor=PANEL2, darkcolor=PANEL2, focuscolor=PANEL2, font=FONT, padding=6,
        )
        style.map("TButton", background=[("active", ACCENT)], foreground=[("active", BG)])
        style.configure(
            "Accent.TButton", background=ACCENT, foreground=BG, font=FONT_BOLD,
        )
        style.map("Accent.TButton", background=[("active", ACCENT2)], foreground=[("active", BG)])
        style.configure(
            "TNotebook", background=BG, borderwidth=0, tabmargins=(8, 6, 8, 0)
        )
        style.configure(
            "TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 7),
            font=FONT_BOLD, borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", PANEL2)],
            foreground=[("selected", ACCENT)],
        )
        style.configure(
            "Space.Horizontal.TProgressbar",
            troughcolor=PANEL2, background=ACCENT, bordercolor=PANEL2,
            lightcolor=ACCENT, darkcolor=ACCENT, thickness=14,
        )
        style.configure(
            "TEntry", fieldbackground=PANEL2, foreground=TEXT, insertcolor=TEXT,
            bordercolor=PANEL2, lightcolor=PANEL2, darkcolor=PANEL2, padding=4,
        )
        style.configure(
            "TCombobox", fieldbackground=PANEL2, background=PANEL2, foreground=TEXT,
            arrowcolor=ACCENT, selectbackground=ACCENT, selectforeground=BG,
        )
        style.configure(
            "Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
            bordercolor=PANEL2, font=("TkFixedFont", 9), rowheight=22,
        )
        style.configure(
            "Treeview.Heading", background=PANEL2, foreground=ACCENT, font=FONT_BOLD,
        )
        style.map("Treeview", background=[("selected", PANEL2)], foreground=[("selected", ACCENT)])
        style.configure("TCheckbutton", background=BG, foreground=TEXT, font=FONT)
        style.map("TCheckbutton", background=[("active", BG)])
        style.configure("TSpinbox", fieldbackground=PANEL2, foreground=TEXT, arrowcolor=ACCENT)

    # -- layout ------------------------------------------------------------ #

    def _build_ui(self) -> None:
        header = tk.Canvas(self, height=110, bg=BG, highlightthickness=0)
        header.pack(fill="x")
        header.bind("<Configure>", lambda e: self._draw_starfield(header))
        self._draw_starfield(header)

        # Clipboard prompt holder, packed before the notebook so it sits at the bottom.
        self.clip_holder = tk.Frame(self, bg=BG)
        self.clip_holder.pack(side="bottom", fill="x")

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 6))

        self.downloads_tab = ttk.Frame(self.notebook)
        self.link_tab = ttk.Frame(self.notebook)
        self.analyzer_tab = ttk.Frame(self.notebook)
        self.shadow_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.downloads_tab, text="  Downloads  ")
        self.notebook.add(self.link_tab, text="  Link Browser  ")
        self.notebook.add(self.analyzer_tab, text="  Packet Analyzer  ")
        self.notebook.add(self.shadow_tab, text="  Shadow Zip  ")

        self._build_downloads()
        self._build_links()
        self._build_analyzer()
        self._build_shadow()

    def _draw_starfield(self, canvas: tk.Canvas) -> None:
        canvas.delete("all")
        width = max(canvas.winfo_width(), 400)
        height = 110
        rng = random.Random(7)
        for _ in range(130):
            x = rng.randint(0, width)
            y = rng.randint(0, height)
            size = rng.choice([1, 1, 1, 2])
            shade = rng.choice(["#ffffff", "#9fb4ff", "#59d0ff", "#b388ff", "#6b7396"])
            canvas.create_oval(x, y, x + size, y + size, fill=shade, outline="")
        # A ringed planet in the corner and an orbit arc.
        canvas.create_oval(width - 150, 18, width - 70, 98, outline=ACCENT2, width=2)
        canvas.create_arc(
            width - 178, 46, width - 42, 82, start=0, extent=180, style="arc",
            outline=ACCENT, width=2,
        )
        canvas.create_text(
            26, 42, anchor="w", text=APP_NAME.upper(), fill=TEXT, font=FONT_TITLE
        )
        canvas.create_text(
            28, 76, anchor="w", text=f"by {AUTHOR} · v{VERSION} · deep space downloader",
            fill=ACCENT, font=FONT,
        )
        settings_btn = tk.Button(
            canvas, text="Settings", command=self.open_settings, bg=PANEL2, fg=TEXT,
            activebackground=ACCENT, activeforeground=BG, relief="flat", font=FONT,
            padx=10, pady=4, highlightthickness=0,
        )
        canvas.create_window(width - 20, 16, anchor="ne", window=settings_btn)
        updates_btn = tk.Button(
            canvas, text="Updates", command=self.open_updates, bg=PANEL2, fg=TEXT,
            activebackground=ACCENT2, activeforeground=BG, relief="flat", font=FONT,
            padx=10, pady=4, highlightthickness=0,
        )
        canvas.create_window(width - 20, 52, anchor="ne", window=updates_btn)

    def _show_modem(self) -> None:
        from .modem import modem_status

        status = modem_status()
        if status["present"]:
            lines = []
            for m in status["modems"]:
                name = " ".join(p for p in (m["manufacturer"], m["model"]) if p) or "Modem"
                sig = f" - signal {m['signal_percent']}%" if m["signal_percent"] is not None else ""
                lines.append(f"{name} on {m['port']}{sig}")
            text = "\n".join(lines)
        else:
            text = status["note"]
        messagebox.showinfo("Get More - Modem", text)

    def _show_wifi(self) -> None:
        from .wifi import wifi_status

        status = wifi_status()
        lines = []
        conn = status.get("connection")
        if conn and conn.get("ssid"):
            sig = f" - signal {conn['signal_percent']}%" if conn.get("signal_percent") is not None else ""
            lines.append(f"Connected: {conn['ssid']} on {conn.get('interface', 'WiFi')}{sig}")
        elif conn:
            lines.append(f"{conn.get('interface', 'WiFi')}: {conn.get('state') or 'not connected'}")
        networks = status.get("networks") or []
        if networks:
            lines.append("")
            lines.append("Networks nearby:")
            for net in networks[:25]:
                sig = f" - {net['signal_percent']}%" if net.get("signal_percent") is not None else ""
                lock = " [secured]" if net.get("security") else ""
                lines.append(f"  {net.get('ssid') or '(hidden)'}{sig}{lock}")
        if not lines:
            lines.append(status.get("note") or "No WiFi adapter answered on this machine.")
        messagebox.showinfo("Get More - WiFi", "\n".join(lines))

    def _show_storage(self) -> None:
        from .storage import human_size, storage_status

        status = storage_status()
        devices = status.get("devices") or []
        if devices:
            lines = []
            for dev in devices[:30]:
                size = human_size(dev.get("total_bytes"))
                free = human_size(dev.get("free_bytes")) if dev.get("free_bytes") is not None else "?"
                where = f" at {dev['mount']}" if dev.get("mount") else " (not mounted)"
                kind = "removable " if dev.get("removable") else ""
                lines.append(
                    f"{dev['name']}: {kind}{dev.get('filesystem') or 'volume'} {size}{where} · {free} free"
                )
            text = "\n".join(lines)
        else:
            text = status.get("note") or "No storage devices answered on this machine."
        messagebox.showinfo("Get More - Storage", text)

    # -- downloads tab ----------------------------------------------------- #

    def _build_downloads(self) -> None:
        tab = self.downloads_tab
        top = ttk.Frame(tab, padding=(10, 8))
        top.pack(fill="x")

        ttk.Label(top, text="Link").grid(row=0, column=0, sticky="w")
        self.url_entry = ttk.Entry(top)
        self.url_entry.grid(row=0, column=1, sticky="ew", padx=6)
        self.url_entry.bind("<Return>", lambda e: self._add_from_entry())
        ttk.Button(top, text="Add Download", style="Accent.TButton", command=self._add_from_entry).grid(
            row=0, column=2, padx=(4, 0)
        )
        ttk.Button(top, text="Add Files…", command=self._add_local_files).grid(row=0, column=3, padx=(6, 0))
        ttk.Button(top, text="Modem", command=self._show_modem).grid(row=0, column=4, padx=(6, 0))
        ttk.Button(top, text="WiFi", command=self._show_wifi).grid(row=0, column=5, padx=(6, 0))
        ttk.Button(top, text="Storage", command=self._show_storage).grid(row=0, column=6, padx=(6, 0))
        top.columnconfigure(1, weight=1)

        opts = ttk.Frame(tab, padding=(10, 2))
        opts.pack(fill="x")
        ttk.Label(opts, text="Bandwidth cap (KB/s, 0 = unlimited)").pack(side="left")
        self.bw_var = tk.StringVar(value=str(self.config.get("bandwidth_kbps")))
        bw = ttk.Spinbox(opts, from_=0, to=1000000, increment=64, width=8, textvariable=self.bw_var,
                         command=self._apply_bw, style="TSpinbox")
        bw.pack(side="left", padx=(6, 16))
        bw.bind("<FocusOut>", lambda e: self._apply_bw())
        bw.bind("<Return>", lambda e: self._apply_bw())

        ttk.Label(opts, text="Parallel segments").pack(side="left")
        self.seg_var = tk.StringVar(value=str(self.config.get("segments")))
        seg = ttk.Spinbox(opts, from_=1, to=16, width=4, textvariable=self.seg_var, style="TSpinbox")
        seg.pack(side="left", padx=(6, 16))

        ttk.Button(opts, text="Pause all", command=self._pause_all).pack(side="left", padx=2)
        ttk.Button(opts, text="Resume all", command=self._resume_all).pack(side="left", padx=2)
        ttk.Button(opts, text="Clear finished", command=self._clear_finished).pack(side="left", padx=2)

        # Scrollable list of download rows.
        wrap = ttk.Frame(tab)
        wrap.pack(fill="both", expand=True, padx=10, pady=8)
        self.list_canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.list_canvas.yview)
        self.list_canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.list_canvas.pack(side="left", fill="both", expand=True)
        self.list_frame = tk.Frame(self.list_canvas, bg=BG)
        self._list_window = self.list_canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.list_frame.bind(
            "<Configure>",
            lambda e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all")),
        )
        self.list_canvas.bind(
            "<Configure>",
            lambda e: self.list_canvas.itemconfigure(self._list_window, width=e.width),
        )
        self.list_canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        bottom = ttk.Frame(tab, padding=(10, 6))
        bottom.pack(fill="x")
        self.speed_canvas = tk.Canvas(
            bottom, height=64, bg=PANEL, highlightthickness=1, highlightbackground=PANEL2
        )
        self.speed_canvas.pack(fill="x", pady=(0, 6))
        self.overall_bar = ttk.Progressbar(
            bottom, style="Space.Horizontal.TProgressbar", maximum=1000
        )
        self.overall_bar.pack(fill="x")
        self.status_label = ttk.Label(bottom, text="ready · no active downloads", style="Muted.TLabel")
        self.status_label.pack(anchor="w", pady=(4, 0))

    def _on_mousewheel(self, event) -> None:
        try:
            if self.notebook.index(self.notebook.select()) == 0:
                self.list_canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:  # noqa: BLE001
            pass

    # -- link browser tab -------------------------------------------------- #

    def _build_links(self) -> None:
        tab = self.link_tab
        top = ttk.Frame(tab, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Page address").pack(side="left")
        self.link_entry = ttk.Entry(top)
        self.link_entry.pack(side="left", fill="x", expand=True, padx=6)
        self.link_entry.bind("<Return>", lambda e: self._fetch_links())
        ttk.Button(top, text="Scan Page", style="Accent.TButton", command=self._fetch_links).pack(side="left")
        self.media_only_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Downloadable only", variable=self.media_only_var,
                        command=self._refill_links).pack(side="left", padx=8)

        self.link_title = ttk.Label(tab, text="Enter a page address and scan it for download links.",
                                    style="Muted.TLabel")
        self.link_title.pack(anchor="w", padx=12)

        wrap = ttk.Frame(tab, padding=(10, 6))
        wrap.pack(fill="both", expand=True)
        self.link_list = tk.Listbox(
            wrap, bg=PANEL, fg=TEXT, selectbackground=ACCENT, selectforeground=BG,
            highlightbackground=PANEL2, highlightthickness=1, font=("TkFixedFont", 9),
            selectmode="extended",
        )
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.link_list.yview)
        self.link_list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.link_list.pack(side="left", fill="both", expand=True)

        buttons = ttk.Frame(tab, padding=(10, 4))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Add selected to Downloads", style="Accent.TButton",
                   command=self._add_selected_links).pack(side="left")
        self._all_links: list[str] = []

    # -- packet analyzer tab ----------------------------------------------- #

    def _build_analyzer(self) -> None:
        tab = self.analyzer_tab
        top = ttk.Frame(tab, padding=(10, 8))
        top.pack(fill="x")
        self.an_conn_lbl = ttk.Label(top, text="connections 0 · active 0")
        self.an_conn_lbl.pack(side="left")
        self.an_rate_lbl = ttk.Label(top, text="   ↓ 0 B/s   ↑ 0 B/s", style="Muted.TLabel")
        self.an_rate_lbl.pack(side="left", padx=10)
        ttk.Button(top, text="Export log…", command=self._export_packets).pack(side="right")

        self.an_canvas = tk.Canvas(tab, height=110, bg=PANEL, highlightthickness=1,
                                   highlightbackground=PANEL2)
        self.an_canvas.pack(fill="x", padx=10, pady=(0, 6))

        cols = ("id", "method", "url", "status", "bytes", "state")
        self.an_tree = ttk.Treeview(tab, columns=cols, show="headings", height=8)
        for col, width, text in (
            ("id", 40, "#"), ("method", 60, "Method"), ("url", 420, "URL"),
            ("status", 70, "Status"), ("bytes", 90, "Bytes"), ("state", 90, "State"),
        ):
            self.an_tree.heading(col, text=text)
            self.an_tree.column(col, width=width, anchor="w")
        self.an_tree.pack(fill="both", expand=True, padx=10)

        log_frame = ttk.Frame(tab, padding=(10, 6))
        log_frame.pack(fill="both", expand=True)
        self.an_log = tk.Text(log_frame, height=7, bg=PANEL, fg=MUTED, insertbackground=TEXT,
                              relief="flat", font=("TkFixedFont", 9), state="disabled")
        self.an_log.pack(fill="both", expand=True)

    # -- shadow zip tab ---------------------------------------------------- #

    def _build_shadow(self) -> None:
        tab = self.shadow_tab
        frame = ttk.Frame(tab, padding=(12, 10))
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Sub-Zero (Shadow Zip) by AArpotech1 — snapshot a Linux volume "
                              "and compress it with 7z/zip.",
                  style="Muted.TLabel").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        self.sz_vars: dict[str, tk.StringVar] = {}
        fields = [
            ("backend", "Backend", "lvm / btrfs / zfs / part"),
            ("source", "Source", "vg/lv, btrfs path, pool/dataset or /dev/sdXN"),
            ("output", "Output archive", "/backups/root.7z or .zip"),
            ("format", "Format", "7z"),
            ("level", "Level 1-9", "5"),
            ("volumes", "Split volumes", "e.g. 4g (optional)"),
            ("disk", "Whole disk", "/dev/sdz (optional)"),
            ("lvm_size", "LVM snapshot size", "e.g. 5G (optional)"),
        ]
        row = 1
        for key, label, hint in fields:
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            var = tk.StringVar(value={"format": "7z", "level": "5"}.get(key, ""))
            self.sz_vars[key] = var
            entry = ttk.Entry(frame, textvariable=var, width=48)
            entry.grid(row=row, column=1, sticky="ew", padx=6, pady=3)
            ttk.Label(frame, text=hint, style="Muted.TLabel").grid(row=row, column=2, sticky="w")
            row += 1
        ttk.Button(frame, text="Browse…", command=self._sz_browse).grid(row=3, column=3, padx=4)

        self.sz_execute = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            frame, text="Execute for real (needs root and 7z; otherwise prints the plan)",
            variable=self.sz_execute,
        ).grid(row=row, column=1, sticky="w", pady=6)
        row += 1
        ttk.Button(frame, text="Run Sub-Zero", style="Accent.TButton",
                   command=self._run_shadow).grid(row=row, column=1, sticky="w")
        row += 1
        self.sz_output = tk.Text(frame, height=16, bg=PANEL, fg=TEXT, relief="flat",
                                 font=("TkFixedFont", 9), insertbackground=TEXT)
        self.sz_output.grid(row=row, column=0, columnspan=4, sticky="nsew", pady=(8, 0))
        frame.rowconfigure(row, weight=1)
        frame.columnconfigure(1, weight=1)

    # -- task handling ----------------------------------------------------- #

    def _add_from_entry(self) -> None:
        text = self.url_entry.get().strip()
        if not text:
            return
        self.url_entry.delete(0, "end")
        urls = [u for u in text.split() if u.lower().startswith(("http://", "https://"))]
        if not urls and text:
            urls = ["https://" + text]
        self.add_urls(urls)

    def add_urls(self, urls: list[str]) -> None:
        download_dir = Path(self.config.get("download_dir"))
        download_dir.mkdir(parents=True, exist_ok=True)
        for url in urls:
            self._known_download_urls.add(url)
            name = default_filename(url)
            dest = download_dir / name
            stem, suffix = dest.stem, dest.suffix
            counter = 1
            while any(t.dest == str(dest) for t in self.tasks):
                dest = download_dir / f"{stem} ({counter}){suffix}"
                counter += 1
            task = Task(self, url, str(dest))
            self.tasks.append(task)
            task.row = DownloadRow(self.list_frame, task)
            task.row.pack(fill="x", pady=5)
            task.start()
        self._queue_dirty = True
        self._update_status()

    def _add_local_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Files to upload to the Arpotec server")
        if not paths:
            return
        download_dir = Path(self.config.get("download_dir"))
        download_dir.mkdir(parents=True, exist_ok=True)
        for path in paths:
            dest = download_dir / os.path.basename(path)
            url = Path(path).as_uri()
            task = Task(self, url, str(dest))
            if os.path.abspath(path) != os.path.abspath(dest):
                try:
                    import shutil

                    shutil.copy2(path, dest)
                except OSError as exc:
                    messagebox.showerror("Get More", f"Cannot copy {path}: {exc}")
                    continue
            self.tasks.append(task)
            task.row = DownloadRow(self.list_frame, task)
            task.row.pack(fill="x", pady=5)
            task.dl._total = os.path.getsize(dest) if os.path.exists(dest) else None
            task.dl._status = "complete"
            task.dl._digest = sha256_file(dest) if os.path.exists(dest) else None
            task.upload_status = "ready to upload"
        self._queue_dirty = True

    def upload_task(self, task: Task) -> None:
        url = self.config.get("upload_url")
        if not url:
            messagebox.showinfo(
                "Get More",
                "No Arpotec server configured. Open Settings and enter the upload address.",
            )
            return
        if not os.path.exists(task.dest):
            messagebox.showerror("Get More", "The downloaded file is gone.")
            return

        task.upload_status = "uploading to Arpotec…"

        def worker() -> None:
            try:
                result = upload_file(
                    task.dest,
                    url,
                    token=self.config.get("upload_token") or None,
                    method=self.config.get("upload_method", "POST"),
                )
                if os.path.exists(task.dl.receipt_path):
                    write_upload_receipt(task.dl.receipt_path, result)
                task.upload_status = f"✓ uploaded to Arpotec (HTTP {result['status']})"
            except UploadError as exc:
                task.upload_status = f"✗ upload failed: {exc}"
            except Exception as exc:  # noqa: BLE001
                task.upload_status = f"✗ upload failed: {type(exc).__name__}: {exc}"

        threading.Thread(target=worker, daemon=True).start()

    def _apply_bw(self) -> None:
        try:
            kbps = max(0, int(float(self.bw_var.get() or 0)))
        except ValueError:
            kbps = 0
        self.config.set("bandwidth_kbps", kbps)
        self.limiter.set_rate(kbps * 1024.0)
        self.config.save()

    def _apply_segments(self) -> None:
        try:
            segs = max(1, min(16, int(self.seg_var.get() or 4)))
        except ValueError:
            segs = 4
        self.config.set("segments", segs)
        self.config.save()

    def _pause_all(self) -> None:
        for task in self.tasks:
            task.pause()

    def _resume_all(self) -> None:
        for task in self.tasks:
            snap = task.dl.snapshot()
            if snap["status"] in ("paused", "error", "queued"):
                task.start()

    def _clear_finished(self) -> None:
        keep: list[Task] = []
        for task in self.tasks:
            if task.row and task.dl.snapshot()["status"] in ("complete", "cancelled"):
                task.row.destroy()
            else:
                keep.append(task)
        self.tasks = keep
        self._queue_dirty = True

    def _remove_task(self, task: Task) -> None:
        if task.row:
            task.row.destroy()
        self.tasks = [t for t in self.tasks if t is not task]

    # -- clipboard link catcher -------------------------------------------- #

    def _build_clipboard_prompt(self) -> None:
        """Hidden bar at the bottom of the window that offers a copied link."""
        self.clip_bar = tk.Frame(
            self.clip_holder, bg=PANEL, highlightbackground=ACCENT, highlightthickness=1
        )
        self.clip_label = tk.Label(
            self.clip_bar, text="", bg=PANEL, fg=TEXT, font=FONT, anchor="w"
        )
        self.clip_label.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        self.clip_remember_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            self.clip_bar, text="Remember for this session", variable=self.clip_remember_var,
            bg=PANEL, fg=MUTED, activebackground=PANEL, activeforeground=TEXT,
            selectcolor=PANEL2, highlightthickness=0, font=FONT,
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            self.clip_bar, text="Add to queue", command=self._clip_add, bg=ACCENT, fg=BG,
            activebackground=ACCENT2, activeforeground=BG, relief="flat", font=FONT_BOLD, padx=10,
        ).pack(side="left", padx=4, pady=6)
        tk.Button(
            self.clip_bar, text="Ignore", command=self._clip_ignore, bg=PANEL2, fg=TEXT,
            activebackground=ERR, activeforeground=BG, relief="flat", font=FONT, padx=10,
        ).pack(side="left", padx=(4, 12), pady=6)

    def _clipboard_text(self) -> str | None:
        try:
            return self.clipboard_get(type="UTF8_STRING")
        except tk.TclError:
            pass
        try:
            return self.clipboard_get()
        except tk.TclError:
            return None

    def _clip_seed(self) -> None:
        """Remember what is already on the clipboard so it is not offered at launch."""
        self.clipcat.note_seen(self._clipboard_text())

    def _poll_clipboard(self) -> None:
        try:
            known = self._known_download_urls | {t.url for t in self.tasks}
            result = self.clipcat.poll(self._clipboard_text(), known)
            if result:
                action, url = result
                if action == "auto_add":
                    self._clip_queue(url)
                elif action == "offer":
                    self._show_clip_offer(url)
        finally:
            self.after(500, self._poll_clipboard)

    def _clip_queue(self, url: str) -> None:
        self._known_download_urls.add(url)
        self.add_urls([url])
        self.analyzer.note(f"clipboard: queued {url}")

    def _show_clip_offer(self, url: str) -> None:
        self._clip_offer = url
        shown = url if len(url) <= 88 else url[:85] + "…"
        self.clip_label.configure(text=f"Copied link: {shown}")
        self.clip_remember_var.set(False)
        if not self.clip_bar.winfo_ismapped():
            self.clip_bar.pack(fill="x", padx=8, pady=(0, 6))

    def _hide_clip_offer(self) -> None:
        self._clip_offer = None
        if self.clip_bar.winfo_ismapped():
            self.clip_bar.pack_forget()

    def _clip_add(self) -> None:
        url = self._clip_offer
        remember = bool(self.clip_remember_var.get())
        self._hide_clip_offer()
        if url:
            if remember:
                self.clipcat.remember_choice(True)
            self._clip_queue(url)

    def _clip_ignore(self) -> None:
        remember = bool(self.clip_remember_var.get())
        self._hide_clip_offer()
        if remember:
            self.clipcat.remember_choice(False)

    # -- link browser ------------------------------------------------------ #

    def _fetch_links(self) -> None:
        url = self.link_entry.get().strip()
        if not url:
            return
        self.link_title.configure(text=f"Scanning {url} …")

        def worker() -> None:
            try:
                title, links = fetch_links(url)
                self._link_results.append(("ok", f"{title} — {len(links)} links"))
                self._all_links = links
            except Exception as exc:  # noqa: BLE001
                self._link_results.append(("err", f"Cannot scan page: {exc}"))
                self._all_links = []

        threading.Thread(target=worker, daemon=True).start()

    def _refill_links(self) -> None:
        self.link_list.delete(0, "end")
        for link in self._all_links:
            if self.media_only_var.get() and not is_media_link(link):
                continue
            self.link_list.insert("end", link)

    def _add_selected_links(self) -> None:
        selected = [self.link_list.get(i) for i in self.link_list.curselection()]
        if not selected:
            messagebox.showinfo("Get More", "Select one or more links first.")
            return
        self.add_urls(selected)

    # -- shadow zip -------------------------------------------------------- #

    def _sz_browse(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Output archive", defaultextension=".7z",
            filetypes=[("7z archive", "*.7z"), ("zip archive", "*.zip")],
        )
        if path:
            self.sz_vars["output"].set(path)

    def _run_shadow(self) -> None:
        if not is_linux():
            self.sz_output.insert("end", "Sub-Zero snapshots Linux volumes; on Windows it can "
                                        "still print the command plan.\n")
        backend = self.sz_vars["backend"].get().strip()
        if backend not in ("lvm", "btrfs", "zfs", "part"):
            messagebox.showerror("Get More", "Backend must be lvm, btrfs, zfs or part.")
            return
        execute = bool(self.sz_execute.get())
        missing = missing_tools(execute)
        if missing:
            self.sz_output.insert(
                "end", f"Missing tools: {', '.join(missing)} — install p7zip-full/7zip or uncheck Execute.\n"
            )
            return
        try:
            level = int(self.sz_vars["level"].get() or 5)
        except ValueError:
            level = 5
        args = build_args(
            backend,
            self.sz_vars["source"].get().strip(),
            self.sz_vars["output"].get().strip(),
            fmt=self.sz_vars["format"].get().strip() or "7z",
            level=level,
            volumes=self.sz_vars["volumes"].get(),
            disk=self.sz_vars["disk"].get(),
            lvm_size=self.sz_vars["lvm_size"].get(),
            dry_run=not execute,
        )
        self.sz_output.insert("end", f"$ subzero {' '.join(args)}\n")
        self.sz_output.see("end")

        def on_output(line: str) -> None:
            self.after(0, self._append_shadow_output, line)

        def on_done(code: int, message: str) -> None:
            self.after(0, self._append_shadow_output, message)

        run_subzero(args, on_output, on_done)

    def _append_shadow_output(self, line: str) -> None:
        self.sz_output.insert("end", line + "\n")
        self.sz_output.see("end")

    # -- packet analyzer --------------------------------------------------- #

    def _export_packets(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Export packet log", defaultextension=".json",
            filetypes=[("JSON", "*.json"), ("Text", "*.txt")],
        )
        if not path:
            return
        fmt = "json" if path.lower().endswith(".json") else "txt"
        self.analyzer.export(path, fmt)
        messagebox.showinfo("Get More", f"Packet log exported to {path}")

    def _refresh_analyzer(self) -> None:
        stats = self.analyzer.stats()
        self.an_conn_lbl.configure(
            text=f"connections {stats['connections']} · active {stats['active']} · "
                 f"↓ {human_bytes(stats['bytes_in'])} ↑ {human_bytes(stats['bytes_out'])} · "
                 f"peak {human_speed(stats['peak_bps'])}"
        )
        # Throughput graph
        canvas = self.an_canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 300)
        height = 110
        history = stats["history"]
        peak = max(history) if history else 1.0
        if peak <= 0:
            peak = 1.0
        bar_w = width / 120
        for i, value in enumerate(history[-120:]):
            h = int((value / peak) * (height - 20))
            x0 = i * bar_w
            canvas.create_rectangle(
                x0, height - h, x0 + max(bar_w - 1, 1), height, fill=ACCENT, outline=""
            )
        canvas.create_text(
            10, 12, anchor="w", text=f"peak {human_speed(peak)}", fill=MUTED,
            font=("TkFixedFont", 9),
        )

        # Connection table, refreshed once a second.
        now = time.monotonic()
        if now - self._analyzer_last_table >= 1.0:
            self._analyzer_last_table = now
            for item in self.an_tree.get_children():
                self.an_tree.delete(item)
            for conn in self.analyzer.connections()[-200:]:
                state = "open" if conn["closed"] is None else (conn["note"] or "closed")
                self.an_tree.insert(
                    "", "end",
                    values=(
                        conn["id"], conn["method"], conn["url"], conn["status"] or "-",
                        human_bytes(conn["bytes"]), state,
                    ),
                )

        events = self.analyzer.events()
        if len(events) != self._analyzer_last_events:
            self.an_log.configure(state="normal")
            self.an_log.delete("1.0", "end")
            for ev in events[-200:]:
                conn = f"#{ev['connection']}" if ev["connection"] is not None else " "
                self.an_log.insert("end", f"[{ev['time']}] {conn} {ev['kind']}: {ev['message']}\n")
            self.an_log.configure(state="disabled")
            self.an_log.see("end")
            self._analyzer_last_events = len(events)

    # -- settings ---------------------------------------------------------- #

    def open_settings(self) -> None:
        win = tk.Toplevel(self)
        win.title("Settings — Get More")
        win.configure(bg=BG)
        win.geometry("560x520")
        ttk.Label(win, text="Settings", style="Muted.TLabel").pack(anchor="w", padx=14, pady=(12, 2))
        form = ttk.Frame(win, padding=12)
        form.pack(fill="both", expand=True)

        def add_field(row: int, label: str, key: str, secret: bool = False):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=str(self.config.get(key)))
            entry = ttk.Entry(form, textvariable=var, width=44)
            if secret:
                entry.configure(show="•")
            entry.grid(row=row, column=1, sticky="ew", padx=6, pady=4)
            return var

        dl_var = add_field(0, "Download folder", "download_dir")
        ttk.Button(form, text="Browse…", command=lambda: dl_var.set(
            filedialog.askdirectory(initialdir=dl_var.get() or str(Path.home()) or "/")
            or dl_var.get())).grid(row=0, column=2)
        url_var = add_field(1, "Arpotec upload URL", "upload_url")
        token_var = add_field(2, "Arpotec API token", "upload_token", secret=True)
        method_var = add_field(3, "Upload method (POST/PUT)", "upload_method")
        repo_var = add_field(4, "Update repo (owner/name)", "update_repo")
        links = self.release_links()
        ttk.Label(form, text=f"Releases: {links['latest']}", style="Muted.TLabel").grid(
            row=8, column=1, sticky="w", pady=(2, 0)
        )

        auto_upload = tk.BooleanVar(value=bool(self.config.get("auto_upload")))
        ttk.Checkbutton(form, text="Upload every finished download automatically",
                        variable=auto_upload).grid(row=5, column=1, sticky="w", pady=4)
        auto_resume = tk.BooleanVar(value=bool(self.config.get("auto_resume")))
        ttk.Checkbutton(form, text="Auto-resume unfinished downloads on startup",
                        variable=auto_resume).grid(row=6, column=1, sticky="w", pady=4)
        auto_update = tk.BooleanVar(value=bool(self.config.get("auto_update")))
        ttk.Checkbutton(form, text="Check GitHub for updates on startup",
                        variable=auto_update).grid(row=7, column=1, sticky="w", pady=4)
        form.columnconfigure(1, weight=1)

        def save() -> None:
            self.config.set("download_dir", dl_var.get().strip())
            self.config.set("upload_url", url_var.get().strip())
            self.config.set("upload_token", token_var.get().strip())
            self.config.set("upload_method", (method_var.get().strip() or "POST").upper())
            self.config.set("update_repo", repo_var.get().strip())
            self.config.set("auto_upload", bool(auto_upload.get()))
            self.config.set("auto_resume", bool(auto_resume.get()))
            self.config.set("auto_update", bool(auto_update.get()))
            self.config.save()
            win.destroy()

        ttk.Button(win, text="Save", style="Accent.TButton", command=save).pack(pady=10)

    # -- auto-update ------------------------------------------------------- #

    def release_links(self) -> dict[str, str]:
        repo = self.config.get("update_repo") or "aarpotech1/GetMore"
        return {
            "releases": f"https://github.com/{repo}/releases",
            "latest": f"https://github.com/{repo}/releases/latest",
            "repo": f"https://github.com/{repo}",
            "api": f"https://api.github.com/repos/{repo}/releases/latest",
        }

    def open_updates(self) -> None:
        """Update links: where to download new builds and a one-tap check."""
        import webbrowser

        links = self.release_links()
        win = tk.Toplevel(self)
        win.title("Updates — Get More")
        win.configure(bg=BG)
        win.geometry("520x360")
        frame = ttk.Frame(win, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"Get More v{VERSION}", font=FONT_BOLD).pack(anchor="w")
        ttk.Label(frame, text=f"by {AUTHOR}", style="Muted.TLabel").pack(anchor="w", pady=(0, 12))

        for label, key in (
            ("Latest release", "latest"),
            ("All releases", "releases"),
            ("Source repository", "repo"),
        ):
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label, width=18).pack(side="left")
            link = tk.Label(
                row, text=links[key], bg=BG, fg=ACCENT, cursor="hand2",
                font=("TkFixedFont", 9), anchor="w",
            )
            link.pack(side="left", fill="x", expand=True)
            link.bind("<Button-1>", lambda e, url=links[key]: webbrowser.open(url))

        self.update_status_label = ttk.Label(frame, text="", style="Muted.TLabel", wraplength=470)
        self.update_status_label.pack(anchor="w", pady=(12, 4))
        ttk.Button(frame, text="Check for updates now", style="Accent.TButton",
                   command=self._check_now).pack(anchor="w", pady=6)

    def _check_now(self) -> None:
        repo = self.config.get("update_repo")
        self.update_status_label.configure(text="asking GitHub for the latest release…")

        def worker() -> None:
            info = updater.check_for_update(repo)
            if info:
                self.after(0, self._offer_update, info)
                self.after(0, lambda: self.update_status_label.configure(
                    text=f"Version {info['version']} is available."))
            else:
                self.after(0, lambda: self.update_status_label.configure(
                    text=f"You are on the newest version ({VERSION})."))

        threading.Thread(target=worker, daemon=True).start()

    def _auto_update_check(self) -> None:
        if not self.config.get("auto_update"):
            return
        repo = self.config.get("update_repo")

        def worker() -> None:
            info = updater.check_for_update(repo)
            if info:
                self.after(0, self._offer_update, info)

        threading.Thread(target=worker, daemon=True).start()

    def _offer_update(self, info: dict) -> None:
        if not messagebox.askyesno(
            "Get More — update available",
            f"Version {info['version']} is available (you have {VERSION}).\n\n"
            f"{info.get('notes', '')[:400]}\n\nDownload and install it now?",
        ):
            return
        self.status_label.configure(text=f"downloading update {info['version']}…")

        def worker() -> None:
            try:
                path = updater.download_update(info["url"])
                if updater.apply_update(path):
                    self.after(0, self._quit_for_update)
                else:
                    self.after(0, lambda: messagebox.showinfo(
                        "Get More", f"Update downloaded to {path}. Install it manually."))
            except Exception as exc:  # noqa: BLE001
                self.after(0, lambda: messagebox.showerror("Get More", f"Update failed: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _quit_for_update(self) -> None:
        self._on_close()
        self.destroy()

    # -- persistence and lifecycle ----------------------------------------- #

    def _restore_queue(self) -> None:
        if not self.config.get("auto_resume"):
            return
        loaded = self.config.load_queue()
        seen = {item["dest"] for item in loaded if item.get("dest")}
        # Pick up downloads interrupted by a crash: their checkpoint files remain.
        download_dir = Path(self.config.get("download_dir"))
        if download_dir.is_dir():
            for state_file in download_dir.glob("*" + ".gmore.json"):
                dest = str(state_file)[: -len(".gmore.json")]
                if dest in seen:
                    continue
                try:
                    import json

                    with open(state_file, "r", encoding="utf-8") as fh:
                        url = json.load(fh).get("url")
                except (OSError, ValueError):
                    continue
                if url:
                    loaded.append({"url": url, "dest": dest})
        for item in loaded:
            url, dest = item.get("url"), item.get("dest") or str(
                Path(self.config.get("download_dir")) / default_filename(item["url"])
            )
            task = Task(self, url, dest)
            self.tasks.append(task)
            task.row = DownloadRow(self.list_frame, task)
            task.row.pack(fill="x", pady=5)
            task.start()

    def _save_queue(self) -> None:
        items = [
            {"url": t.url, "dest": t.dest}
            for t in self.tasks
            if t.dl.snapshot()["status"] not in ("complete", "cancelled")
        ]
        try:
            self.config.save_queue(items)
        except OSError:
            pass

    def _update_status(self) -> None:
        active = sum(1 for t in self.tasks if t.alive())
        total = len(self.tasks)
        if active:
            self.status_label.configure(text=f"{active} active · {total} in queue")
        else:
            self.status_label.configure(text=f"idle · {total} in queue · deep space is quiet")

    def _tick(self) -> None:
        self.analyzer.sample()
        overall_done = 0
        overall_total = 0
        overall_speed = 0.0
        now = time.monotonic()
        for task in list(self.tasks):
            snap = task.dl.snapshot()
            dt = max(now - task.last_time, 1e-3)
            delta = snap["done"] - task.last_done
            instant = delta / dt if delta > 0 else 0.0
            task.speed = instant if task.speed == 0 else task.speed * 0.7 + instant * 0.3
            if snap["status"] not in ("downloading", "retrying"):
                task.speed = 0.0
            overall_speed += task.speed
            task.last_done = snap["done"]
            task.last_time = now
            if snap["total"]:
                overall_done += snap["done"]
                overall_total += snap["total"]

            status = snap["status"]
            if status == "complete" and not task.upload_status and self.config.get("auto_upload"):
                self.upload_task(task)
            if status == "error" and task.row and snap.get("error"):
                self.analyzer.note(f"{snap['name']}: {snap['error']}")
            if task.row:
                task.row.refresh(snap, task.speed)

        self._draw_speed_chart(overall_speed)
        self.overall_bar.configure(
            value=min(1000, int(overall_done * 1000 / overall_total)) if overall_total else 0
        )
        if self._queue_dirty:
            self._queue_dirty = False
            self._save_queue()
        self._update_status()
        self._drain_link_results()
        self._refresh_analyzer()
        self.after(200, self._tick)

    def _draw_speed_chart(self, speed: float) -> None:
        """Live download speed chart: overall bytes/s over the last ~24 seconds."""
        self._speed_history.append(speed)
        if len(self._speed_history) > 120:
            del self._speed_history[: len(self._speed_history) - 120]
        self._speed_peak = max(max(self._speed_history), 1.0)

        canvas = self.speed_canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 300)
        height = 64
        peak = self._speed_peak * 1.1
        bar_w = width / 120.0
        for i, value in enumerate(self._speed_history):
            h = int((value / peak) * (height - 14))
            if h <= 0:
                continue
            x0 = i * bar_w
            colour = ACCENT if value >= self._speed_peak * 0.6 else ACCENT2
            canvas.create_rectangle(
                x0, height - h, x0 + max(bar_w - 1, 1), height, fill=colour, outline=""
            )
        canvas.create_line(0, height - 1, width, height - 1, fill=PANEL2)
        canvas.create_text(
            8, 10, anchor="w", text=f"speed {human_speed(speed)} · peak {human_speed(self._speed_peak)}",
            fill=TEXT, font=("TkFixedFont", 9),
        )

    def _drain_link_results(self) -> None:
        while self._link_results:
            kind, message = self._link_results.pop(0)
            self.link_title.configure(text=message)
            self._refill_links()

    def _on_close(self) -> None:
        self._apply_bw()
        self._apply_segments()
        self._save_queue()
        for task in self.tasks:
            task.dl.pause()
        self.destroy()


def main() -> int:
    app = App()
    app.mainloop()
    return 0
