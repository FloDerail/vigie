"""Surveillance des applications : consommation par application, réactivité, fuites."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Iterable

import psutil

from ..util import run

#: Préfixes D-Bus réellement exposés par les applications suivies.
#: Sous Wayland, la plupart des applications ne publient aucun nom de bus :
#: dans ce cas la réactivité est déclarée « non mesurable » plutôt que « figée »,
#: afin de ne jamais produire de fausse alerte.
BUS_PREFIXES: dict[str, str] = {
    "Firefox": "org.mozilla.firefox",
}

#: États psutil correspondant à un processus bloqué dans le noyau.
BLOCKING_STATES = {"disk-sleep", "uninterruptible", "stopped"}


@dataclass
class ProcessInfo:
    pid: int
    name: str
    rss_mb: float
    cpu_percent: float
    status: str
    threads: int
    app: str = ""
    cmd_hint: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "pid": self.pid,
            "name": self.name,
            "rss_mb": round(self.rss_mb, 1),
            "cpu_percent": round(self.cpu_percent, 1),
            "status": self.status,
            "threads": self.threads,
            "app": self.app,
        }


@dataclass
class AppGroup:
    app: str
    pids: list[int] = field(default_factory=list)
    rss_mb: float = 0.0
    cpu_percent: float = 0.0
    processes: int = 0
    unresponsive: bool = False
    probe: str = "non mesurable"
    blocking: bool = False
    blocking_seconds: float = 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "app": self.app,
            "pids": self.pids[:20],
            "rss_mb": round(self.rss_mb, 1),
            "cpu_percent": round(self.cpu_percent, 1),
            "processes": self.processes,
            "unresponsive": self.unresponsive,
            "probe": self.probe,
            "blocking": self.blocking,
            "blocking_seconds": round(self.blocking_seconds, 1),
        }


@dataclass
class ProcessWatcher:
    """Agrège les processus par application et détecte les blocages."""

    watchlist: dict[str, list[str]] = field(default_factory=dict)
    rss_warn_mb: float = 1500.0
    blocking_warn_seconds: float = 30.0
    probe_dbus: bool = True
    probe_interval_seconds: float = 30.0
    _prev_cpu: dict[int, tuple[float, float]] = field(default_factory=dict)
    _blocking_since: dict[int, float] = field(default_factory=dict)
    _last_probe: dict[str, float] = field(default_factory=dict)
    _probe_result: dict[str, bool] = field(default_factory=dict)
    _probe_reason: dict[str, str] = field(default_factory=dict)
    _bus_names: dict[str, str] = field(default_factory=dict)
    _bus_names_at: float = field(default=0.0)
    _pss_cache: dict[int, tuple[float, float]] = field(default_factory=dict)

    # --- collecte ---------------------------------------------------------
    def sample(self, limit: int = 15) -> tuple[list[ProcessInfo], list[AppGroup]]:
        processes: list[ProcessInfo] = []
        groups: dict[str, AppGroup] = {}
        now = time.monotonic()
        seen_pids: set[int] = set()

        for proc in psutil.process_iter(
            ["pid", "name", "status", "cpu_times", "memory_info", "num_threads", "cmdline"], ad_value=None
        ):
            try:
                pid = proc.info["pid"]
                status = proc.info["status"] or ""
                memory = proc.info["memory_info"]
                if memory is None:
                    continue
                # PSS (memoria proportionnelle) quand disponible : évite de compter
                # plusieurs fois les pages partagées des processus enfants.
                rss_mb = self._pss_mb(pid) or (memory.rss / 1048576)
                cpu_percent = self._cpu_percent(pid, proc.info["cpu_times"], now)
                cmdline = proc.info["cmdline"] or []
                cmd_hint = " ".join(cmdline[:2])[:120] if cmdline else (proc.info["name"] or "")
                app = self._match_app(proc.info["name"] or "", cmdline)

                info = ProcessInfo(
                    pid=pid,
                    name=(proc.info["name"] or "?")[:40],
                    rss_mb=rss_mb,
                    cpu_percent=cpu_percent,
                    status=status,
                    threads=int(proc.info["num_threads"] or 0),
                    app=app,
                    cmd_hint=cmd_hint,
                )
                processes.append(info)
                seen_pids.add(pid)

                if status in BLOCKING_STATES:
                    self._blocking_since.setdefault(pid, now)
                else:
                    self._blocking_since.pop(pid, None)

                if app:
                    group = groups.setdefault(app, AppGroup(app=app))
                    group.pids.append(pid)
                    group.rss_mb += rss_mb
                    group.cpu_percent += cpu_percent
                    group.processes += 1
                    if status in BLOCKING_STATES:
                        group.blocking = True
                        group.blocking_seconds = max(
                            group.blocking_seconds, now - self._blocking_since.get(pid, now)
                        )
            except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
                continue

        # Nettoyage des PID disparus.
        for tracked in list(self._blocking_since):
            if tracked not in seen_pids:
                self._blocking_since.pop(tracked, None)
        for tracked in list(self._prev_cpu):
            if tracked not in seen_pids:
                self._prev_cpu.pop(tracked, None)

        if self.probe_dbus:
            self._probe_groups(groups, now)

        processes.sort(key=lambda item: item.rss_mb, reverse=True)
        ordered = sorted(groups.values(), key=lambda group: group.rss_mb, reverse=True)
        return processes[:limit], ordered

    # --- détails ----------------------------------------------------------
    def _cpu_percent(self, pid: int, cpu_times: object, now: float) -> float:
        """Calcule l'utilisation CPU par différence de temps CPU (sans blocage)."""
        if cpu_times is None:
            return 0.0
        user = getattr(cpu_times, "user", 0.0)
        system = getattr(cpu_times, "system", 0.0)
        children_u = getattr(cpu_times, "children_user", 0.0)
        children_s = getattr(cpu_times, "children_system", 0.0)
        total = user + system + children_u + children_s
        previous = self._prev_cpu.get(pid)
        self._prev_cpu[pid] = (now, total)
        if previous is None:
            return 0.0
        prev_ts, prev_total = previous
        elapsed = max(0.05, now - prev_ts)
        cores = psutil.cpu_count(logical=True) or 1
        return max(0.0, (total - prev_total) / elapsed * 100.0 / cores)

    def _match_app(self, name: str, cmdline: list[str]) -> str:
        haystack = " ".join([name, *(cmdline[:3])]).lower()
        for app, patterns in self.watchlist.items():
            for pattern in patterns:
                if pattern.lower() in haystack:
                    return app
        return ""

    def _probe_groups(self, groups: dict[str, AppGroup], now: float) -> None:
        """Vérifie la réactivité des applications, sans jamais supposer un blocage.

        Trois cas distincts :

        * l'application expose un nom D-Bus et répond → réactive ;
        * elle expose un nom D-Bus mais ne répond pas (délai dépassé) → figée ;
        * elle n'expose aucun nom (cas courant sous Wayland) → non mesurable,
          et donc **aucune alerte n'est émise**.
        """
        for app, group in groups.items():
            prefix = BUS_PREFIXES.get(app)
            if not prefix:
                group.probe = "non mesurable"
                group.unresponsive = False
                continue

            bus_name = self._bus_name_for(prefix)
            if not bus_name:
                group.probe = "non mesurable"
                group.unresponsive = False
                continue

            last = self._last_probe.get(app, 0.0)
            if now - last >= self.probe_interval_seconds:
                responsive, reason = self._ping(bus_name)
                self._probe_result[app] = responsive
                self._probe_reason[app] = reason
                self._last_probe[app] = now

            responsive = self._probe_result.get(app, True)
            reason = self._probe_reason.get(app, "")
            if responsive:
                group.probe = "réactive"
                group.unresponsive = False
            elif reason == "absent":
                group.probe = "non mesurable"
                group.unresponsive = False
            else:
                group.probe = "figée"
                group.unresponsive = True

    def _bus_name_for(self, prefix: str) -> str | None:
        """Découvre sur le bus de session un nom réellement détenu par l'application."""
        now = time.monotonic()
        if now - self._bus_names_at > 60.0:
            self._bus_names = self._list_bus_names()
            self._bus_names_at = now
        for name, real in self._bus_names.items():
            if real.startswith(prefix):
                return real
        return None

    def _list_bus_names(self) -> dict[str, str]:
        result = run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.DBus",
                "--object-path",
                "/org/freedesktop/DBus",
                "--method",
                "org.freedesktop.DBus.ListNames",
            ],
            timeout=5.0,
        )
        names: dict[str, str] = {}
        if result.returncode != 0 or not result.stdout:
            return names
        for raw in result.stdout.split("'"):
            candidate = raw.strip()
            if candidate and "." in candidate and " " not in candidate:
                names[candidate] = candidate
        return names

    def _ping(self, bus_name: str) -> tuple[bool, str]:
        """Ping D-Bus sans effet de bord. Renvoie (réactive, motif)."""
        result = run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                bus_name,
                "--object-path",
                "/",
                "--method",
                "org.freedesktop.DBus.Peer.Ping",
            ],
            timeout=3.0,
        )
        if result.returncode == 0:
            return True, ""
        if result.returncode == 124:
            return False, "délai dépassé"
        stderr = (result.stderr or "").lower()
        if "serviceunknown" in stderr or "namehasnoowner" in stderr or "unknown" in stderr:
            return False, "absent"
        return False, "erreur de sonde"

    def _pss_mb(self, pid: int) -> float | None:
        """Mémoire proportionnelle (PSS) du processus, mise en cache 10 s."""
        now = time.monotonic()
        cached = self._pss_cache.get(pid)
        if cached is not None and now - cached[0] < 10.0:
            return cached[1]
        try:
            with open(f"/proc/{pid}/smaps_rollup", encoding="ascii", errors="replace") as handle:
                for line in handle:
                    if line.startswith("Pss:"):
                        value = int(line.split()[1]) / 1024.0
                        self._pss_cache[pid] = (now, value)
                        return value
        except (OSError, ValueError):
            return None
        return None

    def blocking_processes(self) -> list[tuple[int, float]]:
        """Processus en attente noyau, avec la durée observée."""
        now = time.monotonic()
        result = []
        for pid, since in self._blocking_since.items():
            duration = now - since
            if duration >= self.blocking_warn_seconds:
                result.append((pid, duration))
        return result

    def owned_pids(self, app: str, groups: Iterable[AppGroup]) -> list[int]:
        for group in groups:
            if group.app == app:
                return list(group.pids)
        return []

    def top_consumers(self, processes: list[ProcessInfo], count: int = 5) -> list[ProcessInfo]:
        return sorted(processes, key=lambda item: item.rss_mb, reverse=True)[:count]


def process_age_seconds(pid: int) -> float | None:
    try:
        return time.time() - psutil.Process(pid).create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
        return None


def pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
