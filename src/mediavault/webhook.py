"""Signed webhook delivery with retry, timeout and HMAC-SHA256 signatures."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import uuid
from typing import Any, Callable, Dict, Mapping, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .retry import RetryPolicy

logger = logging.getLogger("mediavault")
Transport = Callable[[Dict[str, str], bytes, float], int]


def sign_body(secret: str, body: bytes, timestamp: str) -> str:
    """Return ``sha256=<hex>`` for ``timestamp.body`` with *secret*."""
    message = f"{timestamp}.".encode("utf-8") + body
    digest = hmac.new(str(secret).encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, body: bytes, timestamp: str, signature: str) -> bool:
    """Check a signature made by :func:`sign_body`."""
    expected = sign_body(secret, body, timestamp)
    return hmac.compare_digest(expected, str(signature or ""))


def urllib_transport(headers: Dict[str, str], body: bytes, timeout: float) -> int:
    request = Request(
        headers.get("X-MediaVault-URL", ""),
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return int(getattr(response, "status", None) or response.getcode() or 200)
    except HTTPError as exc:
        return int(exc.code)
    except (URLError, TimeoutError, OSError) as exc:
        raise ConnectionError(str(exc)) from exc


class WebhookSender:
    """Send JSON event notifications to one HTTP endpoint."""

    def __init__(
        self,
        url: str,
        secret: Optional[str] = None,
        timeout: float = 5.0,
        max_attempts: int = 3,
        base_delay: float = 0.5,
        max_delay: float = 4.0,
        transport: Optional[Transport] = None,
        headers: Optional[Mapping[str, str]] = None,
        retry: Optional[RetryPolicy] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.url = str(url or "").strip()
        if not self.url.startswith(("http://", "https://")):
            raise ValueError("Webhook URL must start with http:// or https://")
        self.secret = str(secret) if secret else None
        self.timeout = float(timeout)
        self.transport = transport or urllib_transport
        self.headers = dict(headers or {})
        self.sleep = sleep
        self.retry = retry or RetryPolicy(
            max_attempts=int(max_attempts),
            base_delay=float(base_delay),
            max_delay=float(max_delay),
            jitter=0.0,
        )

    def build_request(
        self, event: str, data: Mapping[str, Any]
    ) -> tuple[Dict[str, str], bytes]:
        """Return headers and body for one event (without sending it)."""
        delivery = uuid.uuid4().hex
        timestamp = str(int(time.time()))
        created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(timestamp)))
        payload = {
            "id": delivery,
            "event": str(event),
            "created_at": created,
            "timestamp": int(timestamp),
            "data": dict(data),
        }
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "mediavault-webhook/1.0 (https://github.com/MrAmirR3zaie)",
            "X-MediaVault-Event": str(event),
            "X-MediaVault-Delivery": delivery,
            "X-MediaVault-Timestamp": timestamp,
        }
        headers.update(self.headers)
        if self.secret:
            headers["X-MediaVault-Signature"] = sign_body(self.secret, body, timestamp)
        return headers, body

    def send(self, event: str, data: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        """Deliver one event. Return a result dict; never raises."""
        headers, body = self.build_request(event, data or {})
        attempts = 0
        last_error: Optional[str] = None
        status: Optional[int] = None

        def post() -> int:
            nonlocal attempts, status
            attempts += 1
            call_headers = dict(headers)
            call_headers.setdefault("X-MediaVault-URL", self.url)
            code = int(self.transport(call_headers, body, self.timeout))
            status = code
            if 200 <= code < 300:
                return code
            # 4xx (except 408/429) is permanent; do not retry.
            if 400 <= code < 500 and code not in (408, 429):
                return code
            # 5xx and retryable 4xx raise so the retry policy runs again.
            raise ConnectionError(f"Webhook returned HTTP {code}")

        try:
            code = self.retry.run(post, sleep=self.sleep)
            if 200 <= code < 300:
                return {"ok": True, "status": code, "attempts": attempts, "error": None}
            last_error = f"Webhook returned HTTP {code}"
            return {"ok": False, "status": code, "attempts": attempts, "error": last_error}
        except Exception as exc:
            last_error = last_error or str(exc)
            logger.warning("Webhook to %s failed: %s", self.url, last_error)
            return {
                "ok": False,
                "status": status,
                "attempts": attempts,
                "error": last_error,
            }

    def __call__(self, event: Any, data: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        """Allow use as an EventBus handler."""
        name = getattr(event, "type", event)
        if hasattr(name, "value"):
            name = name.value
        payload = getattr(event, "data", None)
        if payload is None:
            payload = data or {}
        return self.send(str(name), payload)


__all__ = ["WebhookSender", "sign_body", "verify_signature", "urllib_transport"]
