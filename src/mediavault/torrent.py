"""Optional BitTorrent engine (needs the ``libtorrent`` package).

Upload is limited by default and seeding is off: a finished torrent is paused
so the client does not share files with others unless the user asks for it.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .exceptions import MVDError

DEFAULT_UPLOAD_LIMIT_KBPS = 16
STATE_NAMES = (
    "queued",
    "checking",
    "downloading_metadata",
    "downloading",
    "finished",
    "seeding",
    "allocating",
    "checking_resume_data",
)


class TorrentUnavailableError(MVDError):
    """Raised when the optional libtorrent package is missing."""


def torrent_available() -> bool:
    try:
        import libtorrent  # type: ignore  # noqa: F401

        return True
    except Exception:
        return False


def _require_libtorrent() -> Any:
    try:
        import libtorrent  # type: ignore
    except Exception as exc:
        raise TorrentUnavailableError(
            "Torrent support needs the optional 'libtorrent' package. "
            "Install it with: pip install 'mediavault[torrent]'"
        ) from exc
    return libtorrent


class TorrentEngine:
    """Small wrapper around a libtorrent session with transparent limits."""

    def __init__(
        self,
        save_path: Union[str, os.PathLike[str]] = ".",
        *,
        listen_port: int = 6881,
        download_limit_kbps: Optional[int] = None,
        upload_limit_kbps: int = DEFAULT_UPLOAD_LIMIT_KBPS,
        seed_after_finish: bool = False,
    ):
        self.lt = _require_libtorrent()
        self.save_path = Path(save_path).expanduser().resolve()
        self.save_path.mkdir(parents=True, exist_ok=True)
        self.seed_after_finish = bool(seed_after_finish)
        self._handles: Dict[str, Any] = {}
        settings = self.lt.settings_pack()
        settings.set_str(self.lt.settings_pack.listen_interfaces, f"0.0.0.0:{int(listen_port)}")
        settings.set_int(self.lt.settings_pack.alert_mask, self.lt.alert.category_t.error_notification)
        settings.set_int(self.lt.settings_pack.upload_rate_limit, int(upload_limit_kbps or 0) * 1024)
        settings.set_int(
            self.lt.settings_pack.download_rate_limit,
            int(download_limit_kbps) * 1024 if download_limit_kbps else 0,
        )
        self.session = self.lt.session(settings)
        self.upload_limit_kbps = int(upload_limit_kbps or 0)
        self.download_limit_kbps = int(download_limit_kbps) if download_limit_kbps else None

    # ------------------------------------------------------------------ add
    def add_magnet(self, uri: str, save_path: Optional[Union[str, os.PathLike[str]]] = None) -> Dict[str, Any]:
        text = str(uri or "").strip()
        if not text.startswith("magnet:"):
            raise MVDError("Magnet link must start with magnet:")
        params = self.lt.parse_magnet_uri(text)
        target = Path(save_path).expanduser().resolve() if save_path else self.save_path
        target.mkdir(parents=True, exist_ok=True)
        params.save_path = str(target)
        handle = self.session.add_torrent(params)
        return self._status(handle)

    def add_torrent_file(
        self, torrent_file: Union[str, os.PathLike[str]], save_path: Optional[Union[str, os.PathLike[str]]] = None
    ) -> Dict[str, Any]:
        path = Path(torrent_file).expanduser()
        if not path.is_file():
            raise MVDError(f"Torrent file not found: {path}")
        target = Path(save_path).expanduser().resolve() if save_path else self.save_path
        target.mkdir(parents=True, exist_ok=True)
        params = self.lt.add_torrent_params()
        params.ti = self.lt.torrent_info(str(path))
        params.save_path = str(target)
        handle = self.session.add_torrent(params)
        return self._status(handle)

    # --------------------------------------------------------------- status
    def _find(self, info_hash: str) -> Any:
        key = str(info_hash).lower()
        handle = self._handles.get(key)
        if handle is None or not handle.is_valid():
            raise MVDError(f"Torrent not found: {info_hash}")
        return handle

    def _status(self, handle: Any) -> Dict[str, Any]:
        status = handle.status()
        info_hash = str(status.info_hashes.v1 if hasattr(status, "info_hashes") else status.info_hash)
        info_hash = info_hash.lower()
        self._handles[info_hash] = handle
        name = status.name or (handle.torrent_file().name() if handle.torrent_file() else info_hash)
        files: List[Dict[str, Any]] = []
        try:
            torrent_info = handle.torrent_file()
            if torrent_info is not None:
                storage = torrent_info.files()
                for index in range(storage.num_files()):
                    files.append(
                        {
                            "index": index,
                            "path": storage.file_path(index),
                            "size": storage.file_size(index),
                            "priority": int(handle.file_priority(index)),
                        }
                    )
        except Exception:
            pass
        state_index = int(getattr(status, "state", 0))
        state_name = STATE_NAMES[state_index] if 0 <= state_index < len(STATE_NAMES) else str(state_index)
        if not self.seed_after_finish and state_name == "finished":
            handle.pause()
            state_name = "finished"
        return {
            "info_hash": info_hash,
            "name": name,
            "state": state_name,
            "progress": round(float(status.progress) * 100.0, 2),
            "total_size": int(status.total_wanted),
            "total_done": int(status.total_done),
            "download_rate": int(status.download_rate),
            "upload_rate": int(status.upload_rate),
            "num_peers": int(status.num_peers),
            "num_seeds": int(status.num_seeds),
            "save_path": str(status.save_path) if hasattr(status, "save_path") else str(self.save_path),
            "files": files,
            "seeding": state_name == "seeding",
            "upload_limit_kbps": self.upload_limit_kbps,
            "download_limit_kbps": self.download_limit_kbps,
        }

    def status(self, info_hash: str) -> Dict[str, Any]:
        return self._status(self._find(info_hash))

    def list(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for handle in list(self._handles.values()):
            try:
                if handle.is_valid():
                    rows.append(self._status(handle))
            except Exception:
                continue
        return rows

    # -------------------------------------------------------------- control
    def pause(self, info_hash: str) -> Dict[str, Any]:
        handle = self._find(info_hash)
        handle.pause()
        return self._status(handle)

    def resume(self, info_hash: str) -> Dict[str, Any]:
        handle = self._find(info_hash)
        handle.resume()
        return self._status(handle)

    def select_files(self, info_hash: str, indices: List[int]) -> Dict[str, Any]:
        handle = self._find(info_hash)
        torrent_info = handle.torrent_file()
        if torrent_info is None:
            raise MVDError("Torrent metadata is not ready yet. Try again in a moment.")
        total = torrent_info.files().num_files()
        wanted = {int(i) for i in indices if 0 <= int(i) < total}
        priorities = [1 if index in wanted else 0 for index in range(total)]
        handle.prioritize_files(priorities)
        return self._status(handle)

    def set_speed_limits(
        self, download_kbps: Optional[int] = None, upload_kbps: Optional[int] = None
    ) -> Dict[str, Any]:
        if download_kbps is not None:
            self.download_limit_kbps = max(0, int(download_kbps)) or None
            self.session.apply_settings(
                {self.lt.settings_pack.download_rate_limit: int(self.download_limit_kbps or 0) * 1024}
            )
        if upload_kbps is not None:
            self.upload_limit_kbps = max(0, int(upload_kbps))
            self.session.apply_settings(
                {self.lt.settings_pack.upload_rate_limit: self.upload_limit_kbps * 1024}
            )
        return {
            "ok": True,
            "download_limit_kbps": self.download_limit_kbps,
            "upload_limit_kbps": self.upload_limit_kbps,
        }

    def remove(self, info_hash: str, *, delete_files: bool = False) -> Dict[str, Any]:
        """Remove a torrent.  Files stay on disk unless *delete_files* is True."""
        handle = self._find(info_hash)
        flag = self.lt.session.delete_files if delete_files else 0
        self.session.remove_torrent(handle, flag)
        self._handles.pop(str(info_hash).lower(), None)
        return {"ok": True, "removed": str(info_hash).lower(), "files_deleted": bool(delete_files)}

    def wait(self, info_hash: str, timeout: float = 5.0) -> Dict[str, Any]:
        """Let the session work for a moment and return the new status."""
        deadline = time.time() + max(0.0, float(timeout))
        while time.time() < deadline:
            time.sleep(0.1)
            try:
                state = self.status(info_hash)["state"]
                if state in ("finished", "seeding") or self._find(info_hash).status().is_seeding:
                    break
            except MVDError:
                break
        return self.status(info_hash)

    def close(self) -> None:
        try:
            self._handles.clear()
            self.session = None
        except Exception:
            pass


__all__ = [
    "DEFAULT_UPLOAD_LIMIT_KBPS",
    "TorrentEngine",
    "TorrentUnavailableError",
    "torrent_available",
]
