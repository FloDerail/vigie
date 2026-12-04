"""Notifications bureau natives (GNOME / Wayland), sans effet de bord."""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass, field

from ..util import run

URGENCY = {"info": "low", "warning": "normal", "critical": "critical"}
EMOJI = {"info": "ℹ️", "warning": "⚠️", "critical": "⛔"}


@dataclass
class Notifier:
    """Envoi de notifications via `notify-send`, avec temporisation anti-spam."""

    enabled: bool = True
    cooldown_seconds: float = 600.0
    app_name: str = "Linux Guardian"
    _last: dict[str, float] = field(default_factory=dict)
    _available: bool | None = None

    @property
    def available(self) -> bool:
        if self._available is None:
            self._available = shutil.which("notify-send") is not None
        return self._available

    def notify(self, title: str, body: str, severity: str = "warning", key: str | None = None) -> bool:
        """Affiche une notification. Renvoie True si réellement envoyée."""
        if not self.enabled or not self.available:
            return False
        dedup_key = key or title
        now = time.monotonic()
        if now - self._last.get(dedup_key, 0.0) < self.cooldown_seconds:
            return False
        self._last[dedup_key] = now

        prefix = EMOJI.get(severity, "")
        full_title = f"{prefix} {title}".strip()
        result = run(
            [
                "notify-send",
                "--app-name",
                self.app_name,
                "--urgency",
                URGENCY.get(severity, "normal"),
                "--icon",
                "utilities-system-monitor-symbolic",
                full_title,
                body[:400],
            ],
            timeout=5.0,
        )
        return result.returncode == 0


from .voice import Speaker, build_speaker, set_voice, voice_flag_disabled, voice_flag_enabled  # noqa: E402

__all__ = [
    "Notifier",
    "Speaker",
    "build_speaker",
    "set_voice",
    "voice_flag_disabled",
    "voice_flag_enabled",
]
