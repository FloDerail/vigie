"""Orchestrateur des corrections automatiques, avec journalisation systématique."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .. import paths
from ..config import Config
from ..database import Database
from ..util import iso
from .actions import (
    SAFE_ACTIONS,
    ActionContext,
    ActionOutcome,
    collect_diagnostics,
    enabled_safe_actions,
    graceful_stop_app,
    restart_app,
)


@dataclass
class RecoveryManager:
    """Exécute les actions sûres, jamais les autres, et trace tout."""

    config: Config
    database: Database
    logger: object | None = None
    _last_maintenance: float = 0.0
    _outcomes: list[ActionOutcome] = field(default_factory=list)

    @property
    def dry_run(self) -> bool:
        return self.config.dry_run

    @property
    def allowed(self) -> bool:
        return self.config.corrections_allowed

    def maintenance(self, force: bool = False) -> list[ActionOutcome]:
        """Entretien périodique : uniquement des opérations sur ses propres fichiers."""
        interval = float(self.config.get("recovery.maintenance_interval_seconds", 1800))
        now = time.time()
        if not force and now - self._last_maintenance < interval:
            return []
        self._last_maintenance = now
        if not self.allowed:
            self._log("maintenance ignorée : corrections automatiques désactivées")
            return []
        context = ActionContext(config=self.config, dry_run=self.dry_run, now=now)
        outcomes: list[ActionOutcome] = []
        for name in enabled_safe_actions(self.config):
            action = SAFE_ACTIONS.get(name)
            if action is None:
                continue
            outcomes.append(self._run(action, context))
        if self.config.corrections_allowed:
            outcomes.append(self._run(collect_diagnostics, context))
        self._outcomes.extend(outcomes)
        return outcomes

    def run_action(self, name: str) -> ActionOutcome:
        action = SAFE_ACTIONS.get(name)
        context = ActionContext(config=self.config, dry_run=self.dry_run)
        if action is None:
            outcome = ActionOutcome(name, executed=False, success=False, detail="action inconnue")
            self._record(outcome)
            return outcome
        outcome = self._run(action, context)
        self._outcomes.append(outcome)
        return outcome

    def stop_app(self, app: str, pids: list[int], confirmed: bool) -> ActionOutcome:
        """Arrêt propre, uniquement sur confirmation explicite."""
        if not self.allowed:
            outcome = ActionOutcome(
                "graceful_stop_app", executed=False, success=False, detail="corrections automatiques désactivées"
            )
            self._record(outcome)
            return outcome
        outcome = graceful_stop_app(app, pids, self.config, self.dry_run, confirmed)
        self._record(outcome)
        return outcome

    def relaunch_app(self, app: str, pids: list[int], confirmed: bool) -> ActionOutcome:
        if not self.allowed:
            outcome = ActionOutcome(
                "restart_app", executed=False, success=False, detail="corrections automatiques désactivées"
            )
            self._record(outcome)
            return outcome
        outcome = restart_app(app, pids, self.config, self.dry_run, confirmed)
        self._record(outcome)
        return outcome

    # --- interne ----------------------------------------------------------
    def _run(self, action, context: ActionContext) -> ActionOutcome:
        try:
            outcome = action(context)
        except Exception as exc:  # noqa: BLE001 - jamais interrompre la boucle de surveillance
            outcome = ActionOutcome(
                getattr(action, "__name__", "action"), executed=False, success=False, detail=f"erreur : {exc}"
            )
        self._record(outcome)
        return outcome

    def _record(self, outcome: ActionOutcome) -> None:
        self.database.add_action(
            name=outcome.name,
            target="self",
            success=outcome.success,
            detail=outcome.detail,
            dry_run=outcome.dry_run,
            freed_mb=outcome.freed_mb,
        )
        self._log(outcome.log_line)

    def _log(self, message: str) -> None:
        logger = self.logger
        if logger is not None and hasattr(logger, "info"):
            logger.info("[recovery %s] %s", iso(time.time()), message)
