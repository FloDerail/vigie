"""Chronologie des anomalies et analyse des arrêts non propres (gels, coupures)."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..database import Database, Event
from ..util import run
from .journal import Finding, JournalScanner


@dataclass
class TimelineEntry:
    ts: float
    source: str
    category: str
    severity: str
    text: str
    occurrences: int = 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "source": self.source,
            "category": self.category,
            "severity": self.severity,
            "text": self.text,
            "occurrences": self.occurrences,
        }

    @property
    def time_label(self) -> str:
        return time.strftime("%H:%M:%S", time.localtime(self.ts))


@dataclass
class BootRecord:
    """Un démarrage enregistré par systemd-journald."""

    index: int
    boot_id: str
    first_ts: float
    last_ts: float
    clean_shutdown: bool
    duration_seconds: float
    running: bool = False

    @property
    def suspicious(self) -> bool:
        """Arrêt brutal, ou session anormalement courte.

        La session en cours n'est jamais jugée : elle n'a pas encore pu s'arrêter.
        """
        if self.running:
            return False
        return (not self.clean_shutdown) or self.duration_seconds < 120

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "boot_id": self.boot_id,
            "first": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.first_ts)),
            "last": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.last_ts)),
            "duration_minutes": round(self.duration_seconds / 60.0, 1),
            "clean_shutdown": self.clean_shutdown,
            "suspicious": self.suspicious,
        }


@dataclass
class Timeline:
    """Chronologie fusionnée des événements internes et des journaux système."""

    entries: list[TimelineEntry] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "entries": [entry.as_dict() for entry in self.entries],
            "findings": [finding.as_dict() for finding in self.findings],
        }

    def window_around(self, ts: float, before_minutes: float = 30, after_minutes: float = 10) -> list[TimelineEntry]:
        """Événements entourant un incident (comparaison avant/après)."""
        low = ts - before_minutes * 60
        high = ts + after_minutes * 60
        return [entry for entry in self.entries if low <= entry.ts <= high]

    def summary_by_category(self) -> dict[str, int]:
        summary: dict[str, int] = {}
        for entry in self.entries:
            summary[entry.category] = summary.get(entry.category, 0) + entry.occurrences
        return dict(sorted(summary.items(), key=lambda item: item[1], reverse=True))


def build_timeline(database: Database, minutes: float = 30.0, scanner: JournalScanner | None = None) -> Timeline:
    """Fusionne les alertes internes et les anomalies des journaux système."""
    scanner = scanner or JournalScanner(lookback_minutes=minutes)
    findings = scanner.scan(minutes)
    since = time.time() - minutes * 60
    events: list[Event] = database.recent_events(limit=400, since=since)

    entries = [
        TimelineEntry(
            ts=event.ts,
            source="guardian",
            category=event.category,
            severity=event.severity,
            text=event.message,
        )
        for event in events
    ]
    entries.extend(
        TimelineEntry(
            ts=finding.ts,
            source=finding.source,
            category=finding.category,
            severity=finding.severity,
            text=finding.message,
            occurrences=finding.occurrences,
        )
        for finding in findings
    )
    entries.sort(key=lambda entry: entry.ts)
    return Timeline(entries=entries, findings=findings)


def detect_boots(limit: int = 8) -> list[BootRecord]:
    """Analyse l'historique des démarrages pour repérer les arrêts non propres."""
    result = run(["journalctl", "--list-boots", "--no-pager", "-o", "short-iso"], timeout=12.0)
    if result.returncode != 0 or not result.stdout:
        return []

    records: list[BootRecord] = []
    lines = result.stdout.strip().splitlines()
    for line in lines[-limit:]:
        parsed = _parse_boot_line(line)
        if parsed is None:
            continue
        records.append(parsed)

    for record in records:
        if record.index >= 0:
            # Session courante : en cours d'exécution, donc ni propre ni sale.
            record.running = True
            record.clean_shutdown = True
            continue
        record.clean_shutdown = _is_clean_shutdown(record.index)
    return records


BOOT_LINE_RE = re.compile(r"^\s*(-?\d+)\s+([0-9a-f]{32})\s+(.*)$")
DATE_TAIL_RE = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})")


def _parse_boot_line(line: str) -> BootRecord | None:
    """Analyse une ligne de `journalctl --list-boots`.

    Format réel : `-2 76ba… Wed 2026-12-02 09:48:11 CET Wed 2026-12-02 17:48:59 CET`
    (l'option `-o short-iso` n'est pas appliquée à --list-boots).
    """
    match = BOOT_LINE_RE.match(line)
    if not match:
        return None
    index = int(match.group(1))
    boot_id = match.group(2)
    stamps = DATE_TAIL_RE.findall(match.group(3))
    if len(stamps) < 2:
        return None
    try:
        first = time.mktime(time.strptime(" ".join(stamps[0]), "%Y-%m-%d %H:%M:%S"))
        last = time.mktime(time.strptime(" ".join(stamps[1]), "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None
    return BootRecord(
        index=index,
        boot_id=boot_id,
        first_ts=first,
        last_ts=last,
        clean_shutdown=True,
        duration_seconds=max(0.0, last - first),
    )


def _is_clean_shutdown(boot_index: int) -> bool:
    """Un arrêt propre laisse « Journal stopped » dans les dernières lignes."""
    result = run(
        ["journalctl", "-b", str(boot_index), "-n", "6", "--no-pager", "-o", "cat"],
        timeout=10.0,
    )
    if result.returncode != 0 or not result.stdout:
        return False
    tail = result.stdout.lower()
    markers = ("journal stopped", "systemd-shutdown", "reached target power-off", "reached target reboot")
    return any(marker in tail for marker in markers)


def audit_shutdowns(database: Database, limit: int = 8) -> list[dict[str, Any]]:
    """Audit des démarrages, avec cache en base pour ne pas interroger le journal en boucle."""
    cached = database.get_meta("shutdown_audit")
    if (
        isinstance(cached, dict)
        and cached.get("boots")
        and "running" in (cached.get("boots") or [{}])[-1]
        and time.time() - float(cached.get("ts", 0)) < 900
    ):
        return list(cached.get("boots", []))

    boots = [record.as_dict() for record in detect_boots(limit=limit)]
    database.set_meta("shutdown_audit", {"ts": time.time(), "boots": boots})
    return boots


def record_crash_events(database: Database, boots: list[dict[str, Any]]) -> int:
    """Journalise une alerte pour chaque arrêt non propre nouvellement détecté."""
    known = set(database.get_meta("reported_boots", []) or [])
    added = 0
    for boot in boots:
        if not boot.get("suspicious"):
            continue
        boot_id = str(boot.get("boot_id", ""))
        if not boot_id or boot_id in known:
            continue
        reason = (
            "arrêt non propre (aucune extinction systemd enregistrée)"
            if not boot.get("clean_shutdown")
            else f"session très courte ({boot.get('duration_minutes')} min)"
        )
        database.add_event(
            Event(
                ts=time.time(),
                category="crash",
                severity="warning",
                message=f"Démarrage précédent suspect : {reason}. Début {boot.get('first')}, fin {boot.get('last')}.",
                resource="system",
                values=boot,
                recommendation=(
                    "Comparer les 30 minutes précédant cet arrêt avec la chronologie : mémoire, GPU, écrans."
                ),
                fingerprint=f"crash:{boot_id}",
            )
        )
        known.add(boot_id)
        added += 1
    if added:
        database.set_meta("reported_boots", sorted(known))
    return added
