"""Desktop window for MediaVault (Tkinter).

Tabs: Download, Queue, History and Settings. Live progress shows size, speed,
ETA and percent. Pause, resume and cancel work on the running downloader.
Drag and drop works when the optional ``tkinterdnd2`` package is installed,
and the system tray works when ``pystray`` is installed.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import Config, DEFAULTS
from .downloader import MVDownloader
from .i18n import normalize_language, tr
from .models import DownloadResult, MediaType
from .quality import profile_names
from .utils import format_bytes, format_duration, is_supported_url

LANGUAGES = ("en", "fa")

QUALITY_CHOICES = profile_names() + ["1080", "720", "480", "best"]
FORMAT_CHOICES = ("mp4", "mkv", "webm")
AUDIO_FORMATS = ("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus")
TYPE_CHOICES = ("video", "music", "audio", "subtitles", "playlist", "clip")


def extract_urls(text: str) -> List[str]:
    """Return valid http(s) URLs from free text, without duplicates."""
    found: List[str] = []
    for token in str(text or "").replace(",", " ").split():
        candidate = token.strip().strip("<>()[]\"'").rstrip(".,;:!?")
        if candidate and is_supported_url(candidate) and candidate not in found:
            found.append(candidate)
    return found


def format_progress(status: Dict[str, Any]) -> Dict[str, Any]:
    """Turn a yt-dlp progress dict into display values."""
    downloaded = status.get("downloaded_bytes") or 0
    total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
    speed = status.get("speed")
    eta = status.get("eta")
    percent = 0.0
    if total:
        try:
            percent = max(0.0, min(100.0, downloaded * 100.0 / float(total)))
        except (TypeError, ValueError, ZeroDivisionError):
            percent = 0.0
    size_text = (
        f"{format_bytes(downloaded)} / {format_bytes(total)}" if total else format_bytes(downloaded)
    )
    return {
        "percent": percent,
        "size": size_text,
        "speed": f"{format_bytes(speed)}/s" if speed else "-",
        "eta": format_duration(eta) if eta else "-",
        "status": str(status.get("status") or ""),
        "filename": status.get("filename"),
    }


def launch_gui(config_path: Optional[str] = None) -> int:
    """Open the MediaVault desktop window."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except Exception as exc:  # pragma: no cover - depends on system Tk
        raise RuntimeError(
            "Tkinter is not available. On Linux install python3-tk."
        ) from exc

    config = Config(config_path)
    lang = normalize_language(str(config.get("language") or "en"))
    rtl = lang == "fa"
    anchor = "e" if rtl else "w"

    root = tk.Tk()
    root.title("MediaVault - MrAmirRezaie")
    root.geometry("980x680")
    root.minsize(820, 560)
    try:
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Accent.TButton", padding=(12, 6))
        style.configure("Treeview", rowheight=26)
    except Exception:
        style = None

    try:
        from .gui_ext import apply_theme

        apply_theme(
            root, style, theme=config.get("theme"),
            font_size=config.get("font_size"), font_family=config.get("font_family"),
        )
    except Exception:
        pass

    def tray_progress(percent: float, speed: str = "", paused: bool = False) -> None:
        app = tray_state.get("app")
        if app is not None:
            try:
                app.set_progress(percent, speed=speed or None, paused=paused)
            except Exception:
                pass

    state: Dict[str, Any] = {"downloader": None, "queue_runner": False}

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=10, pady=10)

    # ------------------------------------------------------------- Download tab
    download_tab = ttk.Frame(notebook, padding=10)
    notebook.add(download_tab, text=tr(lang, "download"))

    url_frame = ttk.LabelFrame(download_tab, text=f"{tr(lang, 'url')} (one per line)", padding=8)
    url_frame.pack(fill="x")
    url_text = tk.Text(url_frame, height=4, wrap="word")
    url_text.pack(fill="x", padx=4, pady=4)

    options = ttk.Frame(download_tab, padding=(0, 8))
    options.pack(fill="x")
    type_var = tk.StringVar(value="video")
    format_var = tk.StringVar(value=str(config.get("video_format") or "mp4"))
    quality_var = tk.StringVar(
        value=str(config.get("quality_profile") or config.get("video_quality") or "best")
    )
    audio_quality_var = tk.StringVar(value=str(config.get("audio_quality") or "320"))
    out_var = tk.StringVar(value=str(config.get("output_dir") or "."))

    def add_option(row: int, column: int, label: str, widget: Any) -> None:
        ttk.Label(options, text=label).grid(
            row=row, column=column, sticky=anchor, padx=(0, 4), pady=3
        )
        widget.grid(row=row, column=column + 1, sticky="ew", padx=(0, 12), pady=3)

    add_option(
        0, 0, tr(lang, "type"),
        ttk.Combobox(options, textvariable=type_var, values=TYPE_CHOICES, state="readonly", width=12),
    )
    add_option(
        0, 2, tr(lang, "format"),
        ttk.Combobox(options, textvariable=format_var, values=FORMAT_CHOICES + AUDIO_FORMATS, width=12),
    )
    add_option(
        0, 4, tr(lang, "quality"),
        ttk.Combobox(options, textvariable=quality_var, values=QUALITY_CHOICES, width=14),
    )
    add_option(
        1, 0, "Audio quality",
        ttk.Combobox(options, textvariable=audio_quality_var, values=("128", "192", "256", "320"), width=12),
    )
    ttk.Label(options, text=tr(lang, "folder")).grid(row=1, column=2, sticky=anchor, padx=(0, 4))
    folder_entry = ttk.Entry(options, textvariable=out_var)
    folder_entry.grid(row=1, column=3, columnspan=3, sticky="ew", pady=3)
    options.columnconfigure(3, weight=1)

    def choose_folder() -> None:
        folder = filedialog.askdirectory(initialdir=out_var.get() or ".")
        if folder:
            out_var.set(folder)

    ttk.Button(options, text="...", width=3, command=choose_folder).grid(row=1, column=6, padx=(4, 0))

    actions = ttk.Frame(download_tab)
    actions.pack(fill="x", pady=(4, 8))

    tree = ttk.Treeview(
        download_tab,
        columns=("url", "progress", "size", "speed", "eta", "status"),
        show="headings",
        height=6,
    )
    for column, title, width in (
        ("url", tr(lang, "url"), 320),
        ("progress", "%", 70),
        ("size", "Size", 150),
        ("speed", "Speed", 100),
        ("eta", "ETA", 80),
        ("status", "Status", 120),
    ):
        tree.heading(column, text=title)
        tree.column(column, width=width, anchor=anchor, stretch=(column == "url"))
    tree.pack(fill="both", expand=True)

    status_var = tk.StringVar(value=tr(lang, "ready"))

    def log(message: str) -> None:
        root.after(0, lambda: status_var.set(message))

    def current_downloader() -> Optional[MVDownloader]:
        return state.get("downloader")

    def paste_link() -> None:
        try:
            data = root.clipboard_get()
        except Exception:
            data = ""
        urls = extract_urls(data)
        if not urls:
            log("Clipboard has no link.")
            return
        existing = url_text.get("1.0", "end").strip()
        joined = "\n".join(urls)
        url_text.delete("1.0", "end")
        url_text.insert("1.0", (existing + "\n" + joined).strip() if existing else joined)
        log(f"Pasted {len(urls)} link(s).")

    def start() -> None:
        urls = extract_urls(url_text.get("1.0", "end"))
        if not urls:
            messagebox.showwarning("MediaVault", "Enter or paste a valid link.")
            return
        for item in tree.get_children():
            tree.delete(item)
        rows: Dict[str, str] = {}
        for url in urls:
            rows[url] = tree.insert("", "end", values=(url, "0%", "-", "-", "-", "waiting"))

        def hook(status: Dict[str, Any]) -> None:
            info = status.get("info_dict") or {}
            url = info.get("webpage_url") or info.get("original_url")
            target = url if url in rows else (next(iter(rows)) if len(rows) == 1 else None)
            if not target:
                return
            data = format_progress(status)

            def update() -> None:
                if tree.exists(rows[target]):
                    tree.item(
                        rows[target],
                        values=(
                            target,
                            f"{data['percent']:.1f}%",
                            data["size"],
                            data["speed"],
                            data["eta"],
                            data["status"],
                        ),
                    )
                if not state.get("paused"):
                    tray_progress(float(data.get("percent") or 0.0), str(data.get("speed") or ""))

            root.after(0, update)

        def worker() -> None:
            try:
                media_type = type_var.get()
                fmt = format_var.get().strip() or ("mp3" if media_type != "video" else "mp4")
                quality = quality_var.get().strip() or "best"
                dl = MVDownloader(
                    output_dir=out_var.get().strip() or ".",
                    progress_hook=hook,
                    quality_profile=quality if quality in profile_names() else None,
                )
                state["downloader"] = dl
                results: List[DownloadResult] = []
                for url in urls:
                    log(f"{tr(lang, 'working')} {url}")
                    if media_type in ("music", "audio"):
                        result = dl.download(
                            url, MediaType(media_type), fmt=fmt, quality=audio_quality_var.get()
                        )
                    elif media_type == "subtitles":
                        result = dl.subtitles(url)
                    elif media_type == "clip":
                        result = dl.clip(url, fmt=fmt if fmt in FORMAT_CHOICES else "mp4", quality=quality if quality.isdigit() else "best")
                    elif media_type == "playlist":
                        result = dl.playlist(url, fmt=fmt if fmt in AUDIO_FORMATS else "mp3")
                    else:
                        result = dl.video(
                            url,
                            fmt=fmt if fmt in FORMAT_CHOICES else "mp4",
                            quality=quality if quality.isdigit() else "best",
                        )
                    results.append(result)
                    row = rows.get(url)
                    if row and tree.exists(row):
                        text = "OK" if result.ok else (result.error or "failed")
                        root.after(
                            0,
                            lambda r=row, t=text, ok=result.ok: tree.item(
                                r,
                                values=(url, "100%" if ok else "-", "", "", "", t[:60]),
                            ),
                        )
                good = sum(1 for item in results if item.ok)
                log(f"{tr(lang, 'done')}: {good}/{len(results)}")
            except Exception as exc:  # keep the window alive on any error
                log(f"{tr(lang, 'error')}: {exc}")
            finally:
                state["downloader"] = None

        state["paused"] = False
        threading.Thread(target=worker, daemon=True, name="mediavault-gui-download").start()

    def pause_download() -> None:
        dl = current_downloader()
        if dl:
            dl.pause()
            state["paused"] = True
            tray_progress(0.0, paused=True)
            log(tr(lang, "paused"))

    def resume_download() -> None:
        dl = current_downloader()
        if dl:
            dl.resume()
            state["paused"] = False
            log(tr(lang, "resumed"))

    def cancel_download() -> None:
        dl = current_downloader()
        if dl:
            dl.cancel()
        state["queue_runner"] = False
        state["paused"] = False
        log(tr(lang, "cancelled"))

    ttk.Button(actions, text=tr(lang, "download"), style="Accent.TButton", command=start).pack(side="left")
    ttk.Button(actions, text=tr(lang, "paste_link"), command=paste_link).pack(side="left", padx=6)
    ttk.Button(actions, text=tr(lang, "pause"), command=pause_download).pack(side="left", padx=6)
    ttk.Button(actions, text=tr(lang, "resume"), command=resume_download).pack(side="left", padx=6)
    ttk.Button(actions, text=tr(lang, "cancel"), command=cancel_download).pack(side="left", padx=6)
    ttk.Label(download_tab, textvariable=status_var, wraplength=900, anchor=anchor).pack(fill="x", pady=(4, 0))

    # Drag and drop of links or text files (optional dependency).
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore  # noqa: F401

        def on_drop(event: Any) -> None:
            raw = str(getattr(event, "data", "") or "")
            pieces = root.tk.splitlist(raw) if raw else []
            lines: List[str] = []
            for piece in pieces:
                path = Path(piece)
                if path.is_file():
                    try:
                        lines.append(path.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        pass
                else:
                    lines.append(piece)
            found = extract_urls("\n".join(lines))
            if found:
                existing = url_text.get("1.0", "end").strip()
                url_text.insert("end", ("\n" if existing else "") + "\n".join(found))
                log(f"Dropped {len(found)} link(s).")

        for widget in (root, url_text):
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", on_drop)
            except Exception:
                pass
    except Exception:
        pass

    # ---------------------------------------------------------------- Queue tab
    queue_tab = ttk.Frame(notebook, padding=10)
    notebook.add(queue_tab, text=tr(lang, "queue"))
    queue_tree = ttk.Treeview(
        queue_tab, columns=("id", "status", "type", "url", "target"), show="headings", height=14
    )
    for column, title, width in (
        ("id", "ID", 90),
        ("status", "Status", 90),
        ("type", "Type", 80),
        ("url", "URL", 380),
        ("target", "File / Error", 260),
    ):
        queue_tree.heading(column, text=title)
        queue_tree.column(column, width=width, anchor=anchor)
    queue_tree.pack(fill="both", expand=True)

    def queue_obj() -> Any:
        from .queue import DownloadQueue

        return DownloadQueue(config.get("queue_file"))

    def refresh_queue() -> None:
        for item in queue_tree.get_children():
            queue_tree.delete(item)
        try:
            for job in queue_obj().items():
                queue_tree.insert(
                    "",
                    "end",
                    values=(
                        job.get("id"),
                        job.get("status"),
                        job.get("media_type"),
                        job.get("url"),
                        job.get("path") or job.get("error") or "",
                    ),
                )
        except Exception as exc:
            log(f"{tr(lang, 'error')}: {exc}")

    def queue_add() -> None:
        urls = extract_urls(url_text.get("1.0", "end"))
        if not urls:
            messagebox.showwarning("MediaVault", "Enter or paste a valid link.")
            return
        q = queue_obj()
        for url in urls:
            q.add(
                url,
                media_type=MediaType(type_var.get()),
                fmt=format_var.get().strip() or None,
                quality=quality_var.get().strip() or None,
                output_dir=out_var.get().strip() or ".",
            )
        refresh_queue()
        log(f"Added {len(urls)} job(s) to queue.")

    def queue_run() -> None:
        def worker() -> None:
            try:
                q = queue_obj()
                if not q.ordered_pending():
                    log(tr(lang, "queue_empty"))
                    return
                dl = MVDownloader(
                    output_dir=out_var.get().strip() or ".",
                    progress_hook=lambda status: None,
                )
                state["downloader"] = dl
                state["queue_runner"] = True
                for job in q.ordered_pending():
                    if not state["queue_runner"]:
                        break
                    log(f"{tr(lang, 'working')} {job.get('url')}")
                    q.run(dl, limit=1)
                    root.after(0, refresh_queue)
                log(tr(lang, "done"))
            except Exception as exc:
                log(f"{tr(lang, 'error')}: {exc}")
            finally:
                state["downloader"] = None
                state["queue_runner"] = False

        threading.Thread(target=worker, daemon=True, name="mediavault-gui-queue").start()

    def queue_remove() -> None:
        selection = queue_tree.selection()
        if not selection:
            return
        job_id = str(queue_tree.item(selection[0], "values")[0])
        queue_obj().remove(job_id)
        refresh_queue()

    def queue_clear() -> None:
        queue_obj().clear()
        refresh_queue()

    queue_actions = ttk.Frame(queue_tab)
    queue_actions.pack(fill="x", pady=(8, 0))
    ttk.Button(queue_actions, text="Add links", command=queue_add).pack(side="left")
    ttk.Button(queue_actions, text="Run queue", command=queue_run).pack(side="left", padx=6)
    ttk.Button(queue_actions, text="Remove selected", command=queue_remove).pack(side="left", padx=6)
    ttk.Button(queue_actions, text="Clear finished", command=queue_clear).pack(side="left", padx=6)
    ttk.Button(queue_actions, text="Refresh", command=refresh_queue).pack(side="left", padx=6)

    # -------------------------------------------------------------- History tab
    history_tab = ttk.Frame(notebook, padding=10)
    notebook.add(history_tab, text=tr(lang, "history"))
    history_tree = ttk.Treeview(
        history_tab, columns=("time", "state", "title", "path"), show="headings", height=14
    )
    for column, title, width in (
        ("time", "Time", 150),
        ("state", "State", 90),
        ("title", "Title / URL", 360),
        ("path", "Path / Error", 340),
    ):
        history_tree.heading(column, text=title)
        history_tree.column(column, width=width, anchor=anchor)
    history_tree.pack(fill="both", expand=True)

    def refresh_history() -> None:
        for item in history_tree.get_children():
            history_tree.delete(item)
        history_file = config.get("history_file")
        if not history_file:
            return
        try:
            dl = MVDownloader(history_file=history_file)
            for entry in dl.history(limit=200):
                history_tree.insert(
                    "",
                    "end",
                    values=(
                        entry.get("timestamp") or "",
                        "OK" if entry.get("ok") else "FAILED",
                        entry.get("title") or entry.get("url") or "",
                        entry.get("path") or entry.get("error") or "",
                    ),
                )
        except Exception as exc:
            log(f"{tr(lang, 'error')}: {exc}")

    ttk.Button(history_tab, text="Refresh", command=refresh_history).pack(anchor=anchor, pady=(8, 0))

    # ------------------------------------------------------------- Settings tab
    settings_tab = ttk.Frame(notebook, padding=10)
    notebook.add(settings_tab, text=tr(lang, "settings"))
    settings_vars: Dict[str, tk.StringVar] = {}
    setting_fields: List[Tuple[str, str, Optional[Tuple[str, ...]]]] = [
        ("output_dir", tr(lang, "folder"), None),
        ("video_format", "Video format", FORMAT_CHOICES),
        ("video_quality", "Video quality", ("best", "1080", "720", "480")),
        ("quality_profile", "Smart quality profile", QUALITY_CHOICES),
        ("audio_format", "Audio format", AUDIO_FORMATS),
        ("audio_quality", "Audio quality", ("128", "192", "256", "320")),
        ("proxy", "Proxy", None),
        ("rate_limit", "Speed limit", None),
        ("retries", "Retries", None),
        ("socket_timeout", "Timeout (seconds)", None),
        ("language", "Language", LANGUAGES),
        ("theme", "Theme", ("system", "light", "dark")),
        ("font_size", "Font size", None),
    ]
    for row, (key, label, choices) in enumerate(setting_fields):
        ttk.Label(settings_tab, text=label).grid(row=row, column=0, sticky=anchor, padx=(0, 8), pady=4)
        var = tk.StringVar(value="" if config.get(key) is None else str(config.get(key)))
        settings_vars[key] = var
        if choices:
            widget: Any = ttk.Combobox(
                settings_tab, textvariable=var, values=choices, state="readonly", width=24
            )
        else:
            widget = ttk.Entry(settings_tab, textvariable=var, width=40)
        widget.grid(row=row, column=1, sticky="ew", pady=4)
    settings_tab.columnconfigure(1, weight=1)

    for index, (flag_key, flag_label) in enumerate(
        (
            ("notify_system", "Desktop notification when done"),
            ("progress", "Show progress"),
            ("minimize_to_tray", "Minimize to the system tray"),
        )
    ):
        settings_vars[flag_key] = tk.StringVar(value="1" if config.get(flag_key) else "")
        ttk.Checkbutton(
            settings_tab,
            text=flag_label,
            variable=settings_vars[flag_key],
            onvalue="1",
            offvalue="",
        ).grid(row=len(setting_fields) + index, column=0, columnspan=2, sticky=anchor, pady=2)

    def save_settings() -> None:
        updates: Dict[str, Any] = {}
        for key, var in settings_vars.items():
            raw = var.get().strip()
            default = DEFAULTS.get(key)
            if isinstance(default, bool):
                updates[key] = raw not in ("", "0", "False", "false")
            elif isinstance(default, int):
                try:
                    updates[key] = int(raw) if raw else default
                except ValueError:
                    updates[key] = default
            elif isinstance(default, float):
                try:
                    updates[key] = float(raw) if raw else default
                except ValueError:
                    updates[key] = default
            else:
                updates[key] = raw or None
        for key in ("video_format", "audio_format", "quality_profile", "language"):
            if key in updates and updates[key] is None:
                updates.pop(key)
        config.update(updates)
        try:
            from .gui_ext import apply_theme

            apply_theme(
                root, style, theme=config.get("theme"),
                font_size=config.get("font_size"), font_family=config.get("font_family"),
            )
        except Exception:
            pass
        if "output_dir" in updates and updates["output_dir"]:
            out_var.set(str(updates["output_dir"]))
        if "video_format" in updates:
            format_var.set(str(updates["video_format"]))
        if "video_quality" in updates:
            quality_var.set(str(updates["video_quality"]))
        if "audio_quality" in updates:
            audio_quality_var.set(str(updates["audio_quality"]))
        log("Settings saved.")
        if settings_vars["language"].get() != lang:
            messagebox.showinfo("MediaVault", "Restart MediaVault to apply the new language.")

    ttk.Button(settings_tab, text=tr(lang, "save"), command=save_settings).grid(
        row=len(setting_fields) + 10, column=0, sticky=anchor, pady=12
    )

    # ---------------------------------------------------------- player & library
    player_ctrl: Dict[str, Any] = {}
    try:
        from .gui_ext import make_library_tab, make_player_tab

        player_ctrl = make_player_tab(notebook, root, config, lang)
        make_library_tab(
            notebook, root, config, lang,
            on_play=lambda path: player_ctrl["play_file"](path) if player_ctrl else None,
            log=log,
        )
    except Exception as exc:
        log(f"Extra tabs failed: {exc}")

    # --------------------------------------------------------------- tray/window
    tray_state: Dict[str, Any] = {"app": None}

    def start_tray() -> None:
        if tray_state["app"] is not None:
            return
        try:
            from .tray import TrayApp

            tray_state["app"] = TrayApp(
                on_show=lambda: root.after(0, root.deiconify),
                on_pause=pause_download,
                on_resume=resume_download,
                on_cancel=cancel_download,
                on_quit=lambda: root.after(0, root.destroy),
                on_open_folder=lambda: __import__("subprocess").Popen(
                    ["open", str(config.get("output_dir") or ".")]
                    if __import__("sys").platform == "darwin"
                    else (["explorer", str(config.get("output_dir") or ".")] if __import__("sys").platform == "win32" else ["xdg-open", str(config.get("output_dir") or ".")])
                ),
            ).start()
        except Exception as exc:
            log(str(exc))

    def on_close() -> None:
        if settings_vars.get("minimize_to_tray") and settings_vars["minimize_to_tray"].get():
            try:
                from .tray import tray_available

                if tray_available():
                    start_tray()
                    root.withdraw()
                    return
            except Exception:
                pass
        cancel_download()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.bind("<Control-Return>", lambda event: start())
    root.bind("<Escape>", lambda event: cancel_download())
    url_text.bind("<Control-v>", lambda event: (paste_link(), "break")[1])

    if rtl:
        try:
            url_text.tag_configure("rtl", justify="right")
            for widget in (
                download_tab, queue_tab, history_tab, settings_tab, options, actions,
                url_frame, queue_actions,
            ):
                for child in widget.winfo_children():
                    try:
                        child.configure(anchor="e")
                    except Exception:
                        pass
        except Exception:
            pass

    refresh_queue()
    refresh_history()
    root.mainloop()
    return 0


__all__ = ["extract_urls", "format_progress", "launch_gui"]
