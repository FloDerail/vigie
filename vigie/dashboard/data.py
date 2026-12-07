"""Source de données du tableau de bord : état du démon ou mesure directe."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from ..config import load_config
from ..database import Database
from ..daemon import read_state, state_age
from ..util import iso

FRESH_STATE_SECONDS = 20.0


@dataclass
class DashboardData:
    """Instantané prêt à afficher, quelle que soit la source."""

    ts: float
    source: str
    health_score: int
    health_label: str
    health_reasons: list[str]
    memory: dict[str, Any]
    cpu: dict[str, Any]
    gpu: dict[str, Any]
    disk: dict[str, Any]
    displays: dict[str, Any]
    apps: list[dict[str, Any]]
    alerts: list[dict[str, Any]]
    processes: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    corrections_enabled: bool = True
    notifications_enabled: bool = True
    dry_run: bool = False
    self_rss_mb: float = 0.0
    incidents: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)

    @property
    def age(self) -> float:
        return max(0.0, time.time() - self.ts)


def _db_history(limit: int = 120) -> list[dict[str, Any]]:
    database = Database()
    try:
        rows = database.recent_samples(limit=limit)
        return [
            {
                "ts": row["ts"],
                "mem_percent": row["mem_percent"],
                "swap_percent": row["swap_percent"],
                "cpu_percent": row["cpu_percent"],
            }
            for row in rows
        ]
    except Exception:  # noqa: BLE001 - le tableau de bord ne doit pas planter
        return []
    finally:
        database.close()


def _db_incidents(limit: int = 6) -> list[dict[str, Any]]:
    database = Database()
    try:
        incidents = []
        for row in database.incidents(limit=limit):
            incidents.append(
                {
                    "started": iso(row["started_ts"]),
                    "ended": iso(row["ended_ts"]) if row["ended_ts"] else None,
                    "kind": row["kind"],
                    "severity": row["severity"],
                    "summary": row["summary"],
                }
            )
        return incidents
    except Exception:  # noqa: BLE001
        return []
    finally:
        database.close()


def _db_actions(limit: int = 5) -> list[dict[str, Any]]:
    database = Database()
    try:
        return [
            {
                "date": iso(row["ts"]),
                "name": row["name"],
                "detail": row["detail"] or "",
                "success": bool(row["success"]),
                "dry_run": bool(row["dry_run"]),
            }
            for row in database.actions(limit=limit)
        ]
    except Exception:  # noqa: BLE001
        return []
    finally:
        database.close()


def fetch_live() -> DashboardData:
    """Mesure directe lorsque le démon ne tourne pas (mode diagnostic)."""
    from ..analysis.rules import RuleEngine
    from ..monitoring.engine import MonitorEngine

    config = load_config()
    engine = MonitorEngine(config)
    snapshot = engine.collect()
    alerts = RuleEngine(config).evaluate(snapshot, engine.trends.all_trends())
    return DashboardData(
        ts=snapshot.ts,
        source="mesure directe (démon arrêté)",
        health_score=snapshot.health_score,
        health_label=snapshot.health_label,
        health_reasons=snapshot.health_reasons,
        memory=snapshot.memory.as_dict(),
        cpu=snapshot.cpu.as_dict(),
        gpu=snapshot.gpu.as_dict(),
        disk=snapshot.disk.as_dict(),
        displays=snapshot.displays.as_dict(),
        apps=[group.as_dict() for group in snapshot.groups],
        processes=[process.as_dict() for process in snapshot.processes],
        alerts=[alert.as_dict() for alert in alerts],
        history=engine.history[-120:],
        corrections_enabled=config.corrections_allowed,
        notifications_enabled=notifications_enabled(),
        dry_run=config.dry_run,
        self_rss_mb=engine.self_usage_mb(),
        incidents=_db_incidents(),
        actions=_db_actions(),
    )


def fetch() -> DashboardData:
    """Priorité à l'état du démon ; bascule en mesure directe s'il est absent."""
    state = read_state()
    if state and state_age(state) <= FRESH_STATE_SECONDS:
        snapshot = state.get("snapshot", {}) or {}
        history = state.get("history") or _db_history()
        return DashboardData(
            ts=float(state.get("ts", time.time())),
            source=f"démon (PID {state.get('pid')})",
            health_score=int(state.get("health", {}).get("score", 0)),
            health_label=str(state.get("health", {}).get("label", "Inconnu")),
            health_reasons=list(state.get("health", {}).get("reasons", [])),
            memory=snapshot.get("memory", {}),
            cpu=snapshot.get("cpu", {}),
            gpu=snapshot.get("gpu", {}),
            disk=snapshot.get("disk", {}),
            displays=snapshot.get("displays", {}),
            apps=snapshot.get("apps", []),
            processes=snapshot.get("top_processes", []),
            alerts=list(state.get("alerts", [])),
            history=history,
            corrections_enabled=bool(state.get("corrections_enabled", True)),
            notifications_enabled=bool(state.get("notifications_enabled", True)),
            dry_run=bool(state.get("dry_run", False)),
            self_rss_mb=float(state.get("self_rss_mb", 0.0)),
            incidents=_db_incidents(),
            actions=_db_actions(),
        )
    if state:
        data = fetch_live()
        data.source = f"mesure directe (démon inactif depuis {state_age(state):.0f} s)"
        return data
    data = fetch_live()
    data.source = "mesure directe (démon arrêté)"
    return data


def export_report(kind: str = "html") -> str:
    """Génère un rapport et renvoie son chemin."""
    from ..diagnostics.report import generate_report

    return str(generate_report(hours=24, fmt=kind))


def set_corrections(enabled: bool) -> bool:
    """Active ou désactive immédiatement les corrections automatiques."""
    from .. import paths

    flag = paths.corrections_flag()
    flag.parent.mkdir(parents=True, exist_ok=True)
    if enabled:
        if flag.exists():
            flag.unlink()
        return True
    flag.write_text(f"désactivé depuis le tableau de bord le {iso(time.time())}\n", encoding="utf-8")
    return False


def corrections_enabled() -> bool:
    from .. import paths

    return not paths.corrections_flag().exists()


def set_notifications(enabled: bool) -> bool:
    """Active ou coupe immédiatement les notifications de bureau."""
    from .. import paths

    flag = paths.notifications_flag()
    flag.parent.mkdir(parents=True, exist_ok=True)
    if enabled:
        if flag.exists():
            flag.unlink()
        return True
    flag.write_text(f"désactivé depuis le tableau de bord le {iso(time.time())}\n", encoding="utf-8")
    return False


def notifications_enabled() -> bool:
    """État effectif des notifications : config + absence du flag de coupure."""
    from .. import paths

    if paths.notifications_flag().exists():
        return False
    return bool(load_config().get("protection.notifications", True))
