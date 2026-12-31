"""GUI helpers for Phase 2: themes, fonts, media library tab and player tab."""

from __future__ import annotations

import os
import stat as stat_module
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .exceptions import MVDError
from .player import MediaPlayer, SPEEDS, player_available

PALETTES: Dict[str, Dict[str, str]] = {
    "light": {
        "bg": "#f5f7fb", "fg": "#172033", "card": "#ffffff", "line": "#dde3ee",
        "accent": "#3557d6", "select": "#dbe4ff", "muted": "#5d6879", "bad": "#b3261e",
    },
    "dark": {
        "bg": "#0f1420", "fg": "#e7edf8", "card": "#171e2e", "line": "#2a3549",
        "accent": "#7d9bff", "select": "#2b3a5e", "muted": "#9aa8c0", "bad": "#ff7b72",
    },
}

PERSIAN_FONTS = ("Vazirmatn", "Vazir", "IRANSans", "Sahel", "Tahoma", "Segoe UI", "DejaVu Sans")


def system_theme() -> str:
    """Return ``dark`` or ``light`` from the operating system setting."""
    try:
        if sys.platform == "darwin":
            completed = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=2,
            )
            return "dark" if completed.stdout.strip().lower() == "dark" else "light"
        if sys.platform == "win32":
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(value) == 1 else "dark"
    except Exception:
        pass
    return "light"


def resolve_theme(name: Optional[str]) -> str:
    """Turn ``light``, ``dark`` or ``system`` into a concrete palette name."""
    value = str(name or "system").strip().lower()
    if value in PALETTES:
        return value
    if value == "system":
        chosen = system_theme()
        return chosen if chosen in PALETTES else "light"
    return "light"


def palette_for(name: Optional[str]) -> Dict[str, str]:
    return dict(PALETTES[resolve_theme(name)])


def choose_font(root: Any, preferred: Optional[str] = None) -> str:
    """Pick a Persian-capable font that exists on this system."""
    try:
        from tkinter import font as tkfont

        families = set(tkfont.families(root))
    except Exception:
        return preferred or "Tahoma"
    candidates = ([preferred] if preferred else []) + list(PERSIAN_FONTS)
    for family in candidates:
        if family and family in families:
            return str(family)
    return "TkDefaultFont"


def apply_theme(
    root: Any,
    style: Any,
    *,
    theme: Optional[str] = None,
    font_size: Optional[int] = None,
    font_family: Optional[str] = None,
) -> Dict[str, str]:
    """Apply a light, dark or system theme and font size to the Tk window."""
    palette = palette_for(theme)
    size = max(7, min(24, int(font_size or 10)))
    family = choose_font(root, font_family)
    try:
        root.configure(bg=palette["bg"])
        root.option_add("*Font", (family, size))
        root.option_add("*TCombobox*Listbox.background", palette["card"])
        root.option_add("*TCombobox*Listbox.foreground", palette["fg"])
        if style is not None:
            try:
                style.configure(
                    ".", background=palette["bg"], foreground=palette["fg"], font=(family, size),
                    fieldbackground=palette["card"],
                )
                style.configure("TFrame", background=palette["bg"])
                style.configure("TLabel", background=palette["bg"], foreground=palette["fg"])
                style.configure("TLabelframe", background=palette["bg"], foreground=palette["fg"])
                style.configure("TLabelframe.Label", background=palette["bg"], foreground=palette["fg"])
                style.configure("TButton", background=palette["card"], foreground=palette["fg"], padding=(8, 4))
                style.map("TButton", background=[("active", palette["select"])])
                style.configure("Accent.TButton", background=palette["accent"], foreground="#ffffff")
                style.map("Accent.TButton", background=[("active", palette["accent"])])
                style.configure("TCheckbutton", background=palette["bg"], foreground=palette["fg"])
                style.configure("TRadiobutton", background=palette["bg"], foreground=palette["fg"])
                style.configure("TNotebook", background=palette["bg"], borderwidth=0)
                style.configure(
                    "TNotebook.Tab", background=palette["card"], foreground=palette["fg"],
                    padding=(10, 5),
                )
                style.map("TNotebook.Tab", background=[("selected", palette["select"])])
                style.configure(
                    "Treeview", background=palette["card"], fieldbackground=palette["card"],
                    foreground=palette["fg"], rowheight=max(24, size * 2 + 4),
                )
                style.configure("Treeview.Heading", background=palette["bg"], foreground=palette["fg"])
                style.map("Treeview", background=[("selected", palette["select"])], foreground=[("selected", palette["fg"])])
                style.configure(
                    "TEntry", fieldbackground=palette["card"], foreground=palette["fg"],
                )
                style.configure(
                    "TCombobox", fieldbackground=palette["card"], foreground=palette["fg"],
                    background=palette["card"],
                )
            except Exception:
                pass
        for widget_name in ("Text", "Listbox"):
            try:
                root.option_add(f"*{widget_name}.background", palette["card"])
                root.option_add(f"*{widget_name}.foreground", palette["fg"])
                root.option_add(f"*{widget_name}.insertBackground", palette["fg"])
            except Exception:
                pass
    except Exception:
        pass
    return palette


def open_in_file_manager(path: str) -> bool:
    """Show a file or folder in the system file manager."""
    target = Path(path).expanduser()
    if not target.exists():
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R" if target.is_file() else str(target)])
        elif sys.platform == "win32":
            if target.is_file():
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            folder = target if target.is_dir() else target.parent
            subprocess.Popen(["xdg-open", str(folder)])
        return True
    except Exception:
        return False


def make_player_tab(notebook: Any, root: Any, config: Any, lang: str = "en") -> Dict[str, Any]:
    """Create the built-in player tab.  Returns a small controller dict."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    tab = ttk.Frame(notebook, padding=10)
    notebook.add(tab, text="Player")
    ctrl: Dict[str, Any] = {"tab": tab, "player": None}

    available = player_available()
    if not available:
        hint = (
            "ffplay was not found. Install ffmpeg with ffplay (for example: brew install ffmpeg, "
            "apt install ffmpeg). Playback buttons need ffplay."
        )
        ttk.Label(tab, text=hint, wraplength=820).pack(anchor="w", pady=6)
    else:
        ttk.Label(tab, text=f"Player engine: ffplay ({available})", wraplength=820).pack(anchor="w", pady=(0, 6))

    file_var = tk.StringVar(value="")
    subtitle_var = tk.StringVar(value="")
    speed_var = tk.StringVar(value="1.0")
    volume_var = tk.IntVar(value=80)
    seek_var = tk.StringVar(value="0")
    status_var = tk.StringVar(value="Ready.")

    file_row = ttk.Frame(tab)
    file_row.pack(fill="x", pady=3)
    ttk.Label(file_row, text="File").pack(side="left")
    ttk.Entry(file_row, textvariable=file_var).pack(side="left", fill="x", expand=True, padx=6)
    ttk.Button(file_row, text="Browse...", command=lambda: choose_file()).pack(side="left")

    sub_row = ttk.Frame(tab)
    sub_row.pack(fill="x", pady=3)
    ttk.Label(sub_row, text="Subtitle").pack(side="left")
    ttk.Entry(sub_row, textvariable=subtitle_var).pack(side="left", fill="x", expand=True, padx=6)
    ttk.Button(sub_row, text="Choose...", command=lambda: choose_subtitle()).pack(side="left")

    controls = ttk.Frame(tab)
    controls.pack(fill="x", pady=6)
    player = MediaPlayer(on_state=lambda state: _player_state(state))
    ctrl["player"] = player

    def _player_state(state: Dict[str, Any]) -> None:
        text = "Playing" if state.get("running") else "Stopped"
        if state.get("paused"):
            text = "Paused"
        if state.get("error"):
            text = str(state["error"])
        root.after(0, lambda: status_var.set(text))

    def choose_file() -> None:
        initial = str(Path(file_var.get()).expanduser().parent) if file_var.get() else str(Path(config.get("output_dir") or ".").expanduser())
        path = filedialog.askopenfilename(
            initialdir=initial,
            filetypes=[("Media", "*.mp4 *.mkv *.webm *.mov *.avi *.mp3 *.m4a *.aac *.wav *.flac *.ogg *.opus"), ("All files", "*.*")],
        )
        if path:
            file_var.set(path)

    def choose_subtitle() -> None:
        path = filedialog.askopenfilename(
            filetypes=[("Subtitles", "*.srt *.vtt *.ass *.ssa"), ("All files", "*.*")]
        )
        if path:
            subtitle_var.set(path)

    def play(start: Optional[float] = None) -> None:
        path = file_var.get().strip()
        if not path:
            messagebox.showinfo("MediaVault", "Choose a media file first.")
            return
        try:
            start_value = float(seek_var.get() or "0") if start is None else float(start)
        except ValueError:
            start_value = 0.0
        try:
            player.play(
                path, start=start_value, speed=float(speed_var.get() or "1.0"),
                volume=int(volume_var.get() or 80), fullscreen=False,
                subtitle=subtitle_var.get().strip() or None,
            )
        except MVDError as exc:
            status_var.set(str(exc))
            messagebox.showerror("MediaVault", str(exc))

    def stop() -> None:
        player.stop()
        status_var.set("Stopped.")

    def toggle_pause() -> None:
        if not player.pause():
            if player.running:
                status_var.set(str(player.options.get("error") or "Pause is not supported on this system."))

    def fullscreen() -> None:
        if not player.current_file:
            status_var.set("Play a file first.")
            return
        player.set_fullscreen(not player.options.get("fullscreen"))

    def apply_speed() -> None:
        if player.current_file:
            player.set_speed(float(speed_var.get() or "1.0"))

    def apply_subtitle() -> None:
        if not player.current_file:
            return
        try:
            player.set_subtitle(subtitle_var.get().strip() or None)
        except MVDError as exc:
            status_var.set(str(exc))

    def seek_by(delta: float) -> None:
        try:
            current = float(seek_var.get() or "0")
        except ValueError:
            current = 0.0
        target = max(0.0, current + delta)
        seek_var.set(f"{target:.1f}")
        if player.current_file:
            player.seek(target)

    ttk.Button(controls, text="Play", style="Accent.TButton", command=play).pack(side="left")
    ttk.Button(controls, text="Pause / Continue", command=toggle_pause).pack(side="left", padx=4)
    ttk.Button(controls, text="Stop", command=stop).pack(side="left", padx=4)
    ttk.Button(controls, text="Fullscreen", command=fullscreen).pack(side="left", padx=4)
    ttk.Button(controls, text="-30s", command=lambda: seek_by(-30)).pack(side="left", padx=4)
    ttk.Button(controls, text="-10s", command=lambda: seek_by(-10)).pack(side="left", padx=4)
    ttk.Button(controls, text="+10s", command=lambda: seek_by(10)).pack(side="left", padx=4)

    options = ttk.Frame(tab)
    options.pack(fill="x", pady=4)
    ttk.Label(options, text="Start at (s)").pack(side="left")
    ttk.Entry(options, textvariable=seek_var, width=8).pack(side="left", padx=(4, 12))
    ttk.Label(options, text="Speed").pack(side="left")
    speed_box = ttk.Combobox(options, textvariable=speed_var, values=[str(speed) for speed in SPEEDS], width=6)
    speed_box.pack(side="left", padx=(4, 4))
    speed_box.bind("<<ComboboxSelected>>", lambda event: apply_speed())
    ttk.Label(options, text="Volume").pack(side="left", padx=(12, 4))
    ttk.Scale(options, from_=0, to=100, variable=volume_var, orient="horizontal", length=140).pack(side="left")
    ttk.Button(options, text="Apply subtitle", command=apply_subtitle).pack(side="left", padx=(12, 0))

    ttk.Label(tab, textvariable=status_var, wraplength=900).pack(anchor="w", pady=(8, 0))
    ttk.Label(
        tab,
        text="Video opens in the ffplay window. Pause uses process signals on macOS and Linux; on Windows use Stop.",
        wraplength=900,
    ).pack(anchor="w", pady=(4, 0))

    def play_external(path: str, subtitle: Optional[str] = None) -> None:
        file_var.set(path)
        if subtitle:
            subtitle_var.set(subtitle)
        seek_var.set("0")
        play(0.0)

    ctrl.update({"play_file": play_external, "stop": stop, "player": player, "file_var": file_var})
    return ctrl


def make_library_tab(
    notebook: Any,
    root: Any,
    config: Any,
    lang: str = "en",
    *,
    on_play: Optional[Callable[[str], None]] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Create the visual media library tab backed by SQLite."""
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk

    tab = ttk.Frame(notebook, padding=10)
    notebook.add(tab, text="Library")
    state: Dict[str, Any] = {"library": None, "items": {}, "view": "list"}

    def status(message: str) -> None:
        if log:
            log(message)
        else:
            root.after(0, lambda: status_var.set(message))

    def get_library() -> Any:
        if state["library"] is None:
            from .db import open_database
            from .library import MediaLibrary

            db = open_database(os.environ.get("MVD_DB_PATH") or None, migrate=True)
            folder = config.get("library_dir") or config.get("output_dir") or "."
            state["library"] = MediaLibrary(db, folder)
        return state["library"]

    top = ttk.Frame(tab)
    top.pack(fill="x", pady=(0, 6))
    ttk.Label(top, text="Search").pack(side="left")
    query_var = tk.StringVar(value="")
    ttk.Entry(top, textvariable=query_var, width=32).pack(side="left", padx=6)
    query_var.trace_add("write", lambda *args: root.after(250, refresh))
    ttk.Button(top, text="Scan folder", command=lambda: scan()).pack(side="left", padx=3)
    ttk.Button(top, text="Refresh", command=refresh).pack(side="left", padx=3)
    ttk.Button(top, text="Open folder", command=lambda: open_selected(folder=True)).pack(side="left", padx=3)
    ttk.Button(top, text="Play", command=lambda: play_selected()).pack(side="left", padx=3)
    ttk.Button(top, text="Cover", command=lambda: make_cover()).pack(side="left", padx=3)
    ttk.Button(top, text="Rename", command=lambda: rename_selected()).pack(side="left", padx=3)
    ttk.Button(top, text="Delete", command=lambda: delete_selected()).pack(side="left", padx=3)

    columns = ("name", "fmt", "size", "duration", "resolution", "source", "status", "date")
    tree = ttk.Treeview(tab, columns=columns, show="headings", height=18)
    for column, title, width in (
        ("name", "Name", 280), ("fmt", "Format", 60), ("size", "Size", 90),
        ("duration", "Duration", 80), ("resolution", "Resolution", 90),
        ("source", "Source", 90), ("status", "Status", 80), ("date", "Downloaded", 140),
    ):
        tree.heading(column, text=title)
        tree.column(column, width=width, stretch=(column == "name"))
    scroll = ttk.Scrollbar(tab, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    tree.bind("<Double-1>", lambda event: play_selected())

    status_var = tk.StringVar(value="Library ready.")
    ttk.Label(tab, textvariable=status_var, wraplength=900).pack(anchor="w", pady=(6, 0))

    def fmt_size(size: Any) -> str:
        from .utils import format_bytes

        return format_bytes(size or 0)

    def fmt_duration(seconds: Any) -> str:
        if not seconds:
            return "-"
        total = int(float(seconds))
        return f"{total // 60}:{total % 60:02d}"

    def selected_item() -> Optional[Dict[str, Any]]:
        selection = tree.selection()
        if not selection:
            return None
        return state["items"].get(selection[0])

    def refresh() -> None:
        try:
            library = get_library()
            result = library.items(query=query_var.get().strip() or None, limit=500)
        except Exception as exc:
            status_var.set(f"Library error: {exc}")
            return
        state["items"] = {}
        for row in tree.get_children():
            tree.delete(row)
        for item in result["items"]:
            iid = tree.insert(
                "", "end",
                values=(
                    item["name"], item.get("fmt") or "-", fmt_size(item.get("size")),
                    fmt_duration(item.get("duration")),
                    f"{item['width']}x{item['height']}" if item.get("width") else "-",
                    item.get("source") or "local", item.get("status") or "ready",
                    item.get("downloaded_at") or "",
                ),
            )
            state["items"][iid] = item
        stats = library.stats()
        status_var.set(f"{result['total']} item(s), {fmt_size(stats['total_size'])} on disk.")

    def scan() -> None:
        status_var.set("Scanning...")
        folder = None
        try:
            library = get_library()
            report = library.scan(folder, thumbnails=False)
        except Exception as exc:
            status_var.set(f"Scan failed: {exc}")
            return
        status_var.set(f"Added {report['added']}, updated {report['updated']}, missing {report['missing']}.")
        refresh()

    def play_selected() -> None:
        item = selected_item()
        if not item:
            status_var.set("Select a file first.")
            return
        if on_play:
            on_play(str(item["path"]))
        else:
            open_in_file_manager(str(item["path"]))

    def open_selected(folder: bool = False) -> None:
        item = selected_item()
        target = str(item["path"]) if item else str(Path(config.get("output_dir") or ".").expanduser())
        if not open_in_file_manager(target):
            status_var.set("Path not found or file manager not available.")

    def make_cover() -> None:
        item = selected_item()
        if not item:
            status_var.set("Select a file first.")
            return
        status_var.set("Making cover...")
        try:
            path = get_library().generate_thumbnail(int(item["id"]))
            status_var.set(f"Cover saved: {path}")
        except Exception as exc:
            status_var.set(f"Cover failed: {exc}")

    def rename_selected() -> None:
        item = selected_item()
        if not item:
            status_var.set("Select a file first.")
            return
        new_name = simpledialog.askstring("Rename", "New file name:", initialvalue=item["name"], parent=root)
        if not new_name:
            return
        try:
            get_library().rename(int(item["id"]), new_name)
            status_var.set("Renamed.")
            refresh()
        except Exception as exc:
            status_var.set(f"Rename failed: {exc}")

    def delete_selected() -> None:
        item = selected_item()
        if not item:
            status_var.set("Select a file first.")
            return
        if not messagebox.askyesno("Delete", f"Delete this file from disk?\n\n{item['path']}"):
            return
        try:
            get_library().delete(int(item["id"]), confirm=True)
            status_var.set("Deleted.")
            refresh()
        except Exception as exc:
            status_var.set(f"Delete failed: {exc}")

    root.after(400, refresh)
    return {"tab": tab, "refresh": refresh, "tree": tree, "state": state}


__all__ = [
    "PALETTES",
    "PERSIAN_FONTS",
    "apply_theme",
    "choose_font",
    "make_library_tab",
    "make_player_tab",
    "open_in_file_manager",
    "palette_for",
    "resolve_theme",
    "system_theme",
]
