"""Simple Tkinter desktop window for MV Downloader."""

from __future__ import annotations

import threading
from typing import Any, Optional

from .downloader import MVDownloader
from .progress import progress_line


def launch_gui() -> int:
    """Open a small window to download one URL at a time."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except Exception as exc:  # pragma: no cover - depends on system Tk
        raise RuntimeError(
            "Tkinter is not available. On Linux install python3-tk."
        ) from exc

    root = tk.Tk()
    root.title("MV Downloader - MrAmirRezaie")
    root.geometry("620x360")

    url_var = tk.StringVar()
    type_var = tk.StringVar(value="video")
    format_var = tk.StringVar(value="mp4")
    quality_var = tk.StringVar(value="best")
    out_var = tk.StringVar(value=".")
    notify_var = tk.BooleanVar(value=False)
    proxies_var = tk.StringVar(value="")
    max_mb_var = tk.StringVar(value="")
    status_var = tk.StringVar(value="Ready")

    frame = ttk.Frame(root, padding=10)
    frame.pack(fill="both", expand=True)

    def add_row(row: int, label: str, widget: Any) -> None:
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
        widget.grid(row=row, column=1, columnspan=2, sticky="ew", pady=3)

    url_entry = ttk.Entry(frame, textvariable=url_var)
    add_row(0, "URL", url_entry)
    add_row(1, "Type", ttk.Combobox(frame, textvariable=type_var, values=("video", "music", "audio", "subtitles", "playlist"), state="readonly"))
    add_row(2, "Format", ttk.Entry(frame, textvariable=format_var))
    add_row(3, "Quality", ttk.Entry(frame, textvariable=quality_var))
    add_row(4, "Folder", ttk.Entry(frame, textvariable=out_var))
    add_row(5, "Proxies (comma separated, optional)", ttk.Entry(frame, textvariable=proxies_var))
    add_row(6, "Max file size in MB (optional)", ttk.Entry(frame, textvariable=max_mb_var))
    ttk.Checkbutton(frame, text="Desktop notification when done", variable=notify_var).grid(
        row=7, column=0, columnspan=4, sticky="w", pady=3
    )

    def choose_folder() -> None:
        folder = filedialog.askdirectory()
        if folder:
            out_var.set(folder)

    ttk.Button(frame, text="...", command=choose_folder).grid(row=4, column=3)
    ttk.Label(frame, textvariable=status_var, wraplength=560).grid(
        row=8, column=0, columnspan=4, sticky="w", pady=8
    )
    bar = ttk.Progressbar(frame, mode="determinate", maximum=100)
    bar.grid(row=9, column=0, columnspan=4, sticky="ew")

    def hook(status: dict) -> None:
        if status.get("status") == "downloading":
            line = progress_line(status, width=20)
            root.after(0, lambda: status_var.set(line))
            downloaded = status.get("downloaded_bytes") or 0
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            if total:
                root.after(0, lambda: bar.configure(value=downloaded * 100.0 / total))
        elif status.get("status") == "finished":
            root.after(0, lambda: bar.configure(value=100))

    def worker(
        url: str, media_type: str, fmt: str, quality: str, folder: str,
        notify: bool, proxies: str, max_mb: str,
    ) -> None:
        try:
            proxy_list = [p.strip() for p in proxies.split(",") if p.strip()]
            max_size = int(float(max_mb) * 1024 * 1024) if max_mb.strip() else None
            dl = MVDownloader(
                output_dir=folder,
                progress_hook=hook,
                proxies=proxy_list or None,
                max_filesize=max_size,
                notify={"system": True} if notify else None,
            )
            if media_type in ("music", "audio"):
                result = dl.download(url, media_type, fmt=fmt or "mp3")
            elif media_type == "subtitles":
                result = dl.download(url, media_type)
            else:
                result = dl.download(url, media_type, fmt=fmt or "mp4", quality=quality or "best")
            text = f"OK: {result.path}" if result.ok else f"FAILED: {result.error}"
        except Exception as exc:
            text = f"Error: {exc}"
        root.after(0, lambda: messagebox.showinfo("MV Downloader", text))
        root.after(0, lambda: status_var.set(text))

    def start() -> None:
        url = url_var.get().strip()
        if not url:
            messagebox.showwarning("MV Downloader", "Enter a URL.")
            return
        status_var.set("Downloading...")
        threading.Thread(
            target=worker,
            args=(
                url,
                type_var.get(),
                format_var.get().strip(),
                quality_var.get().strip(),
                out_var.get().strip() or ".",
                bool(notify_var.get()),
                proxies_var.get(),
                max_mb_var.get(),
            ),
            daemon=True,
        ).start()

    ttk.Button(frame, text="Download", command=start).grid(row=10, column=0, columnspan=4, pady=8)
    frame.columnconfigure(1, weight=1)

    root.mainloop()
    return 0


__all__ = ["launch_gui"]
