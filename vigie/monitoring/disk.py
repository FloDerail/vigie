"""Surveillance du stockage : espace, activité, latences, température NVMe, erreurs I/O."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from ..util import read_int, read_text, run
from .memory import read_pressure


@dataclass
class DiskSnapshot:
    mount: str
    total_gb: float
    used_gb: float
    free_gb: float
    free_percent: float
    read_mbs: float
    write_mbs: float
    read_iops: float
    write_iops: float
    busy_percent: float
    io_pressure_some: float
    io_pressure_full: float
    nvme_temp_c: float | None
    nvme_wear_percent: float | None
    io_errors: int
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "mount": self.mount,
            "free_gb": round(self.free_gb, 1),
            "free_percent": round(self.free_percent, 1),
            "read_mbs": round(self.read_mbs, 1),
            "write_mbs": round(self.write_mbs, 1),
            "busy_percent": round(self.busy_percent, 1),
            "io_pressure_some": self.io_pressure_some,
            "io_pressure_full": self.io_pressure_full,
            "nvme_temp_c": self.nvme_temp_c,
            "io_errors": self.io_errors,
        }


@dataclass
class DiskWatcher:
    """Suit l'espace disque, les débits et les blocages d'entrée-sortie."""

    mount: str = "/"
    _prev: tuple[float, dict[str, int]] | None = None
    _errors_checked_at: float = 0.0
    _io_errors: int = 0
    _notes: list[str] = field(default_factory=list)

    def sample(self) -> DiskSnapshot:
        usage = psutil.disk_usage(self.mount)
        counters = psutil.disk_io_counters()

        read_mbs = write_mbs = read_iops = write_iops = busy = 0.0
        now = time.monotonic()
        if counters is not None:
            current = {
                "read_bytes": counters.read_bytes,
                "write_bytes": counters.write_bytes,
                "read_count": counters.read_count,
                "write_count": counters.write_count,
                "busy_time": getattr(counters, "busy_time", 0),
            }
            if self._prev is not None:
                prev_ts, prev = self._prev
                elapsed = max(0.05, now - prev_ts)
                read_mbs = max(0.0, (current["read_bytes"] - prev["read_bytes"]) / 1048576 / elapsed)
                write_mbs = max(0.0, (current["write_bytes"] - prev["write_bytes"]) / 1048576 / elapsed)
                read_iops = max(0.0, (current["read_count"] - prev["read_count"]) / elapsed)
                write_iops = max(0.0, (current["write_count"] - prev["write_count"]) / elapsed)
                busy = max(0.0, (current["busy_time"] - prev["busy_time"]) / 10.0 / elapsed)
            self._prev = (now, current)

        pressure = read_pressure("io")
        return DiskSnapshot(
            mount=self.mount,
            total_gb=usage.total / 1e9,
            used_gb=usage.used / 1e9,
            free_gb=usage.free / 1e9,
            free_percent=usage.free / usage.total * 100.0 if usage.total else 0.0,
            read_mbs=read_mbs,
            write_mbs=write_mbs,
            read_iops=read_iops,
            write_iops=write_iops,
            busy_percent=min(100.0, busy),
            io_pressure_some=pressure.get("some_avg10", 0.0),
            io_pressure_full=pressure.get("full_avg10", 0.0),
            nvme_temp_c=self._nvme_temp(),
            nvme_wear_percent=self._nvme_wear(),
            io_errors=self._scan_io_errors(),
            notes=list(self._notes),
        )

    # --- détails ----------------------------------------------------------
    def _nvme_temp(self) -> float | None:
        try:
            sensors = psutil.sensors_temperatures() or {}
            for chip, entries in sensors.items():
                if "nvme" not in chip:
                    continue
                for entry in entries:
                    if (entry.label or "").lower() == "composite":
                        return entry.current
                if entries:
                    return entries[0].current
        except (OSError, AttributeError):
            pass
        return None

    def _nvme_wear(self) -> float | None:
        for hwmon in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
            if (read_text(hwmon / "name", "") or "") != "nvme":
                continue
            value = read_int(hwmon / "percent_used")
            if value is None:
                continue
            # percent_used est en 1/100 de pourcent.
            return value / 100.0
        return None

    def _scan_io_errors(self) -> int:
        """Compte les erreurs d'E/S du noyau récentes (mis en cache 2 minutes)."""
        now = time.monotonic()
        if now - self._errors_checked_at < 120:
            return self._io_errors
        result = run(
            [
                "journalctl",
                "-k",
                "--no-pager",
                "-o",
                "cat",
                "--since",
                "-30 min",
                "--grep",
                "I/O error|Buffer I/O|nvme.*(error|timeout|reset)|EXT4-fs error|blk_update_request",
            ],
            timeout=10.0,
        )
        self._io_errors = len(result.stdout.splitlines()) if result.returncode == 0 and result.stdout else 0
        self._errors_checked_at = now
        return self._io_errors
