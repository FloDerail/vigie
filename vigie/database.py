"""Historique persistant (SQLite, WAL) : mesures, événements, incidents, actions."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import paths

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    mem_percent REAL,
    mem_used_mb INTEGER,
    mem_avail_mb INTEGER,
    swap_percent REAL,
    swap_used_mb INTEGER,
    swap_in_kbs REAL,
    swap_out_kbs REAL,
    cpu_percent REAL,
    load1 REAL,
    cpu_temp_c REAL,
    gpu_temp_c REAL,
    nvme_temp_c REAL,
    gpu_freq_mhz INTEGER,
    gpu_idle INTEGER,
    mem_pressure REAL,
    io_pressure REAL,
    displays_connected INTEGER,
    displays_enabled INTEGER,
    procs INTEGER
);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    resource TEXT,
    process TEXT,
    message TEXT NOT NULL,
    values_json TEXT,
    recommendation TEXT,
    fingerprint TEXT,
    incident_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_fp ON events(fingerprint, ts);

CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_ts REAL NOT NULL,
    ended_ts REAL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    summary TEXT NOT NULL,
    details_json TEXT,
    report_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_incidents_ts ON incidents(started_ts);

CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    name TEXT NOT NULL,
    target TEXT,
    dry_run INTEGER NOT NULL DEFAULT 0,
    success INTEGER NOT NULL DEFAULT 0,
    detail TEXT,
    freed_mb REAL
);
CREATE INDEX IF NOT EXISTS idx_actions_ts ON actions(ts);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass
class Event:
    """Événement journalisé (alerte, anomalie, diagnostic)."""

    ts: float
    category: str
    severity: str  # info | warning | critical
    message: str
    resource: str = ""
    process: str = ""
    values: dict[str, Any] = field(default_factory=dict)
    recommendation: str = ""
    fingerprint: str = ""
    incident_id: int | None = None
    id: int | None = None

    def as_row(self) -> tuple[Any, ...]:
        return (
            self.ts,
            self.category,
            self.severity,
            self.resource,
            self.process,
            self.message,
            json.dumps(self.values, ensure_ascii=False) if self.values else None,
            self.recommendation,
            self.fingerprint,
            self.incident_id,
        )


@dataclass
class Sample:
    """Mesure périodique de l'état du système."""

    ts: float
    mem_percent: float
    mem_used_mb: int
    mem_avail_mb: int
    swap_percent: float
    swap_used_mb: int
    swap_in_kbs: float
    swap_out_kbs: float
    cpu_percent: float
    load1: float
    cpu_temp_c: float | None = None
    gpu_temp_c: float | None = None
    nvme_temp_c: float | None = None
    gpu_freq_mhz: int | None = None
    gpu_idle: int | None = None
    mem_pressure: float | None = None
    io_pressure: float | None = None
    displays_connected: int | None = None
    displays_enabled: int | None = None
    procs: int | None = None

    FIELDS: Sequence[str] = (
        "ts",
        "mem_percent",
        "mem_used_mb",
        "mem_avail_mb",
        "swap_percent",
        "swap_used_mb",
        "swap_in_kbs",
        "swap_out_kbs",
        "cpu_percent",
        "load1",
        "cpu_temp_c",
        "gpu_temp_c",
        "nvme_temp_c",
        "gpu_freq_mhz",
        "gpu_idle",
        "mem_pressure",
        "io_pressure",
        "displays_connected",
        "displays_enabled",
        "procs",
    )

    def as_row(self) -> tuple[Any, ...]:
        return tuple(getattr(self, name) for name in self.FIELDS)


class Database:
    """Accès SQLite thread-safe (une connexion par fil, WAL activé)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else paths.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.RLock()
        self._initialise()

    # --- connexion --------------------------------------------------------
    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            self._local.conn = conn
        return conn

    def _initialise(self) -> None:
        with self._lock:
            self.conn.executescript(SCHEMA)

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # --- écriture ---------------------------------------------------------
    def add_event(self, event: Event) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO events (ts, category, severity, resource, process, message, values_json,"
                " recommendation, fingerprint, incident_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                event.as_row(),
            )
            event.id = int(cur.lastrowid or 0)
            return event.id

    def add_events(self, events: Iterable[Event]) -> None:
        rows = [event.as_row() for event in events]
        if not rows:
            return
        with self._lock:
            self.conn.executemany(
                "INSERT INTO events (ts, category, severity, resource, process, message, values_json,"
                " recommendation, fingerprint, incident_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                rows,
            )

    def add_sample(self, sample: Sample) -> None:
        placeholders = ",".join("?" * len(Sample.FIELDS))
        with self._lock:
            self.conn.execute(
                f"INSERT INTO samples ({','.join(Sample.FIELDS)}) VALUES ({placeholders})",
                sample.as_row(),
            )

    def add_action(
        self,
        name: str,
        target: str,
        success: bool,
        detail: str,
        dry_run: bool = False,
        freed_mb: float | None = None,
        ts: float | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO actions (ts, name, target, dry_run, success, detail, freed_mb)"
                " VALUES (?,?,?,?,?,?,?)",
                (ts or time.time(), name, target, int(dry_run), int(success), detail, freed_mb),
            )

    def add_incident(
        self, kind: str, severity: str, summary: str, details: dict[str, Any] | None, started_ts: float
    ) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO incidents (started_ts, kind, severity, summary, details_json) VALUES (?,?,?,?,?)",
                (started_ts, kind, severity, summary, json.dumps(details or {}, ensure_ascii=False)),
            )
            return int(cur.lastrowid or 0)

    def close_incident(self, incident_id: int, report_path: str | None = None) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE incidents SET ended_ts=?, report_path=COALESCE(?, report_path) WHERE id=?",
                (time.time(), report_path, incident_id),
            )

    def set_meta(self, key: str, value: Any) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return default

    # --- lecture ----------------------------------------------------------
    def _events_from_rows(self, rows: Iterable[sqlite3.Row]) -> list[Event]:
        events = []
        for row in rows:
            try:
                values = json.loads(row["values_json"]) if row["values_json"] else {}
            except (TypeError, ValueError):
                values = {}
            events.append(
                Event(
                    id=row["id"],
                    ts=row["ts"],
                    category=row["category"],
                    severity=row["severity"],
                    resource=row["resource"] or "",
                    process=row["process"] or "",
                    message=row["message"],
                    values=values,
                    recommendation=row["recommendation"] or "",
                    fingerprint=row["fingerprint"] or "",
                    incident_id=row["incident_id"],
                )
            )
        return events

    def recent_events(self, limit: int = 50, since: float | None = None, min_severity: str | None = None) -> list[Event]:
        query = "SELECT * FROM events"
        clauses: list[str] = []
        params: list[Any] = []
        if since is not None:
            clauses.append("ts >= ?")
            params.append(since)
        if min_severity:
            order = {"info": 0, "warning": 1, "critical": 2}
            allowed = [name for name, rank in order.items() if rank >= order.get(min_severity, 0)]
            clauses.append("severity IN (" + ",".join("?" * len(allowed)) + ")")
            params.extend(allowed)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(query, params).fetchall()
        return self._events_from_rows(rows)

    def last_event_ts(self, fingerprint: str) -> float | None:
        row = self.conn.execute("SELECT MAX(ts) AS ts FROM events WHERE fingerprint=?", (fingerprint,)).fetchone()
        return row["ts"] if row and row["ts"] is not None else None

    def samples_since(self, since: float, limit: int = 5000) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM samples WHERE ts >= ? ORDER BY ts ASC LIMIT ?", (since, limit)
        ).fetchall()

    def recent_samples(self, limit: int = 120) -> list[sqlite3.Row]:
        rows = self.conn.execute("SELECT * FROM samples ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        return list(reversed(rows))

    def last_sample(self) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM samples ORDER BY ts DESC LIMIT 1").fetchone()

    def incidents(self, limit: int = 20) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM incidents ORDER BY started_ts DESC LIMIT ?", (limit,)).fetchall())

    def actions(self, limit: int = 50) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM actions ORDER BY ts DESC LIMIT ?", (limit,)).fetchall())

    def count(self, table: str) -> int:
        if table not in {"samples", "events", "incidents", "actions"}:
            raise ValueError(f"table inconnue : {table}")
        row = self.conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()  # noqa: S608 - table validée
        return int(row["n"]) if row else 0

    def event_stats(self, since: float) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT severity, COUNT(*) AS n FROM events WHERE ts >= ? GROUP BY severity", (since,)
        ).fetchall()
        return {row["severity"]: int(row["n"]) for row in rows}

    # --- maintenance ------------------------------------------------------
    def prune(self, retention_days: int) -> int:
        cutoff = time.time() - retention_days * 86400
        removed = 0
        with self._lock:
            for table in ("samples", "events", "actions"):
                cur = self.conn.execute(f"DELETE FROM {table} WHERE ts < ?", (cutoff,))  # noqa: S608
                removed += cur.rowcount or 0
            self.conn.execute("DELETE FROM incidents WHERE started_ts < ?", (cutoff,))
        return removed

    def vacuum(self) -> None:
        with self._lock:
            self.conn.execute("VACUUM")

    def size_mb(self) -> float:
        try:
            return sum(p.stat().st_size for p in self.path.parent.glob(self.path.name + "*")) / 1024 / 1024
        except OSError:
            return 0.0
