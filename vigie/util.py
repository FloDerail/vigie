"""Utilitaires partagés : exécution sûre de commandes, lecture sysfs, formatage."""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence


class CommandError(RuntimeError):
    """Échec d'une commande externe."""


def read_text(path: str | Path, default: str | None = None) -> str | None:
    """Lit un petit fichier (sysfs) sans lever d'exception."""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, ValueError):
        return default


def read_int(path: str | Path, default: int | None = None) -> int | None:
    value = read_text(path)
    if value is None:
        return default
    match = re.match(r"-?\d+", value)
    return int(match.group()) if match else default


def read_float(path: str | Path, default: float | None = None) -> float | None:
    value = read_text(path)
    if value is None:
        return default
    match = re.match(r"-?\d+(?:\.\d+)?", value)
    return float(match.group()) if match else default


def run(
    cmd: Sequence[str],
    timeout: float = 8.0,
    *,
    env: dict[str, str] | None = None,
    check: bool = False,
    stdin: object | None = None,
    input: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Exécute une commande **sans shell** (arguments déjà séparés).

    Aucune donnée non fiable n'est interprétée : `shell=False` est forcé.
    """
    try:
        result = subprocess.run(  # noqa: S603 - arguments fixes, pas de shell
            list(cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            shell=False,
            check=False,
            stdin=stdin,
            input=input,
        )
    except FileNotFoundError as exc:
        if check:
            raise CommandError(f"commande introuvable : {cmd[0]}") from exc
        return subprocess.CompletedProcess(list(cmd), 127, "", str(exc))
    except subprocess.TimeoutExpired as exc:
        if check:
            raise CommandError(f"délai dépassé : {' '.join(cmd)}") from exc
        return subprocess.CompletedProcess(list(cmd), 124, exc.stdout or "", "timeout")
    if check and result.returncode != 0:
        raise CommandError(f"{' '.join(cmd)} a échoué : {result.stderr.strip()}")
    return result


def which(name: str) -> str | None:
    from shutil import which as _which

    return _which(name)


def human_mb(value: float | None) -> str:
    if value is None:
        return "n/d"
    if value >= 1024:
        return f"{value / 1024:.1f} Gio"
    return f"{value:.0f} Mio"


def human_bytes(value: float | None) -> str:
    if value is None:
        return "n/d"
    units = ["o", "Kio", "Mio", "Gio", "Tio"]
    size = float(value)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.0f} {unit}" if unit == "o" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} Tio"


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def utc_now() -> float:
    return datetime.now(tz=timezone.utc).timestamp()


def iso(ts: float | None) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def short_iso(ts: float | None) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


_URL_RE = re.compile(r"\b(?:https?|ftp)://\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]{2,}\b")
_HOME_RE = re.compile(r"/home/[^/\s]+")


def anonymize(text: str) -> str:
    """Neutralise URL, courriels et chemins personnels dans un rapport."""
    home = str(Path.home())
    text = text.replace(home, "~")
    text = _URL_RE.sub("<url>", text)
    text = _EMAIL_RE.sub("<courriel>", text)
    text = _HOME_RE.sub("~", text)
    return text


def safe_percent(used: float, total: float) -> float:
    if total <= 0:
        return 0.0
    return clamp(used / total * 100.0, 0.0, 100.0)


def tail_lines(lines: Iterable[str], limit: int) -> list[str]:
    """Garde les `limit` dernières lignes sans charger un flux complet en mémoire."""
    from collections import deque

    buffer: deque[str] = deque(maxlen=limit)
    for line in lines:
        buffer.append(line)
    return list(buffer)
