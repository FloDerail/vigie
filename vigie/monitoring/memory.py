"""Surveillance de la mémoire vive et du swap."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import psutil

from ..util import clamp, read_text, run

#: Cache du comptage OOM (journalctl est coûteux : jamais à chaque cycle).
_OOM_TTL_SECONDS = 120.0


def read_pressure(kind: str = "memory") -> dict[str, float]:
    """Lit /proc/pressure/<kind> (Pressure Stall Information). Renvoie {} si absent."""
    raw = read_text(f"/proc/pressure/{kind}")
    if not raw:
        return {}
    result: dict[str, float] = {}
    for line in raw.splitlines():
        parts = line.split()
        if not parts:
            continue
        scope = parts[0]
        for item in parts[1:]:
            key, sep, value = item.partition("=")
            if not sep:
                continue
            try:
                result[f"{scope}_{key}"] = float(value)
            except ValueError:
                continue
    return result


@dataclass
class MemorySnapshot:
    """État instantané de la mémoire et du swap."""

    total_mb: float
    used_mb: float
    available_mb: float
    percent: float
    free_mb: float
    cached_mb: float
    buffers_mb: float
    shared_mb: float
    reclaimable_mb: float
    swap_total_mb: float
    swap_used_mb: float
    swap_percent: float
    swap_in_kbs: float = 0.0
    swap_out_kbs: float = 0.0
    pressure_some_avg10: float = 0.0
    pressure_full_avg10: float = 0.0
    pressure_available: bool = False
    oom_kills: int = 0

    @property
    def available_percent(self) -> float:
        if self.total_mb <= 0:
            return 0.0
        return clamp(self.available_mb / self.total_mb * 100.0, 0.0, 100.0)

    @property
    def swap_active(self) -> bool:
        return self.swap_in_kbs + self.swap_out_kbs > 64.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_mb": round(self.total_mb),
            "used_mb": round(self.used_mb),
            "available_mb": round(self.available_mb),
            "percent": round(self.percent, 1),
            "free_mb": round(self.free_mb),
            "cached_mb": round(self.cached_mb),
            "reclaimable_mb": round(self.reclaimable_mb),
            "swap_total_mb": round(self.swap_total_mb),
            "swap_used_mb": round(self.swap_used_mb),
            "swap_percent": round(self.swap_percent, 1),
            "swap_in_kbs": round(self.swap_in_kbs, 1),
            "swap_out_kbs": round(self.swap_out_kbs, 1),
            "pressure_some_avg10": self.pressure_some_avg10,
            "pressure_full_avg10": self.pressure_full_avg10,
            "oom_kills": self.oom_kills,
        }


@dataclass
class MemoryWatcher:
    """Collecte l'état mémoire et calcule les débits réels de swap-in/swap-out."""

    oom_ttl: float = _OOM_TTL_SECONDS
    _prev_swap: tuple[int, int] | None = None
    _prev_monotonic: float | None = None
    _oom_count: int = 0
    _oom_checked_at: float = field(default=0.0)

    def sample(self) -> MemorySnapshot:
        vm = psutil.virtual_memory()
        sm = psutil.swap_memory()

        now = time.monotonic()
        swap_in_kbs = 0.0
        swap_out_kbs = 0.0
        if self._prev_swap is not None and self._prev_monotonic is not None:
            elapsed = max(0.05, now - self._prev_monotonic)
            prev_in, prev_out = self._prev_swap
            swap_in_kbs = max(0.0, (sm.sin - prev_in) / 1024.0 / elapsed)
            swap_out_kbs = max(0.0, (sm.sout - prev_out) / 1024.0 / elapsed)
        self._prev_swap = (sm.sin, sm.sout)
        self._prev_monotonic = now

        pressure = read_pressure("memory")
        cached = getattr(vm, "cached", 0) or 0
        buffers = getattr(vm, "buffers", 0) or 0

        return MemorySnapshot(
            total_mb=vm.total / 1048576,
            used_mb=(vm.total - vm.available) / 1048576,
            available_mb=vm.available / 1048576,
            percent=vm.percent,
            free_mb=vm.free / 1048576,
            cached_mb=cached / 1048576,
            buffers_mb=buffers / 1048576,
            shared_mb=(getattr(vm, "shared", 0) or 0) / 1048576,
            reclaimable_mb=(cached + buffers) / 1048576,
            swap_total_mb=sm.total / 1048576,
            swap_used_mb=sm.used / 1048576,
            swap_percent=sm.percent,
            swap_in_kbs=swap_in_kbs,
            swap_out_kbs=swap_out_kbs,
            pressure_some_avg10=pressure.get("some_avg10", 0.0),
            pressure_full_avg10=pressure.get("full_avg10", 0.0),
            pressure_available=bool(pressure),
            oom_kills=self.oom_kills(),
        )

    def oom_kills(self) -> int:
        """Nombre d'OOM killer déclenchés depuis le démarrage (mis en cache)."""
        if time.monotonic() - self._oom_checked_at > self.oom_ttl:
            self._oom_count = count_oom_kills()
            self._oom_checked_at = time.monotonic()
        return self._oom_count


def count_oom_kills() -> int:
    """Compte les tués par OOM depuis le démarrage.

    `dmesg` est restreint sur ce système (kernel.dmesg_restrict=1) : on interroge
    `journalctl -k`, accessible à l'utilisateur pour son propre journal.
    """
    result = run(
        ["journalctl", "-k", "-b", "--no-pager", "-o", "cat", "--grep", "Out of memory|oom-kill:"],
        timeout=8.0,
    )
    if result.returncode != 0 or not result.stdout:
        return 0
    return sum(1 for line in result.stdout.splitlines() if "Out of memory" in line or "oom-kill:" in line)
