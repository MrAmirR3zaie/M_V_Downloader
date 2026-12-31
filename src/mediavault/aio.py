"""Async wrappers for MediaVault. Blocking work runs in worker threads."""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Callable, Dict, Iterable, List, Optional, Union
from pathlib import Path

from .downloader import MVDownloader
from .events import EventBus, EventType
from .models import DownloadResult, MediaType


class AsyncMVDownloader:
    """Run :class:`MVDownloader` methods without blocking an asyncio event loop.

    Example::

        async with AsyncMVDownloader(output_dir="downloads") as dl:
            result = await dl.music("https://www.youtube.com/watch?v=...")
    """

    def __init__(
        self,
        downloader: Optional[MVDownloader] = None,
        **kwargs: Any,
    ) -> None:
        self._dl = downloader or MVDownloader(**kwargs)

    @property
    def sync(self) -> MVDownloader:
        """The wrapped synchronous downloader."""
        return self._dl

    @property
    def events(self) -> EventBus:
        return self._dl.events

    def on(self, event: Union[EventType, str], handler: Callable[..., Any], **kwargs: Any) -> Callable[[], None]:
        """Register a (sync or async) event handler."""
        return self._dl.on(event, handler, **kwargs)

    async def _run(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(func, *args, **kwargs)
        except asyncio.CancelledError:
            self._dl.cancel()
            raise

    async def download(self, url: str, media_type: MediaType = MediaType.VIDEO, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.download, url, media_type, **kwargs)

    async def music(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.music, url, **kwargs)

    async def audio(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.audio, url, **kwargs)

    async def video(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.video, url, **kwargs)

    async def playlist(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.playlist, url, **kwargs)

    async def channel(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.channel, url, **kwargs)

    async def subtitles(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.subtitles, url, **kwargs)

    async def preview(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.preview, url, **kwargs)

    async def clip(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.clip, url, **kwargs)

    async def gif(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.gif, url, **kwargs)

    async def chapters(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.chapters, url, **kwargs)

    async def thumbnail(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.thumbnail, url, **kwargs)

    async def live(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.live, url, **kwargs)

    async def chunked(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.chunked, url, **kwargs)

    async def summary(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.summary, url, **kwargs)

    async def transcript(self, url: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.transcript, url, **kwargs)

    async def translated_subtitles(self, url: str, target_lang: str, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.translated_subtitles, url, target_lang, **kwargs)

    async def info(self, url: str, **kwargs: Any) -> Dict[str, Any]:
        return await self._run(self._dl.info, url, **kwargs)

    async def formats(self, url: str) -> List[Dict[str, Any]]:
        return await self._run(self._dl.formats, url)

    async def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        return await self._run(self._dl.search, query, limit)

    async def comments(self, url: str, limit: int = 20) -> List[Dict[str, Any]]:
        return await self._run(self._dl.comments, url, limit)

    async def lyrics(self, url: str, **kwargs: Any) -> Dict[str, Any]:
        return await self._run(self._dl.lyrics, url, **kwargs)

    async def suggest(self, url: str) -> Dict[str, Any]:
        return await self._run(self._dl.suggest, url)

    async def schedule(self, url: str, when: Any = None, media_type: MediaType = MediaType.VIDEO, **kwargs: Any) -> DownloadResult:
        return await self._run(self._dl.schedule, url, when, media_type, **kwargs)

    async def batch(
        self,
        urls: Optional[Iterable[str]] = None,
        *,
        urls_file: Optional[Union[str, Path]] = None,
        media_type: MediaType = MediaType.VIDEO,
        max_workers: int = 1,
        **kwargs: Any,
    ) -> List[DownloadResult]:
        return await self._run(
            self._dl.batch,
            urls,
            urls_file=urls_file,
            media_type=media_type,
            max_workers=max_workers,
            **kwargs,
        )

    async def parallel(
        self,
        urls: Iterable[str],
        media_type: MediaType = MediaType.MUSIC,
        max_workers: int = 5,
        **kwargs: Any,
    ) -> List[DownloadResult]:
        """Download several URLs with async concurrency and a worker limit."""
        items = list(urls)
        semaphore = asyncio.Semaphore(max(1, int(max_workers)))

        async def one(url: str) -> DownloadResult:
            async with semaphore:
                try:
                    return await self.download(url, media_type, **kwargs)
                except Exception as exc:
                    return DownloadResult(url=url, ok=False, error=str(exc), media_type=MediaType(media_type))

        if not items:
            return []
        return list(await asyncio.gather(*(one(url) for url in items)))

    async def iter_progress(self, queue_size: int = 100) -> AsyncIterator[Dict[str, Any]]:
        """Yield progress events from the wrapped downloader as they arrive."""
        queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=queue_size)
        loop = asyncio.get_running_loop()

        def handler(event: Any) -> None:
            data = getattr(event, "data", event)
            try:
                loop.call_soon_threadsafe(queue.put_nowait, dict(data))
            except Exception:
                pass

        unsubscribe = self._dl.on(EventType.DOWNLOAD_PROGRESS, handler)
        try:
            while True:
                yield await queue.get()
        finally:
            unsubscribe()

    def pause(self) -> None:
        self._dl.pause()

    def resume(self) -> None:
        self._dl.resume()

    def cancel(self) -> None:
        self._dl.cancel()

    async def aclose(self) -> None:
        self._dl.cancel()

    async def __aenter__(self) -> "AsyncMVDownloader":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._dl, name)


__all__ = ["AsyncMVDownloader"]
