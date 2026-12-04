"""Surveillance du processeur : charge, fréquences, températures, throttling."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import psutil

from ..util import clamp, read_int


@dataclass
class CpuSnapshot:
    percent: float
    percpu: list[float]
    load1: float
    load5: float
    load15: float
    freq_current_mhz: float | None
    freq_min_mhz: float | None
    freq_max_mhz: float | None
    package_temp_c: float | None
    core_temps_c: dict[str, float]
    fan_rpm: int | None
    throttled: bool
    throttle_reason: str
    cores: int
    power_limited: bool = False

    @property
    def freq_percent(self) -> float:
        if not self.freq_current_mhz or not self.freq_max_mhz:
            return 0.0
        return clamp(self.freq_current_mhz / self.freq_max_mhz * 100.0, 0.0, 150.0)

    def as_dict(self) -> dict[str, float | int | str | None]:
        return {
            "percent": round(self.percent, 1),
            "load1": round(self.load1, 2),
            "freq_mhz": round(self.freq_current_mhz or 0),
            "freq_percent": round(self.freq_percent, 1),
            "package_temp_c": self.package_temp_c,
            "throttled": self.throttled,
            "throttle_reason": self.throttle_reason,
            "fan_rpm": self.fan_rpm,
        }


@dataclass
class CpuWatcher:
    """Collecte l'état CPU et détecte un throttling thermique ou une surcharge durable."""

    throttle_temp_c: float = 90.0
    _high_load_since: float | None = None
    _last_percent: float = 0.0

    def sample(self) -> CpuSnapshot:
        percent = psutil.cpu_percent(interval=None)
        percpu = psutil.cpu_percent(interval=None, percpu=True)
        load1, load5, load15 = psutil.getloadavg()

        freq_current = freq_min = freq_max = None
        try:
            freq = psutil.cpu_freq()
            if freq:
                freq_current = freq.current or None
                freq_min = freq.min or None
                freq_max = freq.max or None
        except (OSError, AttributeError, NotImplementedError):
            pass

        package_temp, core_temps, fan_rpm = self._temperatures()
        throttled, reason = self._detect_throttle(percent, freq_current, freq_max, package_temp)

        return CpuSnapshot(
            percent=percent,
            percpu=list(percpu),
            load1=load1,
            load5=load5,
            load15=load15,
            freq_current_mhz=freq_current,
            freq_min_mhz=freq_min,
            freq_max_mhz=freq_max,
            package_temp_c=package_temp,
            core_temps_c=core_temps,
            fan_rpm=fan_rpm,
            throttled=throttled,
            throttle_reason=reason,
            cores=psutil.cpu_count(logical=True) or 0,
        )

    # --- interne ----------------------------------------------------------
    def _temperatures(self) -> tuple[float | None, dict[str, float], int | None]:
        package: float | None = None
        cores: dict[str, float] = {}
        try:
            sensors = psutil.sensors_temperatures() or {}
        except (OSError, AttributeError):
            sensors = {}

        for chip, entries in sensors.items():
            for entry in entries:
                label = entry.label or chip
                current = entry.current
                if current is None:
                    continue
                if chip == "coretemp" and label.startswith("Package"):
                    package = current
                elif chip == "thinkpad" and label.upper() == "CPU":
                    package = package or current
                elif chip == "acpitz" and package is None:
                    package = current
                if chip in {"coretemp", "thinkpad"}:
                    cores.setdefault(label, current)
        if package is None and cores:
            package = max(cores.values())

        fan_rpm: int | None = None
        try:
            fans = psutil.sensors_fans() or {}
            for entries in fans.values():
                for entry in entries:
                    if entry.current:
                        fan_rpm = max(fan_rpm or 0, int(entry.current))
        except (OSError, AttributeError):
            pass
        return package, cores, fan_rpm

    def _detect_throttle(
        self, percent: float, freq_current: float | None, freq_max: float | None, temp: float | None
    ) -> tuple[bool, str]:
        """Détecte un throttling plausible (thermique ou budget de puissance)."""
        if freq_current is None or not freq_max:
            return False, ""

        low_freq = freq_current < freq_max * 0.55
        high_load = percent > 55.0
        hot = temp is not None and temp >= self.throttle_temp_c

        if hot and high_load:
            return True, f"température élevée ({temp:.0f} °C) avec charge {percent:.0f} %"
        if low_freq and high_load and not hot:
            # Fréquence bridée sans température critique : limite de puissance (PL1/PL2)
            # fréquente sur Lunar Lake en usage soutenu.
            return True, f"fréquence limitée ({freq_current:.0f}/{freq_max:.0f} MHz) à charge {percent:.0f} %"
        return False, ""


def rapl_power_limit_uw() -> int | None:
    """Lit la contrainte de puissance CPU moyenne (RAPL), si exposée."""
    return read_int("/sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw")


def uptime_seconds() -> float:
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):
        return 0.0
