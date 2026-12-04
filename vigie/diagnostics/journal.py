"""Lecture et classification des journaux système (journalctl)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from ..util import run

#: Classification des lignes de journal par expression régulière.
PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("oom", re.compile(r"Out of memory|oom-kill|invoked oom-killer|Killed process", re.I), "critical"),
    ("gpu", re.compile(r"xe .*(error|reset|hang)|GPU HANG|GPU reset|i915.*(error|reset)|DSB .*poll error", re.I), "warning"),
    ("wayland", re.compile(r"gnome-shell.*(error|assertion|failed)|mutter.*(error|assertion|failed)|wayland.*(error|crash)", re.I), "warning"),
    ("display", re.compile(r"drm.*(connector|EDID|hotplug|link training)|monitor.*(changed|disconnected)", re.I), "info"),
    ("disk", re.compile(r"I/O error|Buffer I/O error|nvme.*(timeout|reset|error)|EXT4-fs error|blk_update_request", re.I), "warning"),
    ("thermal", re.compile(r"thermal.*(critical|throttl)|CPU[0-9]*: Core temperature above threshold|package temperature above", re.I), "warning"),
    ("crash", re.compile(r"segfault|core dumped|Aborted|Failed with result 'oom-kill'|crash|dumped core", re.I), "warning"),
    ("suspend", re.compile(r"PM: suspend|PM: resume|Suspending system|Finishing wakeup|Freezing user space", re.I), "info"),
    ("memory", re.compile(r"page allocation failure|Memory cgroup out of memory|swap.*full", re.I), "warning"),
]

TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})")


@dataclass
class Finding:
    """Anomalie repérée dans les journaux."""

    ts: float
    category: str
    severity: str
    message: str
    source: str = "journal"
    occurrences: int = 1

    def signature(self) -> str:
        normalized = re.sub(r"\b\d+\b", "#", self.message)[:160]
        return f"{self.category}:{normalized}"

    def as_dict(self) -> dict[str, object]:
        return {
            "ts": self.ts,
            "category": self.category,
            "severity": self.severity,
            "message": self.message[:400],
            "source": self.source,
            "occurrences": self.occurrences,
        }


@dataclass
class JournalScanner:
    """Analyse `journalctl` sans privilège particulier (journal de l'utilisateur)."""

    lookback_minutes: float = 30.0
    max_lines: int = 3000
    _last_scan: float = field(default=0.0)

    def scan(self, minutes: float | None = None) -> list[Finding]:
        window = int(minutes if minutes is not None else self.lookback_minutes)
        findings: list[Finding] = []
        findings.extend(self._scan_kernel(window))
        findings.extend(self._scan_user(window))
        return self._deduplicate(findings)

    # --- collectes --------------------------------------------------------
    def _scan_kernel(self, minutes: int) -> list[Finding]:
        result = run(
            [
                "journalctl",
                "-k",
                "--no-pager",
                "-o",
                "short-iso",
                "-p",
                "warning",
                "--since",
                f"-{minutes} min",
                "-n",
                str(self.max_lines),
            ],
            timeout=12.0,
        )
        return self._parse(result.stdout or "", source="kernel")

    def _scan_user(self, minutes: int) -> list[Finding]:
        result = run(
            [
                "journalctl",
                "--user",
                "--no-pager",
                "-o",
                "short-iso",
                "-p",
                "warning",
                "--since",
                f"-{minutes} min",
                "-n",
                str(self.max_lines),
            ],
            timeout=12.0,
        )
        return self._parse(result.stdout or "", source="session")

    def _parse(self, output: str, source: str) -> list[Finding]:
        findings: list[Finding] = []
        for line in output.splitlines():
            if not line.strip():
                continue
            category = ""
            severity = "info"
            for name, pattern, level in PATTERNS:
                if pattern.search(line):
                    category, severity = name, level
                    break
            if not category:
                continue
            message = self._strip_prefix(line)
            findings.append(
                Finding(
                    ts=self._parse_ts(line),
                    category=category,
                    severity=severity,
                    message=message,
                    source=source,
                )
            )
        return findings

    @staticmethod
    def _strip_prefix(line: str) -> str:
        match = TS_RE.match(line)
        if not match:
            return line.strip()
        remainder = line[match.end():].strip()
        # Retire l'hôte puis le nom du programme.
        parts = remainder.split(maxsplit=2)
        if len(parts) == 3:
            return f"{parts[1]}: {parts[2]}".strip()
        return remainder

    @staticmethod
    def _parse_ts(line: str) -> float:
        match = TS_RE.match(line)
        if not match:
            import time

            return time.time()
        try:
            return datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S").timestamp()
        except ValueError:
            import time

            return time.time()

    @staticmethod
    def _deduplicate(findings: list[Finding]) -> list[Finding]:
        """Regroupe les messages identiques pour ne pas noyer la chronologie."""
        grouped: dict[str, Finding] = {}
        for finding in findings:
            key = finding.signature()
            existing = grouped.get(key)
            if existing is None:
                grouped[key] = finding
            else:
                existing.occurrences += 1
                existing.ts = max(existing.ts, finding.ts)
        return sorted(grouped.values(), key=lambda item: item.ts, reverse=True)
