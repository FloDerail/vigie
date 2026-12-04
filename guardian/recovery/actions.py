"""Actions de correction : uniquement des opérations bénignes et réversibles.

Règles absolues appliquées ici :

* aucune action ne touche un fichier personnel, un projet, un cache de navigateur
  ou le travail d'une application ;
* aucun processus n'est tué parce qu'il consomme de la mémoire ;
* ``drop_caches`` n'est jamais exécuté ;
* le mode ``DRY RUN`` n'effectue aucune modification, tout en journalisant ce qui
  aurait été fait ;
* chaque action est journalisée (succès, échec, détail, mémoire libérée).
"""

from __future__ import annotations

import gc
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import paths
from ..config import Config
from ..util import run


@dataclass
class ActionOutcome:
    name: str
    executed: bool
    success: bool
    detail: str
    freed_mb: float | None = None
    dry_run: bool = False

    @property
    def log_line(self) -> str:
        prefix = "[simulation] " if self.dry_run else ""
        status = "ok" if self.success else "échec"
        return f"{prefix}{self.name} : {status} — {self.detail}"


@dataclass
class ActionContext:
    config: Config
    dry_run: bool
    now: float = field(default_factory=time.time)


def _own_dirs() -> list[Path]:
    """Répertoires appartenant exclusivement à Linux Guardian."""
    return [paths.tmp_dir(), paths.log_dir(), paths.report_dir(), paths.data_dir(), paths.state_dir()]


def _is_own(path: Path) -> bool:
    resolved = path.resolve()
    for root in _own_dirs():
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


# --- actions de niveau 2 (bénignes) ---------------------------------------
def purge_own_temp(context: ActionContext) -> ActionOutcome:
    """Supprime les fichiers temporaires créés par Linux Guardian (> 1 h)."""
    target = paths.tmp_dir()
    files = [path for path in target.rglob("*") if path.is_file()] if target.exists() else []
    cutoff = context.now - 3600
    removable = []
    for path in files:
        if not _is_own(path):
            continue
        try:
            if path.stat().st_mtime < cutoff:
                removable.append(path)
        except OSError:
            continue
    total = sum(path.stat().st_size for path in removable if path.exists())
    if context.dry_run:
        return ActionOutcome(
            "purge_own_temp",
            executed=False,
            success=True,
            detail=f"{len(removable)} fichier(s) temporaire(s) supprimable(s) ({total / 1048576:.2f} Mio)",
            dry_run=True,
        )
    removed = 0
    for path in removable:
        if not _is_own(path):
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return ActionOutcome(
        "purge_own_temp",
        executed=True,
        success=True,
        detail=f"{removed} fichier(s) temporaire(s) supprimé(s) ({total / 1048576:.2f} Mio)",
        freed_mb=total / 1048576,
    )


def rotate_own_logs(context: ActionContext) -> ActionOutcome:
    """Tronque ses propres journaux au-delà de 10 Mio (un seul historique conservé)."""
    log_dir = paths.log_dir()
    limit = 10 * 1048576
    truncated: list[str] = []
    if not log_dir.exists():
        return ActionOutcome("rotate_own_logs", executed=False, success=True, detail="aucun journal")
    for log in sorted(log_dir.glob("*.log*")):
        if not _is_own(log):
            continue
        try:
            size = log.stat().st_size
        except OSError:
            continue
        if size < limit:
            continue
        truncated.append(f"{log.name} ({size / 1048576:.1f} Mio)")
        if context.dry_run:
            continue
        try:
            backup = log.with_suffix(log.suffix + ".1")
            shutil.copyfile(log, backup)
            with log.open("w", encoding="utf-8") as handle:
                handle.truncate(0)
        except OSError:
            continue
    detail = (
        "journaux volumineux détectés : " + ", ".join(truncated)
        if truncated
        else "journaux de taille normale"
    )
    return ActionOutcome("rotate_own_logs", executed=not context.dry_run, success=True, detail=detail, dry_run=context.dry_run)


def prune_own_database(context: ActionContext) -> ActionOutcome:
    """Élague l'historique au-delà de la durée de conservation configurée."""
    from ..database import Database

    database = Database()
    try:
        size_before = database.size_mb()
        if context.dry_run:
            cutoff = context.now - context.config.retention_days * 86400
            old = sum(
                1 for row in database.recent_samples(20000) if row["ts"] and row["ts"] < cutoff
            )
            return ActionOutcome(
                "prune_own_database",
                executed=False,
                success=True,
                detail=f"environ {old} mesure(s) de plus de {context.config.retention_days} jours seraient supprimées",
                dry_run=True,
            )
        removed = database.prune(context.config.retention_days)
        vacuumed = False
        if size_before > 80:
            database.vacuum()
            vacuumed = True
        size_after = database.size_mb()
        detail = f"{removed} enregistrement(s) supprimé(s), base {size_before:.1f} → {size_after:.1f} Mio"
        if vacuumed:
            detail += ", compaction effectuée"
        return ActionOutcome(
            "prune_own_database",
            executed=True,
            success=True,
            detail=detail,
            freed_mb=max(0.0, size_before - size_after),
        )
    finally:
        database.close()


def gc_self(context: ActionContext) -> ActionOutcome:
    """Réduit la consommation mémoire de Linux Guardian lui-même."""
    import psutil

    process = psutil.Process()
    before = process.memory_info().rss / 1048576
    if context.dry_run:
        return ActionOutcome(
            "gc_self",
            executed=False,
            success=True,
            detail=f"collecte mémoire simulée (RSS actuel {before:.1f} Mio)",
            dry_run=True,
        )
    collected = gc.collect()
    after = process.memory_info().rss / 1048576
    return ActionOutcome(
        "gc_self",
        executed=True,
        success=True,
        detail=f"{collected} objet(s) collecté(s), RSS {before:.1f} → {after:.1f} Mio",
        freed_mb=max(0.0, before - after),
    )


def collect_diagnostics(context: ActionContext) -> ActionOutcome:
    """Collecte un instantané de diagnostic (lecture seule, écrit dans ses rapports)."""
    from ..diagnostics.report import generate_report

    if context.dry_run:
        return ActionOutcome(
            "collect_diagnostics",
            executed=False,
            success=True,
            detail="collecte de diagnostic simulée",
            dry_run=True,
        )
    try:
        report = generate_report(hours=24, fmt="json")
        return ActionOutcome(
            "collect_diagnostics",
            executed=True,
            success=True,
            detail=f"rapport écrit : {report.name}",
        )
    except Exception as exc:  # noqa: BLE001 - une collecte ne doit jamais interrompre la boucle
        return ActionOutcome("collect_diagnostics", executed=True, success=False, detail=str(exc))


# --- actions de niveau 3 (fortement restreintes) --------------------------
PROTECTED_APPS = {"Drift", "GNOME Shell", "gnome shell", "mutter", "Xorg", "wayland"}


def _refuse_app(app: str, config: Config, confirmed: bool) -> str | None:
    """Renvoie un motif de refus, ou None si l'action est autorisée."""
    never = {str(item).lower() for item in config.get("recovery.never_auto_restart", [])}
    if app.lower() in never or app.lower() in {item.lower() for item in PROTECTED_APPS}:
        return f"{app} est une application protégée : aucune action automatique n'est autorisée."
    if not confirmed:
        return f"{app} nécessite une confirmation explicite de l'utilisateur."
    return None


def graceful_stop_app(app: str, pids: list[int], config: Config, dry_run: bool, confirmed: bool) -> ActionOutcome:
    """Demande un arrêt propre (SIGTERM) — jamais SIGKILL, jamais sans confirmation."""
    reason = _refuse_app(app, config, confirmed)
    if reason:
        return ActionOutcome("graceful_stop_app", executed=False, success=False, detail=reason, dry_run=dry_run)
    if not pids:
        return ActionOutcome("graceful_stop_app", executed=False, success=False, detail="aucun processus ciblé")
    if dry_run:
        return ActionOutcome(
            "graceful_stop_app",
            executed=False,
            success=True,
            detail=f"SIGTERM serait envoyé à {app} (PID {', '.join(map(str, pids[:10]))})",
            dry_run=True,
        )
    sent = 0
    for pid in pids:
        try:
            os.kill(pid, 15)  # SIGTERM uniquement : laisse l'application sauvegarder.
            sent += 1
        except OSError:
            continue
    return ActionOutcome(
        "graceful_stop_app",
        executed=True,
        success=sent > 0,
        detail=f"SIGTERM envoyé à {sent} processus de {app} ; aucune donnée supprimée",
    )


def restart_app(app: str, pids: list[int], config: Config, dry_run: bool, confirmed: bool) -> ActionOutcome:
    """Relance une application uniquement si explicitement autorisée en configuration."""
    reason = _refuse_app(app, config, confirmed)
    if reason:
        return ActionOutcome("restart_app", executed=False, success=False, detail=reason, dry_run=dry_run)
    auto_allowed = {str(item).lower() for item in config.get("recovery.auto_restart_apps", [])}
    if not confirmed and app.lower() not in auto_allowed:
        return ActionOutcome(
            "restart_app",
            executed=False,
            success=False,
            detail=f"relance automatique de {app} non configurée (recovery.auto_restart_apps vide)",
        )
    command = flatpak_command(app)
    if command is None:
        return ActionOutcome(
            "restart_app",
            executed=False,
            success=False,
            detail=f"commande de relance inconnue pour {app} : relance manuelle requise",
        )
    if dry_run:
        return ActionOutcome(
            "restart_app",
            executed=False,
            success=True,
            detail=f"relance simulée de {app} via {command}",
            dry_run=True,
        )
    result = run(command, timeout=10.0)
    return ActionOutcome(
        "restart_app",
        executed=True,
        success=result.returncode == 0,
        detail=f"relance de {app} ({'succès' if result.returncode == 0 else 'échec'})",
    )


#: Commandes de relance connues, en arguments séparés (aucun shell).
RELAUNCH: dict[str, list[str]] = {
    "Opera": ["flatpak", "run", "com.opera.Opera"],
    "Firefox": ["flatpak", "run", "org.mozilla.firefox"],
    "Claude Desktop": ["flatpak", "run", "com.anthropic.Claude"],
    "Drift": ["flatpak", "run", "org.cutwire.Drift"],
}


def flatpak_command(app: str) -> list[str] | None:
    return list(RELAUNCH[app]) if app in RELAUNCH else None


#: Catalogue des actions automatiques (niveau 2 uniquement).
SAFE_ACTIONS: dict[str, Callable[[ActionContext], ActionOutcome]] = {
    "purge_own_temp": purge_own_temp,
    "rotate_own_logs": rotate_own_logs,
    "prune_own_database": prune_own_database,
    "gc_self": gc_self,
}


def enabled_safe_actions(config: Config) -> list[str]:
    """Liste des actions activées par la configuration."""
    mapping = {
        "purge_own_temp": "recovery.purge_own_temp",
        "rotate_own_logs": "recovery.rotate_own_logs",
        "prune_own_database": "recovery.prune_own_database",
        "gc_self": None,
    }
    selected = []
    for action, key in mapping.items():
        if key is None or bool(config.get(key, True)):
            selected.append(action)
    return selected
