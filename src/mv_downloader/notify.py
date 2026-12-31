"""Notifications after downloads: system, Telegram and email."""

from __future__ import annotations

import logging
import platform
import shutil
import smtplib
import subprocess
from email.message import EmailMessage
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger("mv_downloader")


def system_notify(title: str, message: str) -> bool:
    """Show a desktop notification. Return True when a notifier was called."""
    system = platform.system()
    try:
        if system == "Darwin" and shutil.which("osascript"):
            script = (
                'display notification "{}" with title "{}"'
            ).format(_applescript_escape(message), _applescript_escape(title))
            subprocess.run(["osascript", "-e", script], check=False, timeout=10)
            return True
        if system == "Linux" and shutil.which("notify-send"):
            subprocess.run(["notify-send", title, message], check=False, timeout=10)
            return True
        if system == "Windows" and shutil.which("powershell"):
            script = (
                "[Windows.UI.Notifications.ToastNotificationManager, "
                "Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
                "$template = [Windows.UI.Notifications.ToastNotificationManager]"
                "::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]"
                "::ToastText02); $text = $template.GetElementsByTagName('text'); "
                "$text.Item(0).AppendChild($template.CreateTextNode('{}')) > $null; "
                "$text.Item(1).AppendChild($template.CreateTextNode('{}')) > $null; "
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('MV Downloader')"
                ".Show($toast)"
            ).format(_powershell_escape(title), _powershell_escape(message))
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", script], check=False, timeout=15
            )
            return True
    except Exception as exc:
        logger.debug("System notification failed: %s", exc)
    return False


def _applescript_escape(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _powershell_escape(text: str) -> str:
    return str(text).replace("'", "''").replace("\n", " ")


def send_telegram(
    token: str, chat_id: str, message: str, timeout: float = 10.0
) -> bool:
    """Send a message with a Telegram bot. Return True on success."""
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = Request(url, data=data, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8")
        return '"ok":true' in payload.replace(" ", "")
    except Exception as exc:
        logger.debug("Telegram notification failed: %s", exc)
        return False


def send_email(
    host: str,
    to: str,
    subject: str,
    body: str,
    port: int = 587,
    user: Optional[str] = None,
    password: Optional[str] = None,
    sender: Optional[str] = None,
    use_tls: bool = True,
    timeout: float = 15.0,
) -> bool:
    """Send a plain email with SMTP. Return True on success."""
    if not host or not to:
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender or user or to
    message["To"] = to
    message.set_content(body)
    try:
        with smtplib.SMTP(host, int(port), timeout=timeout) as client:
            if use_tls:
                client.starttls()
            if user and password:
                client.login(user, password)
            client.send_message(message)
        return True
    except Exception as exc:
        logger.debug("Email notification failed: %s", exc)
        return False


def notify(title: str, message: str, config: Optional[Mapping[str, Any]] = None) -> Dict[str, bool]:
    """Send *message* over every channel enabled in *config*.

    Supported keys: ``system`` (bool), ``telegram_token``, ``telegram_chat_id``,
    ``email_host``, ``email_to``, ``email_port``, ``email_user``, ``email_password``,
    ``email_tls``. Returns a map of channel -> success.
    """
    cfg = dict(config or {})
    sent: Dict[str, bool] = {}
    if cfg.get("system"):
        sent["system"] = system_notify(title, message)
    token = cfg.get("telegram_token")
    chat = cfg.get("telegram_chat_id") or cfg.get("telegram_chat")
    if token and chat:
        sent["telegram"] = send_telegram(str(token), str(chat), f"{title}\n{message}")
    if cfg.get("email_host") and cfg.get("email_to"):
        sent["email"] = send_email(
            host=str(cfg["email_host"]),
            to=str(cfg["email_to"]),
            subject=title,
            body=message,
            port=int(cfg.get("email_port") or 587),
            user=cfg.get("email_user"),
            password=cfg.get("email_password"),
            sender=cfg.get("email_from") or cfg.get("email_user"),
            use_tls=bool(cfg.get("email_tls", True)),
        )
    return sent


__all__ = ["system_notify", "send_telegram", "send_email", "notify"]
