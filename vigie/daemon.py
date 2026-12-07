"""Démon Vigie : boucle de surveillance, protection et journalisation."""

from __future__ import annotations

import gc
import json
import logging
import os
import signal
import time
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from . import __version__, paths
from .analysis.rules import SEVERITY_RANK, Alert, RuleEngine
from .config import Config, load_config
from .database import Database, Event, Sample
from .diagnostics import audit_shutdowns, build_timeline, record_crash_events
from .diagnostics.journal import JournalScanner
from . import blackbox
from .monitoring.engine import MonitorEngine, Snapshot
from .notifications import Notifier, build_speaker
from .recovery import RecoveryManager
from .util import iso

LOGGER_NAME = "vigie"


def setup_logging(verbose: bool = False) -> logging.Logger:
    """Journalisation rotative : jamais plus de 5 Mio sur disque."""
    paths.ensure_dirs()
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return logger

    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    file_handler = RotatingFileHandler(
        paths.log_dir() / "vigie.log", maxBytes=5 * 1048576, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    if verbose or os.environ.get("VIGIE_STDERR"):
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        logger.addHandler(stream)
    return logger


@dataclass
class Daemon:
    """Assemble les modules et fait tourner la surveillance."""

    config: Config = field(default_factory=load_config)
    verbose: bool = False
    _stop: bool = False
    logger: logging.Logger = field(default_factory=lambda: setup_logging(False))

    def __post_init__(self) -> None:
        self.logger = setup_logging(self.verbose)
        paths.ensure_dirs()
        self.database = Database()
        self.engine = MonitorEngine(self.config)
        self.rules = RuleEngine(self.config)
        # Second moteur sans temporisation : il décrit l'état *actuel* des
        # ressources pour le tableau de bord, sans générer de doublon d'alerte.
        self.live_rules = RuleEngine(self.config, cooldown_seconds=0.0)
        self.recovery = RecoveryManager(self.config, self.database, self.logger)
        self.speaker = build_speaker(self.config)
        self.notifier = Notifier(
            enabled=self._notifications_on(),
            cooldown_seconds=float(self.config.get("protection.notification_cooldown_seconds", 600)),
        )
        self.scanner = JournalScanner(
            lookback_minutes=float(self.config.get("diagnostics.journal_lookback_minutes", 30)),
            max_lines=int(self.config.get("diagnostics.journal_max_lines", 3000)),
        )
        self._last_sample_ts = 0.0
        self._last_journal_scan = 0.0
        self._last_history_dump = 0.0
        self._last_journal_fingerprints: dict[str, float] = {}
        self._incident_id: int | None = None
        self._active_alerts: list[Alert] = []
        self._incident_last_critical = 0.0
        self._journal_scan_interval = 60.0
        self._state_write_counter = 0

    # --- cycle de vie -----------------------------------------------------
    def stop(self, *_args: Any) -> None:
        self._stop = True

    def run(self) -> int:
        self.logger.info(
            "Démarrage de Vigie %s (intervalle %.0f s, corrections %s, simulation %s)",
            __version__,
            self.config.normal_interval,
            "activées" if self.config.corrections_allowed else "désactivées",
            "oui" if self.config.dry_run else "non",
        )
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)

        self._startup_checks()
        try:
            while not self._stop:
                started = time.monotonic()
                try:
                    fast = self._iteration()
                except Exception:  # noqa: BLE001 - la boucle doit survivre
                    self.logger.exception("Erreur pendant le cycle de surveillance")
                    fast = False
                elapsed = time.monotonic() - started
                interval = self.config.fast_interval if fast else self.config.normal_interval
                sleep_for = max(0.5, interval - elapsed)
                self._sleep(sleep_for)
        finally:
            self.cleanup()
        return 0

    def _sleep(self, seconds: float) -> None:
        """Attente interruptible par SIGTERM."""
        end = time.monotonic() + seconds
        while not self._stop and time.monotonic() < end:
            time.sleep(min(0.5, max(0.0, end - time.monotonic())))

    def cleanup(self) -> None:
        self.logger.info("Arrêt de Vigie")
        try:
            self._write_state(force=True)
        except Exception:  # noqa: BLE001
            pass
        self.database.close()

    # --- démarrage --------------------------------------------------------
    def _startup_checks(self) -> None:
        for warning in self.config.warnings:
            self.logger.warning("Configuration : %s", warning)

        if self.config.get("diagnostics.detect_previous_crash", True):
            try:
                boots = audit_shutdowns(self.database)
                added = record_crash_events(self.database, boots)
                suspicious = [boot for boot in boots if boot.get("suspicious")]
                if suspicious:
                    self.logger.warning(
                        "%d démarrage(s) suspect(s) détecté(s) (dont %d nouvellement journalisé(s))",
                        len(suspicious),
                        added,
                    )
                    newest = suspicious[-1]
                    self.notifier.notify(
                        "Redémarrage anormal détecté",
                        f"Le démarrage du {newest.get('last')} ne s'est pas terminé proprement. "
                        "Consultez la chronologie dans le tableau de bord.",
                        severity="warning",
                        key="crash-audit",
                    )
            except Exception:  # noqa: BLE001
                self.logger.exception("Audit des démarrages impossible")

        try:
            freeze = blackbox.detect_after_reboot(self.config)
        except Exception:  # noqa: BLE001
            freeze = None
            self.logger.exception("Lecture de la boîte noire impossible")
        if freeze is not None:
            moment = time.strftime("%H:%M", time.localtime(float(freeze["start"])))
            self.logger.warning(
                "Boîte noire : dernier instantané à %s, puis %.0f s sans journal (gel probable)",
                moment,
                float(freeze["seconds"]),
            )
            try:
                self.database.add_event(
                    Event(
                        ts=time.time(),
                        kind="freeze",
                        severity="critical",
                        category="diagnostic",
                        message=(
                            f"Gel probable à {moment} : plus aucun instantané pendant "
                            f"{float(freeze['seconds']) / 60:.0f} min, puis reprise."
                        ),
                        resource="system",
                        values={"gap_seconds": round(float(freeze["seconds"]))},
                        action="none",
                        action_result="diagnostic seul",
                        fingerprint="blackbox-freeze",
                    )
                )
            except Exception:  # noqa: BLE001
                self.logger.debug("Événement de gel non enregistré", exc_info=True)
            self.notifier.notify(
                "Gel retrouvé dans la boîte noire",
                f"Le dernier instantané date de {moment}. Rapport disponible : "
                "vigie blackbox --report",
                severity="warning",
                key="blackbox-freeze",
            )

        self._restore_cooldowns()
        self.logger.info(
            "Surveillance active : %d applications suivies, %d seuils chargés",
            len(self.config.watchlist),
            len(self.config.get("thresholds", {})),
        )
        self._write_state(force=True)

    def _restore_cooldowns(self) -> None:
        """Réapplique les temporisations depuis la base pour éviter le spam au redémarrage."""
        try:
            for event in self.database.recent_events(limit=200, since=time.time() - 86400):
                if event.fingerprint:
                    self.rules.note_emitted(
                        Alert(
                            category=event.category,
                            severity=event.severity,
                            message=event.message,
                            resource=event.resource,
                            process=event.process,
                            fingerprint=event.fingerprint,
                        ),
                        event.ts,
                    )
        except Exception:  # noqa: BLE001
            self.logger.debug("Impossible de restaurer les temporisations", exc_info=True)

    # --- itération --------------------------------------------------------
    def _iteration(self) -> bool:
        """Un cycle complet. Renvoie True si la cadence rapide est requise."""
        self.notifier.enabled = self._notifications_on()
        snapshot = self.engine.collect()
        trends = self.engine.trends.all_trends()
        alerts = self.rules.evaluate(snapshot, trends)
        self._active_alerts = self.live_rules.evaluate(snapshot, trends)

        # Boîte noire : une ligne toutes les quelques secondes, écrite sur disque
        # pour pouvoir raconter un gel dur après le redémarrage.
        try:
            blackbox.record(snapshot, self.config)
        except Exception:  # noqa: BLE001 - jamais bloquant pour la surveillance
            self.logger.debug("Instantané de la boîte noire impossible", exc_info=True)

        self._persist_alerts(alerts, snapshot)
        self._handle_journal(snapshot)
        self._maybe_maintenance(snapshot)

        if self._should_sample(snapshot):
            self._persist_sample(snapshot)

        periodic_dump = time.monotonic() - self._last_history_dump > 2.0
        if periodic_dump:
            self._last_history_dump = time.monotonic()
        self._write_state(force=periodic_dump, alerts=self._active_alerts)

        return self.engine.should_speed_up(snapshot) or bool(
            [alert for alert in self._active_alerts if alert.severity == "critical"]
        )

    def _should_sample(self, snapshot: Snapshot) -> bool:
        now = time.time()
        if now - self._last_sample_ts >= self.config.sample_interval:
            self._last_sample_ts = now
            return True
        return False

    def _persist_sample(self, snapshot: Snapshot) -> None:
        memory = snapshot.memory
        cpu = snapshot.cpu
        gpu = snapshot.gpu
        sample = Sample(
            ts=snapshot.ts,
            mem_percent=memory.percent,
            mem_used_mb=int(memory.used_mb),
            mem_avail_mb=int(memory.available_mb),
            swap_percent=memory.swap_percent,
            swap_used_mb=int(memory.swap_used_mb),
            swap_in_kbs=memory.swap_in_kbs,
            swap_out_kbs=memory.swap_out_kbs,
            cpu_percent=cpu.percent,
            load1=cpu.load1,
            cpu_temp_c=cpu.package_temp_c,
            gpu_temp_c=gpu.temperature_c,
            nvme_temp_c=snapshot.disk.nvme_temp_c,
            gpu_freq_mhz=gpu.cur_freq_mhz,
            gpu_idle=1 if gpu.idle else 0 if gpu.idle is not None else None,
            mem_pressure=memory.pressure_some_avg10,
            io_pressure=snapshot.disk.io_pressure_some,
            displays_connected=snapshot.displays.connected_count,
            displays_enabled=snapshot.displays.enabled_count,
            procs=len(snapshot.processes) if snapshot.processes else 0,
        )
        try:
            self.database.add_sample(sample)
        except Exception:  # noqa: BLE001
            self.logger.exception("Écriture de mesure impossible")

    def _persist_alerts(self, alerts: list[Alert], snapshot: Snapshot) -> None:
        if not alerts:
            self._maybe_close_incident()
            return

        critical = [alert for alert in alerts if alert.severity == "critical"]
        if critical:
            self._incident_last_critical = time.time()
            if self._incident_id is None:
                self._incident_id = self.database.add_incident(
                    kind=critical[0].category,
                    severity="critical",
                    summary=critical[0].message,
                    details={"memory": snapshot.memory.as_dict(), "cpu": snapshot.cpu.as_dict()},
                    started_ts=time.time(),
                )
                self.logger.warning("Incident ouvert : %s", critical[0].message)

        events = []
        for alert in alerts:
            events.append(
                Event(
                    ts=alert.ts,
                    category=alert.category,
                    severity=alert.severity,
                    message=alert.message,
                    resource=alert.resource,
                    process=alert.process,
                    values=alert.values,
                    recommendation=alert.recommendation,
                    fingerprint=alert.key(),
                    incident_id=self._incident_id,
                )
            )
            self.logger.log(
                logging.CRITICAL if alert.severity == "critical" else logging.WARNING,
                "[%s] %s",
                alert.category,
                alert.message,
            )
            self.notifier.notify(
                title=self._notification_title(alert),
                body=alert.message + (f" {alert.recommendation}" if alert.recommendation else ""),
                severity=alert.severity,
                key=alert.key(),
            )
        # Une seule annonce vocale par cycle : la plus grave, jamais la totalité.
        worst = max(alerts, key=lambda item: SEVERITY_RANK.get(item.severity, 0))
        self.speaker.announce(
            message=worst.message,
            severity=worst.severity,
            title=self._notification_title(worst),
        )
        try:
            self.database.add_events(events)
        except Exception:  # noqa: BLE001
            self.logger.exception("Écriture des alertes impossible")

    def _maybe_close_incident(self) -> None:
        if self._incident_id is not None and time.time() - self._incident_last_critical > 600:
            self.database.close_incident(self._incident_id)
            self.logger.info("Incident %s clôturé (10 minutes sans alerte critique)", self._incident_id)
            self._incident_id = None

    @staticmethod
    def _notification_title(alert: Alert) -> str:
        titles = {
            "memory": "Mémoire sous tension",
            "swap": "Swap saturée",
            "cpu": "Processeur chargé",
            "gpu": "Anomalie graphique",
            "disk": "Problème de stockage",
            "application": "Application gourmande",
            "leak": "Fuite mémoire suspectée",
            "unresponsive": "Application figée",
            "blocked": "Processus bloqué",
            "display": "Écrans",
            "crash": "Redémarrage anormal",
            "diagnostic": "Diagnostic",
        }
        return titles.get(alert.category, "Vigie")

    def _handle_journal(self, snapshot: Snapshot) -> None:
        """Analyse les journaux système à cadence lente (jamais à chaque cycle)."""
        now = time.monotonic()
        if now - self._last_journal_scan < self._journal_scan_interval:
            return
        self._last_journal_scan = now
        try:
            findings = self.scanner.scan()
        except Exception:  # noqa: BLE001
            self.logger.debug("Analyse du journal impossible", exc_info=True)
            return

        events: list[Event] = []
        cooldown = 1800.0
        for finding in findings:
            if finding.severity not in {"warning", "critical"}:
                continue
            signature = finding.signature()
            last = self._last_journal_fingerprints.get(signature, 0.0)
            if time.time() - last < cooldown:
                continue
            self._last_journal_fingerprints[signature] = time.time()
            events.append(
                Event(
                    ts=finding.ts,
                    category=finding.category,
                    severity=finding.severity,
                    message=finding.message[:400],
                    resource="journal",
                    process="",
                    values={"source": finding.source, "occurrences": finding.occurrences},
                    recommendation=self._journal_recommendation(finding.category),
                    fingerprint=f"journal:{signature}",
                )
            )
        if events:
            try:
                self.database.add_events(events)
            except Exception:  # noqa: BLE001
                self.logger.exception("Écriture des événements de journal impossible")
                return
            for event in events:
                self.logger.info("[journal/%s] %s", event.category, event.message)
            notifiables = [
                event
                for event in events
                if event.severity == "critical"
                or event.category in {"oom", "gpu", "disk", "thermal", "crash", "memory"}
            ]
            if notifiables:
                worst = max(
                    notifiables, key=lambda item: (item.severity == "critical", len(item.message))
                )
                self.notifier.notify(
                    title="Événement système",
                    body=worst.message,
                    severity=worst.severity,
                    key=f"journal:{worst.fingerprint}",
                )

    @staticmethod
    def _journal_recommendation(category: str) -> str:
        return {
            "oom": "Le noyau a tué des processus faute de mémoire : réduire la charge mémoire.",
            "gpu": "Erreur du pilote graphique : noter l'heure et les écrans connectés.",
            "wayland": "Erreur du compositeur GNOME : vérifier les extensions GNOME récemment installées.",
            "disk": "Erreur d'entrée-sortie : surveiller la santé du SSD, ne rien modifier sans sauvegarde.",
            "thermal": "Surchauffe : vérifier la ventilation et éviter les charges longues.",
            "crash": "Application interrompue : vérifier les données non sauvegardées.",
            "memory": "Pression mémoire anormale : réduire les applications simultanées.",
        }.get(category, "")

    def _maybe_maintenance(self, snapshot: Snapshot) -> None:
        # Les résultats sont déjà journalisés par RecoveryManager._record().
        self.recovery.maintenance()

    # --- état partagé -----------------------------------------------------
    def _notifications_on(self) -> bool:
        """Notifications actives si la config l'autorise et que le flag n'existe pas."""
        if paths.notifications_flag().exists():
            return False
        return bool(self.config.get("protection.notifications", True))

    def _write_state(self, force: bool = False, alerts: list[Alert] | None = None) -> None:
        snapshot = self.engine.last_snapshot
        if snapshot is None and not force:
            return
        payload: dict[str, Any] = {
            "ts": time.time(),
            "pid": os.getpid(),
            "version": __version__,
            "interval": self.config.normal_interval,
            "fast_interval": self.config.fast_interval,
            "corrections_enabled": self.config.corrections_allowed,
            "dry_run": self.config.dry_run,
            "notifications_enabled": self._notifications_on(),
            "snapshot": snapshot.as_dict() if snapshot else {},
            "alerts": [alert.as_dict() for alert in (alerts or [])],
            "history": self.engine.history[-180:],
            "self_rss_mb": round(self.engine.self_usage_mb(), 1),
            "stats": {
                "samples": self.database.count("samples"),
                "events": self.database.count("events"),
                "actions": self.database.count("actions"),
            },
            "health": {
                "score": snapshot.health_score if snapshot else 0,
                "label": snapshot.health_label if snapshot else "Inconnu",
                "reasons": snapshot.health_reasons if snapshot else [],
            },
            "generated": iso(time.time()),
        }
        try:
            target = paths.state_file()
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            temporary.replace(target)
        except OSError:
            self.logger.debug("Écriture de l'état impossible", exc_info=True)

    # --- diagnostic à la demande -----------------------------------------
    def diagnostic_timeline(self, minutes: float = 30.0) -> dict[str, Any]:
        timeline = build_timeline(self.database, minutes=minutes, scanner=self.scanner)
        return timeline.as_dict()


def read_state() -> dict[str, Any] | None:
    """Lit l'état publié par le démon (utilisé par le tableau de bord)."""
    try:
        raw = Path(paths.state_file()).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def state_age(state: dict[str, Any] | None) -> float:
    if not state:
        return float("inf")
    return max(0.0, time.time() - float(state.get("ts", 0)))
