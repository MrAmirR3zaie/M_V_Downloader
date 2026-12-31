"""Plugin loading and simple downloader hooks."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any, Iterable, List, Optional

from .config import default_config_path

logger = logging.getLogger("mv_downloader")

HOOKS = ("before_download", "after_download", "on_error")


def default_plugin_dirs() -> List[Path]:
    """Default folders that are searched for plugin files."""
    return [default_config_path().parent / "plugins", Path.cwd() / "mv_plugins"]


class PluginManager:
    """Hold plugins and call their hooks safely.

    A plugin is any object or module with optional functions:
    ``before_download(downloader, url, media_type)``,
    ``after_download(downloader, result)`` and ``on_error(downloader, result)``.
    An optional ``register(downloader)`` function is called on load.
    """

    def __init__(
        self,
        dirs: Optional[Iterable[Any]] = None,
        plugins: Optional[Iterable[Any]] = None,
        load_entry_points: bool = True,
    ):
        self.plugins: List[Any] = list(plugins or [])
        self.dirs = [Path(d).expanduser() for d in (dirs if dirs is not None else default_plugin_dirs())]
        if dirs is not None or plugins is None:
            self.load_files()
        if load_entry_points:
            self.load_entry_points()

    def add(self, plugin: Any) -> None:
        if plugin not in self.plugins:
            self.plugins.append(plugin)

    def load_files(self) -> None:
        for directory in self.dirs:
            if not directory.is_dir():
                continue
            for file in sorted(directory.glob("*.py")):
                if file.name.startswith("_"):
                    continue
                try:
                    self._load_file(file)
                except Exception as exc:
                    logger.warning("Could not load plugin %s: %s", file, exc)

    def _load_file(self, file: Path) -> None:
        name = f"mv_downloader_plugin_{file.stem}"
        spec = importlib.util.spec_from_file_location(name, file)
        if spec is None or spec.loader is None:
            return
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.add(module)

    def load_entry_points(self) -> None:
        try:
            from importlib.metadata import entry_points

            try:
                found = entry_points(group="mv_downloader.plugins")
            except TypeError:  # Python 3.9
                found = entry_points().get("mv_downloader.plugins", [])
            for entry in found:
                try:
                    self.add(entry.load())
                except Exception as exc:
                    logger.warning("Could not load plugin entry %s: %s", entry, exc)
        except Exception:
            pass

    def register(self, downloader: Any) -> None:
        for plugin in self.plugins:
            func = getattr(plugin, "register", None)
            if callable(func):
                try:
                    func(downloader)
                except Exception as exc:
                    logger.warning("Plugin register failed: %s", exc)

    def run_hook(self, hook: str, *args: Any) -> List[Any]:
        """Call *hook* on every plugin. Errors are logged and ignored."""
        results: List[Any] = []
        for plugin in self.plugins:
            func = getattr(plugin, hook, None)
            if callable(func):
                try:
                    results.append(func(*args))
                except Exception as exc:
                    logger.warning("Plugin hook %s failed: %s", hook, exc)
        return results


__all__ = ["PluginManager", "default_plugin_dirs"]
