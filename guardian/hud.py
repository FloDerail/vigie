"""Petite bulle d'état pendant la dictée, sans jamais voler le focus.

Deux affichages possibles, choisis automatiquement :

* **fenêtre flottante** (par défaut) : une fenêtre XWayland de type `POPUP`, dessinée
  en haut de l'écran où se trouve la souris. Elle ne prend ni le focus ni
  l'activation, donc le texte dicté continue de partir dans le champ visé. C'est
  le seul affichage visible quand « Ne pas déranger » est actif.
* **notification native** : repli quand XWayland ou GTK3 est indisponible
  (`notify-send`), remplaçable et refermable, mais masquée par « Ne pas déranger ».
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .util import run

MIC_ICON = "audio-input-microphone-symbolic"
DEFAULT_TIMEOUT_MS = 20000
OVERLAY_MODULE = "guardian.bubble_overlay"

#: Résultat de la détection XWayland/GTK3 (une seule vérification par processus).
_OVERLAY_SUPPORTED: bool | None = None


def overlay_supported() -> bool:
    """Vrai si une fenêtre GTK3 peut être dessinée via XWayland sur cette session."""
    global _OVERLAY_SUPPORTED
    if _OVERLAY_SUPPORTED is not None:
        return _OVERLAY_SUPPORTED
    if not os.environ.get("DISPLAY"):
        _OVERLAY_SUPPORTED = False
        return False
    result = run(
        [sys.executable, "-c", "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk"],
        timeout=25,
    )
    _OVERLAY_SUPPORTED = result.returncode == 0
    return _OVERLAY_SUPPORTED


def banners_enabled() -> bool:
    """« Ne pas déranger » désactivé : les notifications sont-elles visibles ?"""
    result = run(["gsettings", "get", "org.gnome.desktop.notifications", "show-banners"], timeout=5)
    if result.returncode != 0:
        return True
    return "true" in (result.stdout or "").lower()


def describe(config: Any = None) -> dict[str, object]:
    """Diagnostic de la bulle : mode retenu et raison, pour `dictate --state`."""
    enabled = bool(config.get("dictation.bubble", True)) if config is not None else True
    overlay = overlay_supported()
    banners = banners_enabled()
    notifications = shutil.which("notify-send") is not None
    if not enabled:
        mode = "désactivée"
    elif overlay:
        mode = "fenêtre flottante (XWayland, visible même en « Ne pas déranger »)"
    elif notifications:
        mode = "notification native" + ("" if banners else " — invisible : « Ne pas déranger » actif")
    else:
        mode = "aucune (ni XWayland ni notify-send)"
    return {"enabled": enabled, "mode": mode, "overlay": overlay, "banners": banners, "notify_send": notifications}


@dataclass
class Bubble:
    """Poignée sur une notification remplaçable (repli)."""

    hud: "Hud"
    identifier: int | None = None
    title: str = ""
    body: str = ""
    visible: bool = field(default=False)

    def update(self, body: str, title: str | None = None, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> bool:
        if self.identifier is None:
            return False
        self.body = body
        if title is not None:
            self.title = title
        return self.hud._send(self.title, self.body, timeout_ms, replace_id=self.identifier)

    def close(self) -> bool:
        if self.identifier is None:
            return False
        ok = self.hud.close(self.identifier)
        self.visible = False
        self.identifier = None
        return ok


@dataclass
class OverlayBubble:
    """Poignée sur la fenêtre flottante : une ligne JSON par mise à jour."""

    process: Any = None
    title: str = ""
    body: str = ""
    visible: bool = False

    def _write(self, payload: dict) -> bool:
        if self.process is None or self.process.stdin is None:
            return False
        if self.process.poll() is not None:
            return False
        try:
            self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            return False
        return True

    def update(self, body: str, title: str | None = None, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> bool:
        if title is not None:
            self.title = title
        self.body = body
        return self._write({"title": self.title, "body": self.body, "timeout_ms": timeout_ms})

    def close(self) -> bool:
        if self.process is None:
            return False
        self._write({"close": True})
        try:
            if self.process.stdin is not None:
                self.process.stdin.close()
            self.process.wait(timeout=2)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self.process.terminate()
        self.visible = False
        return True


@dataclass
class Hud:
    """Affiche une bulle d'état ; inerte si rien n'est disponible."""

    enabled: bool = True
    app_name: str = "Linux Guardian"
    icon: str = MIC_ICON
    overlay: bool = False
    config: Any = None
    _available: bool | None = None

    @property
    def available(self) -> bool:
        if self._available is None:
            self._available = shutil.which("notify-send") is not None
        return self._available

    @property
    def use_overlay(self) -> bool:
        return bool(self.enabled and self.overlay and overlay_supported())

    def show(
        self,
        title: str,
        body: str,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        icon: str = "",
    ) -> "Bubble | OverlayBubble":
        if self.enabled and self.use_overlay:
            overlay = self._spawn_overlay(title, body, timeout_ms)
            if overlay is not None:
                return overlay
        bubble = Bubble(self, title=title, body=body)
        if not self.enabled or not self.available:
            return bubble
        identifier = self._send(title, body, timeout_ms, icon=icon)
        if identifier is not None:
            bubble.identifier = identifier
            bubble.visible = True
        return bubble

    def close(self, identifier: int) -> bool:
        result = run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.Notifications",
                "--object-path",
                "/org/freedesktop/Notifications",
                "--method",
                "org.freedesktop.Notifications.CloseNotification",
                str(identifier),
            ],
            timeout=5,
        )
        return result.returncode == 0

    # --- interne ----------------------------------------------------------
    def _spawn_overlay(self, title: str, body: str, timeout_ms: int) -> OverlayBubble | None:  # noqa: D401
        """Lance la fenêtre flottante ; `None` si elle ne démarre pas."""
        env = dict(os.environ)
        env["GDK_BACKEND"] = "x11"
        root = str(Path(__file__).resolve().parent.parent)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = root + (os.pathsep + existing if existing else "")
        anchor = "bas"
        if self.config is not None:
            anchor = str(self.config.get("dictation.bubble_anchor", "bas") or "bas").lower()
        extra = ["--anchor", "top" if anchor.startswith("h") else "bottom"]
        try:
            process = subprocess.Popen(  # noqa: S603 - commande constante, sans shell
                [sys.executable, "-m", OVERLAY_MODULE, *extra],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                text=True,
                bufsize=1,
            )
        except OSError:
            return None
        bubble = OverlayBubble(process=process, title=title, body=body)
        if not bubble._write({"title": title, "body": body, "timeout_ms": timeout_ms}):
            bubble.close()
            return None
        bubble.visible = True
        return bubble

    def _send(
        self,
        title: str,
        body: str,
        timeout_ms: int,
        replace_id: int | None = None,
        icon: str = "",
    ) -> int | None:
        command = [
            "notify-send",
            "--print-id",
            "--transient",
            "--app-name",
            self.app_name,
            "--icon",
            icon or self.icon,
            "--expire-time",
            str(timeout_ms),
        ]
        if replace_id is not None:
            command += ["--replace-id", str(replace_id)]
        command += [title, body]
        result = run(command, timeout=6)
        if result.returncode != 0:
            return None
        try:
            return int((result.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None


def build_hud(config: Any = None) -> Hud:
    """Bulle activée par défaut ; `dictation.bubble = false` la désactive."""
    enabled = bool(config.get("dictation.bubble", True)) if config is not None else True
    return Hud(enabled=enabled, overlay=True, config=config)
