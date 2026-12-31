"""Plugin manager with plugin types, lifecycle, version checks and trust rules.

A plugin is a module or object with optional hook functions
(``before_download``, ``after_download``, ``on_error``, ``register``).
Plugins can also declare a type with ``plugin_type`` and expose extra methods:

* ``extractor`` - site extractor (see :mod:`mediavault.extractors`)
* ``download_backend`` - extra download transport
* ``storage_provider`` - storage target for backups
* ``notification_provider`` - extra notification channel
* ``media_processor`` - ffmpeg/media step
* ``metadata_provider`` - extra metadata source
* ``auth_provider`` - external login source

Security: plugins that are installed as packages (entry points) or passed
explicitly load at once.  Files in the default plugin folders need the user's
approval: list their name in ``trusted_plugins`` or set
``MVD_TRUST_PLUGINS=1``.  Unapproved files are skipped and reported.
"""

from __future__ import annotations

import importlib.util
import logging
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .config import Config, default_config_path

logger = logging.getLogger("mediavault")

HOOKS = ("before_download", "after_download", "on_error")
PLUGIN_API_VERSION = 1
PLUGIN_TYPES = (
    "extractor",
    "download_backend",
    "storage_provider",
    "notification_provider",
    "media_processor",
    "metadata_provider",
    "auth_provider",
)
TRUST_ENV = "MVD_TRUST_PLUGINS"


def default_plugin_dirs() -> List[Path]:
    """Default folders that are searched for plugin files."""
    return [default_config_path().parent / "plugins", Path.cwd() / "mediavault_plugins"]


def plugin_name(plugin: Any) -> str:
    """Return a readable name for a plugin module or object."""
    explicit = getattr(plugin, "NAME", None) or getattr(plugin, "PLUGIN_NAME", None)
    if explicit:
        return str(explicit)
    module = getattr(plugin, "__name__", None)
    if module:
        return str(module).replace("mediavault_plugin_", "")
    return type(plugin).__name__


def plugin_api_version(plugin: Any) -> int:
    try:
        return int(getattr(plugin, "PLUGIN_API_VERSION", 1))
    except (TypeError, ValueError):
        return 0


class PluginManager:
    """Hold plugins, check compatibility, and call hooks safely."""

    def __init__(
        self,
        dirs: Optional[Iterable[Any]] = None,
        plugins: Optional[Iterable[Any]] = None,
        load_entry_points: bool = True,
        *,
        trusted_plugins: Optional[Iterable[str]] = None,
        disabled_plugins: Optional[Iterable[str]] = None,
    ):
        self.plugins: List[Any] = []
        self.sources: Dict[str, str] = {}
        self.skipped: List[Dict[str, str]] = []
        self.disabled = {str(name) for name in (disabled_plugins or [])}
        self.explicit_dirs = dirs is not None
        self.dirs = [Path(d).expanduser() for d in (dirs if dirs is not None else default_plugin_dirs())]
        self.trusted = {str(name) for name in (trusted_plugins or [])}
        if not self.explicit_dirs and not self.trusted and os.environ.get(TRUST_ENV) != "1":
            # Read trusted names from the config file, when one exists.
            try:
                config = Config()
                self.trusted.update(str(n) for n in (config.get("trusted_plugins") or []))
            except Exception:
                pass
        for plugin in plugins or []:
            self.add(plugin, source="explicit")
        if dirs is not None or plugins is None:
            self.load_files()
        if load_entry_points:
            self.load_entry_points()

    # ------------------------------------------------------------ registration
    def add(self, plugin: Any, *, source: str = "explicit") -> bool:
        name = plugin_name(plugin)
        api = plugin_api_version(plugin)
        if api and api > PLUGIN_API_VERSION:
            self.skipped.append({"name": name, "reason": f"needs plugin API {api}, host has {PLUGIN_API_VERSION}"})
            logger.warning("Plugin %s needs a newer MediaVault plugin API (%s).", name, api)
            return False
        if plugin not in self.plugins:
            self.plugins.append(plugin)
            self.sources[name] = source
        return True

    def _is_trusted(self, name: str, file: Optional[Path] = None) -> bool:
        if self.explicit_dirs:
            return True
        if os.environ.get(TRUST_ENV) == "1":
            return True
        return str(name) in self.trusted

    # ----------------------------------------------------------------- loading
    def load_files(self) -> None:
        for directory in self.dirs:
            if not directory.is_dir():
                continue
            for file in sorted(directory.glob("*.py")):
                if file.name.startswith("_"):
                    continue
                name = file.stem
                if not self._is_trusted(name, file):
                    self.skipped.append({"name": name, "reason": f"not trusted; add {name!r} to trusted_plugins"})
                    logger.warning(
                        "Plugin file %s was skipped because it is not trusted. Add %r to trusted_plugins to allow it.",
                        file, name,
                    )
                    continue
                try:
                    self._load_file(file)
                except Exception as exc:
                    self.skipped.append({"name": name, "reason": str(exc)})
                    logger.warning("Could not load plugin %s: %s", file, exc)

    def _load_file(self, file: Path) -> None:
        name = f"mediavault_plugin_{file.stem}"
        spec = importlib.util.spec_from_file_location(name, file)
        if spec is None or spec.loader is None:
            return
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.add(module, source=f"file:{file}")

    def load_entry_points(self) -> None:
        try:
            from importlib.metadata import entry_points

            try:
                found = entry_points(group="mediavault.plugins")
            except TypeError:  # Python 3.9
                found = entry_points().get("mediavault.plugins", [])
            for entry in found:
                try:
                    self.add(entry.load(), source="entry_point")
                except Exception as exc:
                    self.skipped.append({"name": entry.name, "reason": str(exc)})
                    logger.warning("Could not load plugin entry %s: %s", entry, exc)
        except Exception:
            pass

    # -------------------------------------------------------------- lifecycle
    def enable(self, name: str) -> bool:
        existed = str(name) in self.disabled
        self.disabled.discard(str(name))
        return existed

    def disable(self, name: str) -> None:
        self.disabled.add(str(name))

    def active_plugins(self) -> List[Any]:
        return [p for p in self.plugins if plugin_name(p) not in self.disabled]

    def get(self, name: str) -> Optional[Any]:
        for plugin in self.plugins:
            if plugin_name(plugin) == str(name):
                return plugin
        return None

    def of_type(self, plugin_type: str) -> List[Any]:
        kind = str(plugin_type or "").lower()
        result = []
        for plugin in self.active_plugins():
            declared = str(getattr(plugin, "plugin_type", "") or "").lower()
            if declared == kind or (isinstance(getattr(plugin, "PLUGIN_TYPE", None), str) and getattr(plugin, "PLUGIN_TYPE").lower() == kind):
                result.append(plugin)
        return result

    def describe(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for plugin in self.plugins:
            name = plugin_name(plugin)
            rows.append(
                {
                    "name": name,
                    "type": str(getattr(plugin, "plugin_type", "") or "hook"),
                    "api": plugin_api_version(plugin),
                    "version": str(getattr(plugin, "PLUGIN_VERSION", getattr(plugin, "__version__", "")) or ""),
                    "enabled": name not in self.disabled,
                    "source": self.sources.get(name, "unknown"),
                    "hooks": [hook for hook in HOOKS if callable(getattr(plugin, hook, None))],
                }
            )
        return rows

    def register(self, downloader: Any) -> None:
        for plugin in self.active_plugins():
            func = getattr(plugin, "register", None)
            if callable(func):
                try:
                    func(downloader)
                except Exception as exc:
                    logger.warning("Plugin register failed: %s", exc)

    def call(self, plugin_type: str, method: str, *args: Any, **kwargs: Any) -> List[Any]:
        """Call *method* on every enabled plugin of *plugin_type*."""
        results: List[Any] = []
        for plugin in self.of_type(plugin_type):
            func = getattr(plugin, method, None)
            if callable(func):
                try:
                    results.append(func(*args, **kwargs))
                except Exception as exc:
                    logger.warning("Plugin %s.%s failed: %s", plugin_name(plugin), method, exc)
        return results

    def run_hook(self, hook: str, *args: Any) -> List[Any]:
        """Call *hook* on every enabled plugin. Errors are logged and ignored."""
        results: List[Any] = []
        for plugin in self.active_plugins():
            func = getattr(plugin, hook, None)
            if callable(func):
                try:
                    results.append(func(*args))
                except Exception as exc:
                    logger.warning("Plugin hook %s failed: %s", hook, exc)
        return results


__all__ = [
    "HOOKS",
    "PLUGIN_API_VERSION",
    "PLUGIN_TYPES",
    "PluginManager",
    "TRUST_ENV",
    "default_plugin_dirs",
    "plugin_api_version",
    "plugin_name",
]
