"""Moteur de surveillance : orchestre les capteurs et produit un instantané cohérent."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import psutil

from ..config import Config
from ..util import clamp
from ..analysis import TrendTracker, SwapTrend
from .cpu import CpuSnapshot, CpuWatcher
from .displays import DisplaysSnapshot, DisplaysWatcher
from .disk import DiskSnapshot, DiskWatcher
from .gpu import GpuSnapshot, GpuWatcher
from .memory import MemorySnapshot, MemoryWatcher
from .processes import AppGroup, ProcessInfo, ProcessWatcher


@dataclass
class Snapshot:
    """État complet du système à un instant donné."""

    ts: float
    memory: MemorySnapshot
    cpu: CpuSnapshot
    gpu: GpuSnapshot
    displays: DisplaysSnapshot
    disk: DiskSnapshot
    processes: list[ProcessInfo]
    groups: list[AppGroup]
    health_score: int
    health_label: str
    health_reasons: list[str] = field(default_factory=list)

    def group_for(self, app: str) -> AppGroup | None:
        for group in self.groups:
            if group.app == app:
                return group
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "memory": self.memory.as_dict(),
            "cpu": self.cpu.as_dict(),
            "gpu": self.gpu.as_dict(),
            "displays": self.displays.as_dict(),
            "disk": self.disk.as_dict(),
            "apps": [group.as_dict() for group in self.groups],
            "top_processes": [process.as_dict() for process in self.processes[:10]],
            "health": {
                "score": self.health_score,
                "label": self.health_label,
                "reasons": self.health_reasons,
            },
        }


class MonitorEngine:
    """Collecte périodique, économe en ressources et sans privilège particulier."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.memory_watcher = MemoryWatcher()
        self.cpu_watcher = CpuWatcher(throttle_temp_c=config.threshold("cpu", "throttle_temp_c", 90))
        self.gpu_watcher = GpuWatcher(
            journal_lookback_minutes=float(config.get("diagnostics.journal_lookback_minutes", 30))
        )
        self.displays_watcher = DisplaysWatcher()
        self.disk_watcher = DiskWatcher()
        self.process_watcher = ProcessWatcher(
            watchlist=config.watchlist,
            rss_warn_mb=config.threshold("process", "rss_warn_mb", 1500),
            blocking_warn_seconds=config.threshold("process", "uninterruptible_warn_seconds", 30),
        )
        self.trends = TrendTracker(
            window_minutes=max(30.0, config.threshold("process", "leak_min_window_minutes", 10) * 4)
        )
        self.swap_trend = SwapTrend()
        self.history: list[dict[str, float]] = []
        self.last_snapshot: Snapshot | None = None
        self._gpu_slow_ttl = 30.0
        self._gpu_snapshot: GpuSnapshot | None = None
        self._gpu_checked_at = 0.0

    # --- collecte ---------------------------------------------------------
    def collect(self) -> Snapshot:
        now = time.time()
        memory = self.memory_watcher.sample()
        cpu = self.cpu_watcher.sample()
        gpu = self._gpu_sample()
        displays = self.displays_watcher.detect()
        disk = self.disk_watcher.sample()
        processes, groups = self.process_watcher.sample()

        present = {group.app for group in groups if group.app}
        for group in groups:
            if group.app:
                self.trends.add(group.app, now, group.rss_mb)
        self.trends.forget_gone_apps(present)
        self.swap_trend.add(memory.swap_used_mb)

        score, label, reasons = self._health(memory, cpu, disk, displays, gpu)
        snapshot = Snapshot(
            ts=now,
            memory=memory,
            cpu=cpu,
            gpu=gpu,
            displays=displays,
            disk=disk,
            processes=processes,
            groups=groups,
            health_score=score,
            health_label=label,
            health_reasons=reasons,
        )
        self.last_snapshot = snapshot
        self._push_history(snapshot)
        return snapshot

    def _gpu_sample(self) -> GpuSnapshot:
        """Le GPU change lentement : on l'échantillonne moins souvent."""
        now = time.monotonic()
        if self._gpu_snapshot is None or now - self._gpu_checked_at > self._gpu_slow_ttl:
            self._gpu_snapshot = self.gpu_watcher.detect()
            self._gpu_checked_at = now
        return self._gpu_snapshot

    def _push_history(self, snapshot: Snapshot) -> None:
        self.history.append(
            {
                "ts": snapshot.ts,
                "mem_percent": snapshot.memory.percent,
                "swap_percent": snapshot.memory.swap_percent,
                "cpu_percent": snapshot.cpu.percent,
                "gpu_freq": float(snapshot.gpu.cur_freq_mhz or 0),
            }
        )
        if len(self.history) > 720:
            del self.history[: len(self.history) - 720]

    # --- santé ------------------------------------------------------------
    def _health(
        self,
        memory: MemorySnapshot,
        cpu: CpuSnapshot,
        disk: DiskSnapshot,
        displays: DisplaysSnapshot,
        gpu: GpuSnapshot,
    ) -> tuple[int, str, list[str]]:
        score = 100.0
        reasons: list[str] = []

        mem_warn = self.config.threshold("memory", "warn_percent", 85)
        swap_warn = self.config.threshold("swap", "warn_percent", 60)
        cpu_warn = self.config.threshold("cpu", "warn_percent", 85)
        disk_warn = self.config.threshold("disk", "free_warn_percent", 12)

        if memory.percent >= mem_warn:
            penalty = clamp((memory.percent - mem_warn) / max(1.0, 100 - mem_warn) * 35.0, 0, 35)
            score -= penalty
            reasons.append(f"mémoire à {memory.percent:.0f} % ({memory.available_mb:.0f} Mio disponibles)")
        if memory.swap_percent >= swap_warn:
            penalty = clamp((memory.swap_percent - swap_warn) / max(1.0, 100 - swap_warn) * 25.0, 0, 25)
            score -= penalty
            reasons.append(f"swap à {memory.swap_percent:.0f} %")
        if memory.swap_in_kbs + memory.swap_out_kbs > 2048:
            score -= 5
            reasons.append(
                f"activité de swap {memory.swap_in_kbs + memory.swap_out_kbs:.0f} Kio/s"
            )
        if cpu.percent >= cpu_warn:
            score -= clamp((cpu.percent - cpu_warn) / max(1.0, 100 - cpu_warn) * 15.0, 0, 15)
            reasons.append(f"CPU à {cpu.percent:.0f} %")
        if cpu.throttled:
            score -= 5
            reasons.append(f"throttling : {cpu.throttle_reason}")
        if disk.free_percent <= disk_warn:
            score -= 10
            reasons.append(f"disque à {disk.free_percent:.0f} % libre")
        if gpu.error_count:
            score -= min(10, 2 * gpu.error_count)
            reasons.append(f"{gpu.error_count} erreur(s) pilote graphique")
        if displays.issues:
            score -= min(5, len(displays.issues))
            reasons.extend(displays.issues[:2])
        if memory.oom_kills:
            score -= min(15, 3 * memory.oom_kills)
            reasons.append(f"{memory.oom_kills} OOM killer depuis le démarrage")

        score = int(clamp(score, 0, 100))
        if score >= 85:
            label = "Bon"
        elif score >= 65:
            label = "À surveiller"
        elif score >= 45:
            label = "Dégradé"
        else:
            label = "Critique"
        return score, label, reasons

    # --- divers -----------------------------------------------------------
    def should_speed_up(self, snapshot: Snapshot) -> bool:
        """Passe en cadence rapide dès qu'une ressource approche un seuil."""
        return (
            snapshot.memory.percent >= self.config.threshold("memory", "warn_percent", 85) - 8
            or snapshot.cpu.percent >= self.config.threshold("cpu", "warn_percent", 85) - 10
            or snapshot.health_score < 70
        )

    def self_usage_mb(self) -> float:
        try:
            return psutil.Process().memory_info().rss / 1048576
        except (psutil.Error, AttributeError):
            return 0.0
