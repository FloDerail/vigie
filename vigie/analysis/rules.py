"""Règles d'alerte : transforme les mesures en diagnostics exploitables."""

from __future__ import annotations  # annotations différées

import time
from dataclasses import dataclass, field
from typing import Any

from ..analysis import TrendResult
from ..config import Config
from ..monitoring.engine import Snapshot

SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}


def _swap_top_consumer() -> str:
    """Complète une alerte swap avec l'application qui en détient le plus.

    Lecture de `/proc`, mise en cache 10 s : jamais d'échec bloquant pour la
    surveillance, la phrase est simplement omise.
    """
    try:
        from ..swap import consumers

        top = consumers(limit=1)
    except Exception:  # pragma: no cover - /proc indisponible
        return ""
    if not top:
        return ""
    return f" « {top[0].name} » en détient {top[0].swap_mb:.0f} Mio."


@dataclass
class Alert:
    category: str
    severity: str
    message: str
    resource: str = ""
    process: str = ""
    values: dict[str, Any] = field(default_factory=dict)
    recommendation: str = ""
    fingerprint: str = ""
    ts: float = field(default_factory=time.time)

    def key(self) -> str:
        if self.fingerprint:
            return self.fingerprint
        parts = [self.category, self.resource, self.process, self.severity]
        return ":".join(parts)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "category": self.category,
            "severity": self.severity,
            "message": self.message,
            "resource": self.resource,
            "process": self.process,
            "values": self.values,
            "recommendation": self.recommendation,
        }


@dataclass
class RuleEngine:
    """Évalue les seuils avec temporisation pour éviter le bruit."""

    config: Config
    cooldown_seconds: float = 600.0
    _last_emitted: dict[str, float] = field(default_factory=dict)
    _cpu_high_since: float | None = None
    _last_level: dict[str, str] = field(default_factory=dict)

    def evaluate(self, snapshot: Snapshot, trends: dict[str, TrendResult] | None = None) -> list[Alert]:
        alerts: list[Alert] = []
        alerts.extend(self._memory(snapshot))
        alerts.extend(self._swap(snapshot))
        alerts.extend(self._cpu(snapshot))
        alerts.extend(self._gpu(snapshot))
        alerts.extend(self._disk(snapshot))
        alerts.extend(self._displays(snapshot))
        alerts.extend(self._apps(snapshot, trends or {}))
        alerts.extend(self._blocked(snapshot))
        alerts.extend(self._freeze_risk(snapshot))
        return self._filter(alerts)

    # --- risque de gel complet --------------------------------------------
    def _freeze_risk(self, snapshot: Snapshot) -> list[Alert]:
        """Prévenir *avant* le gel : plusieurs signaux faibles valent un signal fort.

        Un gel complet (souris et clavier figés) arrive rarement sur un seul
        indicateur : c'est la combinaison d'un swap saturé, d'une pression
        mémoire ou d'entrées-sorties élevée et d'une mémoire disponible quasi
        nulle. On compte les signaux plutôt que d'attendre le dernier.
        """
        memory = snapshot.memory
        swap_threshold = self.config.threshold("freeze", "swap_percent", 70)
        memory_pressure = self.config.threshold("freeze", "memory_pressure_some", 25)
        memory_full = self.config.threshold("freeze", "memory_full_avg10", 5)
        io_pressure = self.config.threshold("freeze", "io_pressure_some", 40)
        available_floor = self.config.threshold("freeze", "available_percent", 8)
        min_signals = int(self.config.threshold("freeze", "min_signals", 3))

        signals: list[str] = []
        if memory.swap_percent >= swap_threshold:
            signals.append(f"swap à {memory.swap_percent:.0f} %")
        if memory.pressure_some_avg10 >= memory_pressure or memory.pressure_full_avg10 >= memory_full:
            signals.append(f"pression mémoire {memory.pressure_some_avg10:.0f}")
        io_some = getattr(snapshot.disk, "io_pressure_some", 0.0)
        if io_some >= io_pressure:
            signals.append(f"pression disque {io_some:.0f}")
        if memory.available_percent <= available_floor:
            signals.append(f"{memory.available_mb:.0f} Mio disponibles")

        if len(signals) < 2:
            return []
        severity = "critical" if len(signals) >= min_signals else "warning"
        biggest = sorted(snapshot.groups, key=lambda item: item.rss_mb, reverse=True)[:2]
        culprit = ""
        if biggest:
            culprit = " Principaux consommateurs : " + ", ".join(
                f"{group.app} ({group.rss_mb:.0f} Mio)" for group in biggest if group.app
            ) + "."
        return [
            Alert(
                category="freeze",
                severity=severity,
                message=(
                    f"Risque de gel du poste : {', '.join(signals)}.{culprit}"
                ),
                resource="system",
                process=biggest[0].app if biggest else "",
                values={
                    "swap_percent": memory.swap_percent,
                    "pressure_memory": memory.pressure_some_avg10,
                    "pressure_io": io_some,
                    "available_mb": memory.available_mb,
                    "signaux": len(signals),
                },
                recommendation=(
                    "Enregistrez votre travail (Drift) et fermez des onglets ou applications. "
                    "La boîte noire conserve l'état exact si le poste se fige."
                ),
            )
        ]

    # --- mémoire ----------------------------------------------------------
    def _memory(self, snapshot: Snapshot) -> list[Alert]:
        memory = snapshot.memory
        warn = self.config.threshold("memory", "warn_percent", 85)
        critical = self.config.threshold("memory", "critical_percent", 93)
        avail_critical = self.config.threshold("memory", "available_critical_mb", 700)
        pressure_warn = self.config.threshold("memory", "pressure_warn", 10)
        pressure_critical = self.config.threshold("memory", "pressure_critical", 30)
        alerts: list[Alert] = []

        top_app = self._biggest_app(snapshot)
        culprit = ""
        if top_app and top_app.rss_mb > 500:
            culprit = f" {top_app.app} consomme actuellement {top_app.rss_mb:.0f} Mio."

        if memory.percent >= critical:
            alerts.append(
                Alert(
                    category="memory",
                    severity="critical",
                    message=(
                        f"Mémoire critique : {memory.percent:.0f} % utilisés, "
                        f"{memory.available_mb:.0f} Mio disponibles.{culprit}"
                    ),
                    resource="ram",
                    process=top_app.app if top_app else "",
                    values=memory.as_dict(),
                    recommendation=(
                        "Fermer des onglets ou applications. Le noyau peut tuer des processus (OOM killer)."
                    ),
                )
            )
        elif memory.percent >= warn:
            alerts.append(
                Alert(
                    category="memory",
                    severity="warning",
                    message=(
                        f"Mémoire élevée : {memory.percent:.0f} % utilisés, "
                        f"{memory.available_mb:.0f} Mio disponibles.{culprit}"
                    ),
                    resource="ram",
                    process=top_app.app if top_app else "",
                    values=memory.as_dict(),
                    recommendation="Libérer de la mémoire en fermant les applications inutilisées.",
                )
            )

        if memory.available_mb <= avail_critical:
            alerts.append(
                Alert(
                    category="memory",
                    severity="critical",
                    message=(
                        f"Mémoire disponible inférieure à {avail_critical:.0f} Mio "
                        f"({memory.available_mb:.0f} Mio).{culprit}"
                    ),
                    resource="ram",
                    process=top_app.app if top_app else "",
                    values=memory.as_dict(),
                    recommendation="Risque immédiat de blocage : fermer une application lourde.",
                )
            )

        if memory.pressure_available and memory.pressure_some_avg10 >= pressure_warn:
            severity = "critical" if memory.pressure_some_avg10 >= pressure_critical else "warning"
            alerts.append(
                Alert(
                    category="memory",
                    severity=severity,
                    message=(
                        "Pression mémoire (PSI) élevée : "
                        f"{memory.pressure_some_avg10:.1f} % du temps au moins une tâche attend la mémoire."
                    ),
                    resource="ram",
                    values={"pressure_some_avg10": memory.pressure_some_avg10},
                    recommendation="La mémoire est le goulot d'étranglement actuel : réduire la charge.",
                )
            )

        if memory.oom_kills:
            alerts.append(
                Alert(
                    category="memory",
                    severity="warning",
                    message=(
                        f"{memory.oom_kills} processus tué(s) par l'OOM killer depuis le démarrage : "
                        "la mémoire a déjà été épuisée."
                    ),
                    resource="ram",
                    values={"oom_kills": memory.oom_kills},
                    recommendation="Consulter le rapport de diagnostic pour identifier les victimes.",
                )
            )
        return alerts

    # --- swap -------------------------------------------------------------
    def _swap(self, snapshot: Snapshot) -> list[Alert]:
        memory = snapshot.memory
        warn = self.config.threshold("swap", "warn_percent", 60)
        critical = self.config.threshold("swap", "critical_percent", 85)
        io_warn = self.config.threshold("swap", "io_warn_kbs", 4096)
        io_critical = self.config.threshold("swap", "io_critical_kbs", 16384)
        alerts: list[Alert] = []
        total_io = memory.swap_in_kbs + memory.swap_out_kbs
        occupant = _swap_top_consumer() if memory.swap_percent >= warn else ""

        if memory.swap_percent >= critical:
            alerts.append(
                Alert(
                    category="swap",
                    severity="critical",
                    message=(
                        f"Swap saturée : {memory.swap_used_mb:.0f} / {memory.swap_total_mb:.0f} Mio "
                        f"({memory.swap_percent:.0f} %).{occupant}"
                    ),
                    resource="swap",
                    values=memory.as_dict(),
                    recommendation=(
                        "Saturation du swap : les accès deviennent très lents et peuvent figer la session. "
                        "Vider le swap n'aide pas (il faut de la RAM libre) : « vigie swap » "
                        "montre qui l'occupe, et zram est le remède durable (avec votre accord)."
                    ),
                )
            )
        elif memory.swap_percent >= warn:
            alerts.append(
                Alert(
                    category="swap",
                    severity="warning",
                    message=(
                        f"Swap très utilisée : {memory.swap_used_mb:.0f} Mio sur "
                        f"{memory.swap_total_mb:.0f} Mio ({memory.swap_percent:.0f} %).{occupant}"
                    ),
                    resource="swap",
                    values=memory.as_dict(),
                    recommendation=(
                        "La mémoire vive est insuffisante pour la charge actuelle. "
                        "« vigie swap » identifie l'application responsable."
                    ),
                )
            )

        if total_io >= io_warn:
            severity = "critical" if total_io >= io_critical else "warning"
            alerts.append(
                Alert(
                    category="swap",
                    severity=severity,
                    message=(
                        f"Activité de swap intense : {memory.swap_in_kbs:.0f} Kio/s entrée, "
                        f"{memory.swap_out_kbs:.0f} Kio/s sortie."
                    ),
                    resource="swap",
                    values={"swap_in_kbs": memory.swap_in_kbs, "swap_out_kbs": memory.swap_out_kbs},
                    recommendation="Le système échange intensément : cause classique de saccades et de gels.",
                )
            )

        eta = snapshot_swap_eta(snapshot, self.config)
        if eta is not None and eta < 30:
            alerts.append(
                Alert(
                    category="swap",
                    severity="warning",
                    message=f"Le swap pourrait être saturé dans ~{max(1.0, eta):.0f} minute(s) au rythme actuel.",
                    resource="swap",
                    values={"swap_eta_minutes": round(eta, 1)},
                    recommendation="Anticiper : fermer une application avant le blocage.",
                )
            )
        return alerts

    # --- CPU --------------------------------------------------------------
    def _cpu(self, snapshot: Snapshot) -> list[Alert]:
        cpu = snapshot.cpu
        warn = self.config.threshold("cpu", "warn_percent", 85)
        critical = self.config.threshold("cpu", "critical_percent", 95)
        sustained = self.config.threshold("cpu", "sustained_seconds", 120)
        alerts: list[Alert] = []
        now = time.time()

        if cpu.percent >= warn:
            self._cpu_high_since = self._cpu_high_since or now
            duration = now - self._cpu_high_since
            if duration >= sustained:
                top = snapshot.processes[0] if snapshot.processes else None
                detail = f" (principal consommateur : {top.name}, {top.cpu_percent:.0f} %)" if top else ""
                alerts.append(
                    Alert(
                        category="cpu",
                        severity="critical" if cpu.percent >= critical else "warning",
                        message=(
                            f"Charge CPU soutenue à {cpu.percent:.0f} % depuis {duration / 60:.0f} minutes{detail}."
                        ),
                        resource="cpu",
                        process=top.name if top else "",
                        values=cpu.as_dict(),
                        recommendation="Identifier la tâche coûteuse ; une charge durable peut provoquer des gels.",
                    )
                )
        else:
            self._cpu_high_since = None

        if cpu.throttled:
            alerts.append(
                Alert(
                    category="cpu",
                    severity="warning",
                    message=f"Throttling CPU probable : {cpu.throttle_reason}.",
                    resource="cpu",
                    values=cpu.as_dict(),
                    recommendation=(
                        "Vérifier l'aération et la poussière du ventilateur ; éviter les charges longues "
                        "sur batterie ou en mode silencieux."
                    ),
                )
            )
        return alerts

    # --- GPU --------------------------------------------------------------
    def _gpu(self, snapshot: Snapshot) -> list[Alert]:
        gpu = snapshot.gpu
        warn = self.config.threshold("gpu", "error_warn", 1)
        critical = self.config.threshold("gpu", "error_critical", 5)
        alerts: list[Alert] = []
        if not gpu.available:
            return alerts

        if gpu.error_count >= warn:
            severity = "critical" if gpu.error_count >= critical else "warning"
            sample = gpu.recent_errors[-1] if gpu.recent_errors else ""
            alerts.append(
                Alert(
                    category="gpu",
                    severity=severity,
                    message=(
                        f"{gpu.error_count} erreur(s) du pilote graphique {gpu.driver} sur les 30 dernières "
                        f"minutes." + (f" Dernière : {sample[:160]}" if sample else "")
                    ),
                    resource="gpu",
                    values=gpu.as_dict(),
                    recommendation="Erreurs du pilote xe : noter l'heure et la configuration d'écrans associée.",
                )
            )
        if gpu.resets:
            alerts.append(
                Alert(
                    category="gpu",
                    severity="critical",
                    message=f"Réinitialisation GPU détectée ({gpu.resets}) : risque de gel de l'affichage.",
                    resource="gpu",
                    values=gpu.as_dict(),
                    recommendation="Éviter de changer la configuration d'écrans pendant une session critique.",
                )
            )
        return alerts

    # --- disque -----------------------------------------------------------
    def _disk(self, snapshot: Snapshot) -> list[Alert]:
        disk = snapshot.disk
        warn = self.config.threshold("disk", "free_warn_percent", 12)
        critical = self.config.threshold("disk", "free_critical_percent", 5)
        io_warn = self.config.threshold("disk", "io_pressure_warn", 20)
        io_critical = self.config.threshold("disk", "io_pressure_critical", 50)
        alerts: list[Alert] = []

        if disk.free_percent <= warn:
            alerts.append(
                Alert(
                    category="disk",
                    severity="critical" if disk.free_percent <= critical else "warning",
                    message=f"Espace disque faible : {disk.free_gb:.1f} Gio libres ({disk.free_percent:.0f} %).",
                    resource="disk",
                    values=disk.as_dict(),
                    recommendation="Libérer de l'espace : un disque plein bloque les applications.",
                )
            )
        if disk.io_pressure_some >= io_warn:
            alerts.append(
                Alert(
                    category="disk",
                    severity="critical" if disk.io_pressure_some >= io_critical else "warning",
                    message=(
                        f"Attente d'entrée-sortie élevée : {disk.io_pressure_some:.1f} % du temps "
                        f"({disk.read_mbs:.1f} Mio/s lecture, {disk.write_mbs:.1f} Mio/s écriture)."
                    ),
                    resource="disk",
                    values=disk.as_dict(),
                    recommendation=(
                        "Souvent lié au swap sur SSD : réduire la pression mémoire calme les accès disque."
                    ),
                )
            )
        if disk.io_errors:
            alerts.append(
                Alert(
                    category="disk",
                    severity="warning",
                    message=f"{disk.io_errors} erreur(s) d'entrée-sortie dans le journal du noyau (30 min).",
                    resource="disk",
                    values=disk.as_dict(),
                    recommendation="Vérifier la santé du SSD (SMART) ; ne rien modifier sans sauvegarde.",
                )
            )
        if disk.nvme_temp_c and disk.nvme_temp_c >= 75:
            alerts.append(
                Alert(
                    category="disk",
                    severity="warning",
                    message=f"SSD NVMe chaud : {disk.nvme_temp_c:.0f} °C.",
                    resource="disk",
                    values=disk.as_dict(),
                    recommendation="Le SSD ralentit au-delà de 80 °C : vérifier la ventilation.",
                )
            )
        return alerts

    # --- écrans -----------------------------------------------------------
    def _displays(self, snapshot: Snapshot) -> list[Alert]:
        alerts: list[Alert] = []
        expected = int(self.config.get("display.expected_screens", 3) or 0)
        displays = snapshot.displays
        if expected and displays.connected_count < expected:
            alerts.append(
                Alert(
                    category="display",
                    severity="warning",
                    message=(
                        f"{displays.connected_count} écran(s) détecté(s) pour {expected} attendu(s) : "
                        "un écran a peut-être été déconnecté."
                    ),
                    resource="display",
                    values=displays.as_dict(),
                    recommendation="Vérifier les câbles et la configuration d'affichage GNOME.",
                )
            )
        return alerts

    # --- applications -----------------------------------------------------
    def _apps(self, snapshot: Snapshot, trends: dict[str, TrendResult]) -> list[Alert]:
        alerts: list[Alert] = []
        rss_warn = self.config.threshold("process", "rss_warn_mb", 1500)
        rss_critical = self.config.threshold("process", "rss_critical_mb", 3000)
        leak_slope = self.config.threshold("process", "leak_slope_mb_per_min", 40)
        leak_window = self.config.threshold("process", "leak_min_window_minutes", 10)

        for group in snapshot.groups:
            if not group.app:
                continue
            if group.rss_mb >= rss_critical:
                severity = "critical"
            elif group.rss_mb >= rss_warn:
                severity = "warning"
            else:
                severity = ""
            if severity:
                alerts.append(
                    Alert(
                        category="application",
                        severity=severity,
                        message=(
                            f"{group.app} consomme {group.rss_mb:.0f} Mio de mémoire "
                            f"sur {group.processes} processus."
                        ),
                        resource="ram",
                        process=group.app,
                        values=group.as_dict(),
                        recommendation="Réduire les onglets ou redémarrer l'application au calme.",
                    )
                )

            trend = trends.get(group.app)
            if (
                trend
                and trend.window_minutes >= leak_window
                and trend.slope_mb_per_min >= leak_slope
                and group.rss_mb > 400
            ):
                alerts.append(
                    Alert(
                        category="leak",
                        severity="warning",
                        message=(
                            f"Suspicion de fuite mémoire dans {group.app} : "
                            f"+{trend.slope_mb_per_min:.0f} Mio/min depuis "
                            f"{trend.window_minutes:.0f} min ({trend.first_mb:.0f} → {trend.last_mb:.0f} Mio)."
                        ),
                        resource="ram",
                        process=group.app,
                        values=trend.as_dict(),
                        recommendation=(
                            "Surveiller l'évolution ; si la croissance continue, sauvegarder le travail "
                            "et redémarrer l'application manuellement."
                        ),
                    )
                )

            if group.unresponsive:
                allowed = group.app not in set(self.config.get("recovery.never_auto_restart", []))
                alerts.append(
                    Alert(
                        category="unresponsive",
                        severity="critical",
                        message=(
                            f"{group.app} ne répond plus au bus de session "
                            f"({group.processes} processus, {group.rss_mb:.0f} Mio)."
                        ),
                        resource="application",
                        process=group.app,
                        values=group.as_dict(),
                        recommendation=(
                            "Sauvegarder le travail des autres applications, puis fermer manuellement. "
                            if allowed
                            else "Application protégée : aucune action automatique ne sera tentée."
                        ),
                    )
                )
        return alerts

    # --- processus bloqués ------------------------------------------------
    def _blocked(self, snapshot: Snapshot) -> list[Alert]:
        alerts: list[Alert] = []
        blocked = self.snapshot_blocked(snapshot)
        for pid, seconds in blocked:
            name = ""
            for process in snapshot.processes:
                if process.pid == pid:
                    name = process.name
                    break
            alerts.append(
                Alert(
                    category="blocked",
                    severity="warning" if seconds < 60 else "critical",
                    message=(
                        f"Processus {name or pid} en attente noyau (état D) depuis {seconds:.0f} s : "
                        "il attend une entrée-sortie qui ne répond pas."
                    ),
                    resource="process",
                    process=name or str(pid),
                    values={"pid": pid, "seconds": round(seconds, 1)},
                    recommendation=(
                        "Un état D prolongé est typique d'une saturation du swap ou d'un disque lent. "
                        "Ne pas tuer le processus : attendre le retour des entrées-sorties."
                    ),
                )
            )
        return alerts

    @staticmethod
    def snapshot_blocked(snapshot: Snapshot) -> list[tuple[int, float]]:
        blocked: list[tuple[int, float]] = []
        for group in snapshot.groups:
            if group.blocking and group.blocking_seconds >= 30:
                blocked.append((group.pids[0] if group.pids else 0, group.blocking_seconds))
        return blocked

    # --- filtrage ---------------------------------------------------------
    def _filter(self, alerts: list[Alert]) -> list[Alert]:
        """Évite les doublons : même alerte non répétée avant le délai de temporisation."""
        now = time.time()
        kept: list[Alert] = []
        for alert in alerts:
            key = alert.key()
            last = self._last_emitted.get(key)
            previous_level = self._last_level.get(key)
            escalated = previous_level is not None and SEVERITY_RANK.get(alert.severity, 0) > SEVERITY_RANK.get(
                previous_level, 0
            )
            if last is not None and not escalated and now - last < self.cooldown_seconds:
                continue
            self._last_emitted[key] = now
            self._last_level[key] = alert.severity
            kept.append(alert)
        return kept

    def _biggest_app(self, snapshot: Snapshot):
        candidates = [group for group in snapshot.groups if group.rss_mb > 0]
        return max(candidates, key=lambda group: group.rss_mb) if candidates else None

    def note_emitted(self, alert: Alert, ts: float) -> None:
        """Réenregistre les temporisations après un redémarrage du service."""
        self._last_emitted[alert.key()] = ts
        self._last_level[alert.key()] = alert.severity


def snapshot_swap_eta(snapshot: Snapshot, config: Config) -> float | None:
    """Estimation grossière du temps avant saturation du swap (minutes)."""
    memory = snapshot.memory
    if memory.swap_total_mb <= 0:
        return None
    remaining = memory.swap_total_mb - memory.swap_used_mb
    if remaining <= 0:
        return 0.0
    # Débit net observé (sortie - entrée), en Mio/min.
    net = (memory.swap_out_kbs - memory.swap_in_kbs) / 1024.0 * 60.0
    if net <= 1.0:
        return None
    return remaining / net
