"""Annonces vocales optionnelles des alertes (speech-dispatcher, sans dépendance externe).

Principes retenus pour ne pas dénaturer le logiciel :

* **désactivé par défaut** : la voix est une option, jamais une surprise ;
* **une seule annonce par cycle**, la plus grave, avec temporisation et quota horaire ;
* **texte court et nettoyé** : aucune URL, aucun chemin personnel, unités prononçables ;
* **aucune dépendance nouvelle** : `spd-say` (speech-dispatcher) est déjà présent
  sur Zorin OS ; en son absence, le module se désactive silencieusement.
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths
from ..util import run, which

SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}

#: Remplacements pour une prononciation correcte en français.
SPOKEN_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("Kio/s", " kilo-octets par seconde"),
    ("Mio/s", " méga-octets par seconde"),
    ("Gio", " gigaoctets"),
    ("Mio", " mégaoctets"),
    ("Kio", " kilo-octets"),
    ("°C", " degrés"),
    ("%", " pour cent"),
    ("CPU", "processeur"),
    ("GPU", "carte graphique"),
    ("PSI", "pression système"),
    ("swap", "mémoire d'échange"),
    ("OOM", "saturation mémoire"),
)

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\u2190-\u21FF\u2B00-\u2BFF]",
    flags=re.UNICODE,
)
_URL_RE = re.compile(r"\b(?:https?|ftp)://\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]{2,}\b")
_PATH_RE = re.compile(r"(?:/[\w.\-]+){2,}/?")
_SPACE_RE = re.compile(r"\s+")
_BACKTICK_RE = re.compile(r"[`*_>#]")

#: Longueur maximale prononcée (environ 12 secondes de parole).
MAX_SPOKEN_CHARS = 180


def voice_flag_enabled() -> Path:
    """Fichier d'activation immédiate des annonces vocales."""
    return paths.state_dir() / "VOICE_ENABLED"


def voice_flag_disabled() -> Path:
    """Fichier de coupure immédiate, prioritaire sur la configuration."""
    return paths.state_dir() / "VOICE_DISABLED"


@dataclass
class Speaker:
    """Prononce les alertes les plus graves, avec quota et temporisation."""

    enabled: bool = False
    min_severity: str = "critical"
    language: str = "fr"
    rate: int = 0
    volume: int = -10
    cooldown_seconds: float = 120.0
    max_per_hour: int = 6
    _last_spoken: float = field(default=0.0)
    _history: deque[float] = field(default_factory=lambda: deque(maxlen=64))
    _available: bool | None = None
    _failure_count: int = 0

    # --- disponibilité ----------------------------------------------------
    @property
    def available(self) -> bool:
        if self._available is None:
            self._available = which("spd-say") is not None
        return self._available

    @property
    def active(self) -> bool:
        """État effectif : fichier de coupure > fichier d'activation > configuration."""
        if voice_flag_disabled().exists():
            return False
        if voice_flag_enabled().exists():
            return True
        return self.enabled

    # --- API --------------------------------------------------------------
    def announce(self, message: str, severity: str = "warning", title: str = "") -> bool:
        """Prononce un message si l'option est active et si les seuils le permettent."""
        if not self.active or not self.available:
            return False
        if SEVERITY_RANK.get(severity, 0) < SEVERITY_RANK.get(self.min_severity, 2):
            return False
        now = time.monotonic()
        if now - self._last_spoken < self.cooldown_seconds:
            return False
        recent = [stamp for stamp in self._history if now - stamp < 3600]
        if len(recent) >= self.max_per_hour:
            return False

        text = self.compose(message, title)
        if not text:
            return False

        result = run(
            [
                "spd-say",
                "--language",
                self.language,
                "--rate",
                str(self.rate),
                "--volume",
                str(self.volume),
                text,
            ],
            timeout=6.0,
        )
        if result.returncode != 0:
            self._failure_count += 1
            if self._failure_count >= 3:
                # speech-dispatcher indisponible : on cesse d'essayer sans bruit.
                self._available = False
            return False

        self._last_spoken = now
        self._history.append(now)
        return True

    # --- composition du texte --------------------------------------------
    def compose(self, message: str, title: str = "") -> str:
        """Construit une phrase courte, prononçable et sans donnée sensible."""
        parts = [title.strip()] if title.strip() else []
        parts.append(message.strip())
        text = ". ".join(part for part in parts if part)
        text = self.sanitize(text)
        if len(text) > MAX_SPOKEN_CHARS:
            # Coupe proprement sur le dernier séparateur avant la limite.
            truncated = text[:MAX_SPOKEN_CHARS]
            for separator in (". ", "; ", ", ", " "):
                index = truncated.rfind(separator)
                if index > MAX_SPOKEN_CHARS // 2:
                    truncated = truncated[:index]
                    break
            text = truncated.rstrip(" ,;:") + "."
        return text

    @staticmethod
    def sanitize(text: str) -> str:
        """Neutralise URL, courriels, chemins personnels, emoji et unités techniques."""
        cleaned = _URL_RE.sub(" ", text)
        cleaned = _EMAIL_RE.sub(" ", cleaned)
        cleaned = _PATH_RE.sub(" ", cleaned)
        cleaned = _BACKTICK_RE.sub("", cleaned)
        cleaned = _EMOJI_RE.sub(" ", cleaned)
        for source, target in SPOKEN_REPLACEMENTS:
            cleaned = cleaned.replace(source, target)
        cleaned = _SPACE_RE.sub(" ", cleaned).strip()
        return cleaned


#: Longueur maximale lue pour une dictée (environ 20 secondes de parole).
MAX_DICTATION_CHARS = 280


def speak_text(text: str, config=None, max_chars: int = MAX_DICTATION_CHARS) -> tuple[bool, str]:
    """Prononce immédiatement un texte libre (dictée), hors quota d'alertes.

    Contrairement à :meth:`Speaker.announce`, aucune temporisation ni quota ne
    s'applique : la demande vient de l'utilisateur, qui doit entendre la phrase
    qu'il vient de dicter. La langue, le débit et le volume configurés sont
    conservés.

    Le fichier ``VOICE_DISABLED`` ne s'applique pas ici : il coupe les annonces
    d'alertes, alors que la lecture d'une dictée est pilotée par la seule option
    ``dictation.speak_transcript``, réglable dans les préférences.
    """
    spoken = Speaker.sanitize(" ".join(str(text or "").split()))
    if not spoken:
        return False, "rien à prononcer"
    if len(spoken) > max_chars:
        truncated = spoken[:max_chars]
        cut = truncated.rfind(" ")
        spoken = (truncated[:cut] if cut > max_chars // 2 else truncated).rstrip(" ,;:") + "…"

    speaker = build_speaker(config) if config is not None else Speaker()
    if not speaker.available:
        return False, "spd-say absent (speech-dispatcher)"

    result = run(
        [
            "spd-say",
            "--language", speaker.language,
            "--rate", str(speaker.rate),
            "--volume", str(speaker.volume),
            spoken,
        ],
        timeout=10.0,
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip().splitlines()
        reason = message[-1] if message else f"code {result.returncode}"
        return False, f"lecture refusée : {reason[:120]}"
    return True, f"{len(spoken)} caractères lus"


def build_speaker(config) -> Speaker:
    """Instancie le lecteur vocal à partir de la configuration."""
    return Speaker(
        enabled=bool(config.get("voice.enabled", False)),
        min_severity=str(config.get("voice.min_severity", "critical")),
        language=str(config.get("voice.language", "fr")),
        rate=int(config.get("voice.rate", 0)),
        volume=int(config.get("voice.volume", -10)),
        cooldown_seconds=float(config.get("voice.cooldown_seconds", 120)),
        max_per_hour=int(config.get("voice.max_per_hour", 6)),
    )


def set_voice(enabled: bool) -> bool:
    """Active ou coupe les annonces vocales immédiatement (fichiers d'état)."""
    paths.ensure_dirs()
    if enabled:
        if voice_flag_disabled().exists():
            voice_flag_disabled().unlink()
        voice_flag_enabled().write_text(f"activé le {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
    else:
        if voice_flag_enabled().exists():
            voice_flag_enabled().unlink()
        voice_flag_disabled().write_text(f"coupé le {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
    return enabled
