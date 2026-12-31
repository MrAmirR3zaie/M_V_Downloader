"""Retry policy with exponential backoff, jitter and error classification."""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Tuple, TypeVar

logger = logging.getLogger("mediavault")
T = TypeVar("T")

TRANSIENT_PATTERNS = (
    "timed out",
    "timeout",
    "connection reset",
    "connection refused",
    "connection aborted",
    "connection closed",
    "temporarily unavailable",
    "temporary failure",
    "http error 429",
    "http error 500",
    "http error 502",
    "http error 503",
    "http error 504",
    "too many requests",
    "rate limit",
    "network is unreachable",
    "name or service not known",
    "remote end closed",
    "eof occurred",
    "try again",
    "service unavailable",
    "bad gateway",
    "incomplete read",
)

PERMANENT_PATTERNS = (
    "invalid url",
    "http error 400",
    "http error 401",
    "http error 403",
    "http error 404",
    "unsupported url",
    "private video",
    "video unavailable",
    "ffmpeg was not found",
    "no space left",
    "permission denied",
    "sign in",
    "login required",
    "members-only",
    "drm",
)


def classify_error(exc: BaseException | str) -> str:
    """Return ``"transient"``, ``"permanent"`` or ``"unknown"`` for an error."""
    text = str(exc).lower()
    if any(needle in text for needle in PERMANENT_PATTERNS):
        return "permanent"
    if any(needle in text for needle in TRANSIENT_PATTERNS):
        return "transient"
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "transient"
    return "unknown"


def is_transient_error(exc: BaseException | str) -> bool:
    """Return True when retrying the same operation can help."""
    return classify_error(exc) != "permanent"


def backoff_delays(
    attempts: int,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    factor: float = 2.0,
    jitter: float = 0.25,
    rng: Optional[Any] = None,
) -> Tuple[float, ...]:
    """Return the delays before each retry (``attempts - 1`` values)."""
    generator = rng or random
    delays = []
    for index in range(max(0, attempts - 1)):
        raw = min(max_delay, base_delay * (factor ** index))
        spread = raw * max(0.0, min(1.0, jitter))
        value = raw + generator.uniform(-spread, spread)
        delays.append(round(max(0.0, value), 6))
    return tuple(delays)


@dataclass
class RetryPolicy:
    """Run a function again on transient failures with exponential backoff."""

    max_attempts: int = 3
    base_delay: float = 0.5
    max_delay: float = 8.0
    factor: float = 2.0
    jitter: float = 0.25
    retry_types: Tuple[type, ...] = field(default_factory=lambda: (Exception,))
    rng: Optional[Any] = None

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.base_delay < 0 or self.max_delay < 0:
            raise ValueError("delays must not be negative")

    def delay_for(self, attempt: int) -> float:
        """Delay after the given 1-based failed attempt."""
        delays = backoff_delays(
            attempt + 1,
            self.base_delay,
            self.max_delay,
            self.factor,
            self.jitter,
            self.rng,
        )
        return delays[-1] if delays else 0.0

    def should_retry(self, exc: BaseException, attempt: int) -> bool:
        if attempt >= self.max_attempts:
            return False
        if not isinstance(exc, self.retry_types):
            return False
        return is_transient_error(exc)

    def run(
        self,
        func: Callable[..., T],
        *args: Any,
        sleep: Callable[[float], None] = time.sleep,
        on_retry: Optional[Callable[[int, BaseException, float], None]] = None,
        cancel: Optional[threading.Event] = None,
        **kwargs: Any,
    ) -> T:
        """Call *func* and retry transient failures."""
        attempt = 1
        while True:
            try:
                return func(*args, **kwargs)
            except BaseException as exc:
                if not self.should_retry(exc, attempt):
                    raise
                delay = self.delay_for(attempt)
                logger.warning(
                    "Attempt %s/%s failed (%s). Retry in %.2fs.",
                    attempt,
                    self.max_attempts,
                    exc,
                    delay,
                )
                if on_retry:
                    try:
                        on_retry(attempt, exc, delay)
                    except Exception:
                        logger.debug("on_retry callback failed", exc_info=True)
                if cancel is not None:
                    if cancel.wait(delay):
                        raise
                else:
                    sleep(delay)
                attempt += 1


def retry_call(
    func: Callable[..., T],
    *args: Any,
    policy: Optional[RetryPolicy] = None,
    **kwargs: Any,
) -> T:
    """Shortcut for ``(policy or RetryPolicy()).run(func, *args, **kwargs)``."""
    return (policy or RetryPolicy()).run(func, *args, **kwargs)


__all__ = [
    "RetryPolicy",
    "backoff_delays",
    "classify_error",
    "is_transient_error",
    "retry_call",
]
