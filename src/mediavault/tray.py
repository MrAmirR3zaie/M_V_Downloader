"""System tray icon (optional, needs ``pystray`` and ``Pillow``)."""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Optional

from .exceptions import MVDError

logger = logging.getLogger("mediavault")


def tray_available() -> bool:
    """Return True when pystray and Pillow can be imported."""
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401

        return True
    except Exception:
        return False


def _make_image() -> Any:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (64, 64), (48, 44, 122))
    draw = ImageDraw.Draw(image)
    draw.rectangle((12, 14, 20, 46), fill=(255, 255, 255))
    draw.polygon([(22, 22), (38, 14), (38, 46), (22, 38)], fill=(255, 255, 255))
    draw.rectangle((40, 30, 54, 46), fill=(255, 255, 255))
    return image


class TrayApp:
    """Wrap pystray with callbacks for pause, resume, cancel, show and quit."""

    def __init__(
        self,
        *,
        on_show: Optional[Callable[[], None]] = None,
        on_pause: Optional[Callable[[], None]] = None,
        on_resume: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
        title: str = "MediaVault",
    ):
        if not tray_available():
            raise MVDError(
                "The system tray needs pystray and Pillow. Install them with: "
                "pip install 'mediavault[tray]'"
            )
        self.on_show = on_show
        self.on_pause = on_pause
        self.on_resume = on_resume
        self.on_cancel = on_cancel
        self.on_quit = on_quit
        self.title = title
        self._icon: Any = None
        self._thread: Optional[threading.Thread] = None

    def _menu(self) -> Any:
        import pystray

        def call(callback: Optional[Callable[[], None]]) -> None:
            if callback is None:
                return
            try:
                callback()
            except Exception:
                logger.debug("Tray callback failed", exc_info=True)

        items = []
        if self.on_show:
            items.append(pystray.MenuItem("Open MediaVault", lambda icon, item: call(self.on_show), default=True))
        if self.on_pause:
            items.append(pystray.MenuItem("Pause", lambda icon, item: call(self.on_pause)))
        if self.on_resume:
            items.append(pystray.MenuItem("Resume", lambda icon, item: call(self.on_resume)))
        if self.on_cancel:
            items.append(pystray.MenuItem("Cancel downloads", lambda icon, item: call(self.on_cancel)))
        items.append(pystray.Menu.SEPARATOR)
        items.append(pystray.MenuItem("Exit", lambda icon, item: self.stop()))
        return pystray.Menu(*items)

    def start(self, daemon: bool = True) -> "TrayApp":
        """Start the tray icon in a background thread."""
        import pystray

        if self._icon is not None:
            return self
        self._icon = pystray.Icon(
            "mediavault", _make_image(), self.title, menu=self._menu()
        )
        if daemon:
            self._thread = threading.Thread(
                target=self._icon.run, daemon=True, name="mediavault-tray"
            )
            self._thread.start()
        else:
            self._icon.run()
        return self

    def stop(self) -> None:
        """Hide the icon and call ``on_quit``."""
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
        if self.on_quit:
            try:
                self.on_quit()
            except Exception:
                logger.debug("on_quit failed", exc_info=True)

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())


def launch_tray(**callbacks: Any) -> TrayApp:
    """Create and start the tray icon."""
    app = TrayApp(**callbacks)
    return app.start()


__all__ = ["TrayApp", "launch_tray", "tray_available"]
