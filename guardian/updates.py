"""Détection des mises à jour disponibles, en lecture seule.

Linux Guardian **n'installe jamais** de mises à jour : il les liste, et laisse
l'utilisateur décider (gestionnaire GNOME, ou commande explicite). Aucune
élévation de privilège n'est demandée par ce module.
"""

from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass, field

from .util import run

APT_LINE_RE = re.compile(
    r"^(?P<name>[^\s/]+)/(?P<suite>\S+)\s+(?P<version>\S+)\s+(?P<arch>\S+)(?:\s+\[.*?:\s*(?P<from>[^\]]+)\])?"
)
SNAP_HEADER = ("Name", "Version", "Rev", "Size", "Publisher", "Notes")


@dataclass
class UpdateEntry:
    source: str
    name: str
    version: str = ""
    current: str = ""
    extra: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "source": self.source,
            "name": self.name,
            "version": self.version,
            "current": self.current,
            "extra": self.extra,
        }


@dataclass
class UpdatesReport:
    entries: list[UpdateEntry] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    checked_at: float = field(default_factory=time.time)

    @property
    def count(self) -> int:
        return len(self.entries)

    def by_source(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self.entries:
            counts[entry.source] = counts.get(entry.source, 0) + 1
        return counts

    def as_dict(self) -> dict[str, object]:
        return {
            "count": self.count,
            "by_source": self.by_source(),
            "entries": [entry.as_dict() for entry in self.entries],
            "errors": self.errors,
            "checked_at": self.checked_at,
        }


def check_apt(timeout: float = 45.0) -> tuple[list[UpdateEntry], str | None]:
    """Paquets APT pouvant être mis à jour (lecture seule, sans privilège)."""
    if shutil.which("apt") is None:
        return [], "apt absent"
    result = run(["apt", "list", "--upgradable"], timeout=timeout, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:200]
        return [], detail or f"apt a renvoyé le code {result.returncode}"
    entries: list[UpdateEntry] = []
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if not line or line.startswith("Listing") or line.startswith("En train"):
            continue
        match = APT_LINE_RE.match(line)
        if not match:
            continue
        entries.append(
            UpdateEntry(
                source="apt",
                name=match.group("name"),
                version=match.group("version"),
                current=(match.group("from") or "").strip(),
                extra=match.group("suite") or "",
            )
        )
    return entries, None


def check_flatpak(timeout: float = 45.0) -> tuple[list[UpdateEntry], str | None]:
    """Mises à jour Flatpak disponibles (relève distante, lecture seule)."""
    if shutil.which("flatpak") is None:
        return [], "flatpak absent"
    result = run(
        ["flatpak", "remote-ls", "--updates", "--columns=application,branch"],
        timeout=timeout,
    )
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:200]
        return [], detail or f"flatpak a renvoyé le code {result.returncode}"
    entries: list[UpdateEntry] = []
    for line in (result.stdout or "").splitlines():
        parts = line.strip().split("\t")
        if not parts or not parts[0]:
            continue
        entries.append(
            UpdateEntry(
                source="flatpak",
                name=parts[0],
                version=parts[1] if len(parts) > 1 else "",
            )
        )
    return entries, None


def check_snap(timeout: float = 45.0) -> tuple[list[UpdateEntry], str | None]:
    """Mises à jour Snap disponibles."""
    if shutil.which("snap") is None:
        return [], "snap absent"
    result = run(["snap", "refresh", "--list"], timeout=timeout)
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:200]
        return [], detail or f"snap a renvoyé le code {result.returncode}"
    entries: list[UpdateEntry] = []
    for line in (result.stdout or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(SNAP_HEADER[0]):
            continue
        parts = stripped.split()
        if len(parts) < 3:
            continue
        entries.append(
            UpdateEntry(source="snap", name=parts[0], version=parts[1], current=parts[2])
        )
    return entries, None


def check_updates(timeout: float = 45.0) -> UpdatesReport:
    """Interroge les trois sources, sans jamais rien installer."""
    report = UpdatesReport()
    sources = (("apt", check_apt), ("flatpak", check_flatpak), ("snap", check_snap))
    for name, checker in sources:
        try:
            entries, error = checker(timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - une source défaillante ne doit pas tout bloquer
            report.errors.append(f"{name} : {exc}")
            continue
        report.entries.extend(entries)
        if error:
            report.errors.append(f"{name} : {error}")
    return report


#: Commandes proposées à l'utilisateur (jamais exécutées par Linux Guardian).
HINTS: tuple[tuple[str, str], ...] = (
    ("apt", "sudo apt update && sudo apt upgrade"),
    ("flatpak", "flatpak update"),
    ("snap", "sudo snap refresh"),
)


def update_hint(source: str) -> str:
    for name, command in HINTS:
        if name == source:
            return command
    return ""


def open_update_manager() -> tuple[bool, str]:
    """Ouvre le gestionnaire de mises à jour GNOME (action de l'utilisateur)."""
    if shutil.which("gnome-software") is None:
        return False, "gnome-software absent : utilisez les commandes indiquées"
    result = run(["gnome-software", "--mode=updates"], timeout=8.0)
    if result.returncode != 0:
        return False, (result.stderr or "").strip()[:200] or "ouverture impossible"
    return True, "gestionnaire de mises à jour ouvert"
