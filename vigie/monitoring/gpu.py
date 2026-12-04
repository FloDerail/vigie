"""Diagnostic de la carte graphique Intel (pilote xe / Mesa)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from ..util import read_int, read_text, run, which

DRM_ROOT = Path("/sys/class/drm")

#: Motifs d'erreurs réellement significatives pour le pilote Intel xe.
ERROR_PATTERNS = (
    "GPU HANG",
    "GPU reset",
    "GuC",
    "*ERROR*",
    "DSB",
    "atomic update failure",
    "flip_done timed out",
    "fence fallback timer expired",
    "xe 0000:00:02.0: [drm] *ERROR*",
    "Resetting",
    "hangcheck",
)


@dataclass
class GpuSnapshot:
    model: str
    pci_id: str
    driver: str
    mesa_version: str
    cur_freq_mhz: int | None
    act_freq_mhz: int | None
    max_freq_mhz: int | None
    min_freq_mhz: int | None
    idle: bool | None
    temperature_c: float | None
    error_count: int
    recent_errors: list[str]
    resets: int
    available: bool
    notes: list[str] = field(default_factory=list)

    @property
    def freq_percent(self) -> float:
        if not self.cur_freq_mhz or not self.max_freq_mhz:
            return 0.0
        return min(150.0, self.cur_freq_mhz / self.max_freq_mhz * 100.0)

    def as_dict(self) -> dict[str, object]:
        return {
            "model": self.model,
            "driver": self.driver,
            "mesa_version": self.mesa_version,
            "cur_freq_mhz": self.cur_freq_mhz,
            "max_freq_mhz": self.max_freq_mhz,
            "temperature_c": self.temperature_c,
            "error_count": self.error_count,
            "resets": self.resets,
            "recent_errors": self.recent_errors[:5],
        }


@dataclass
class GpuWatcher:
    """Lit les informations GPU dans sysfs et les erreurs du pilote dans le journal."""

    journal_lookback_minutes: float = 30.0
    error_ttl_seconds: float = 60.0
    _card: Path | None = None
    _mesa_version: str = ""
    _errors_checked_at: float = 0.0
    _error_count: int = 0
    _resets: int = 0
    _recent: list[str] = field(default_factory=list)
    _notes: list[str] = field(default_factory=list)

    # --- découverte -------------------------------------------------------
    def card_path(self) -> Path | None:
        if self._card is not None and self._card.exists():
            return self._card
        for entry in sorted(DRM_ROOT.glob("card[0-9]*")):
            device = entry / "device"
            if not device.exists():
                continue
            driver = (device / "driver").resolve().name if (device / "driver").exists() else ""
            if driver in {"xe", "i915"}:
                self._card = device
                return device
        return None

    def detect(self) -> GpuSnapshot:
        device = self.card_path()
        if device is None:
            return GpuSnapshot(
                model="aucun GPU Intel détecté",
                pci_id="",
                driver="",
                mesa_version=self.mesa(),
                cur_freq_mhz=None,
                act_freq_mhz=None,
                max_freq_mhz=None,
                min_freq_mhz=None,
                idle=None,
                temperature_c=None,
                error_count=0,
                recent_errors=[],
                resets=0,
                available=False,
                notes=["Pilote xe/i915 absent : surveillance GPU limitée"],
            )

        driver = (device / "driver").resolve().name if (device / "driver").exists() else "inconnu"
        vendor = read_text(device / "vendor", "") or ""
        dev_id = read_text(device / "device", "") or ""
        model = self._model_name(driver, dev_id)

        freq_dir = self._pick_freq_dir(device)
        cur = act = max_f = min_f = None
        idle = None
        if freq_dir is not None:
            cur = read_int(freq_dir / "cur_freq")
            act = read_int(freq_dir / "act_freq")
            max_f = read_int(freq_dir / "max_freq")
            min_f = read_int(freq_dir / "min_freq")
            idle_raw = read_text(freq_dir.parent / "gtidle")
            if idle_raw is not None:
                idle = idle_raw.lower().startswith("idle")
        else:
            self._note("fréquences GPU non exposées par le pilote (limitation du noyau)")

        temperature = self._temperature()
        errors, resets = self._scan_errors()

        return GpuSnapshot(
            model=model,
            pci_id=f"{vendor}:{dev_id}",
            driver=driver,
            mesa_version=self.mesa(),
            cur_freq_mhz=cur,
            act_freq_mhz=act,
            max_freq_mhz=max_f,
            min_freq_mhz=min_f,
            idle=idle,
            temperature_c=temperature,
            error_count=errors,
            recent_errors=list(self._recent),
            resets=resets,
            available=True,
            notes=list(self._notes),
        )

    # --- détails ----------------------------------------------------------
    def _pick_freq_dir(self, device: Path) -> Path | None:
        """Choisit le domaine GT le plus rapide exposé par le pilote xe."""
        candidates = sorted(device.glob("tile*/gt*/freq0"))
        best: Path | None = None
        best_max = -1
        for candidate in candidates:
            max_freq = read_int(candidate / "max_freq") or 0
            if max_freq > best_max:
                best, best_max = candidate, max_freq
        return best

    def _model_name(self, driver: str, dev_id: str) -> str:
        if driver == "xe" and dev_id.lower() in {"64a0", "0x64a0"}:
            return "Intel Arc 130V (Xe2, Lunar Lake)"
        name_file = Path("/sys/class/drm") / "card1" / "device" / "uevent"
        content = read_text(name_file, "") or ""
        for line in content.splitlines():
            if line.startswith("DRIVER="):
                continue
        if driver == "xe":
            return f"Intel Graphics (xe, {dev_id})"
        return f"Intel Graphics ({driver}, {dev_id})"

    def mesa(self) -> str:
        if self._mesa_version:
            return self._mesa_version
        version = ""
        if which("glxinfo"):
            result = run(["glxinfo", "-B"], timeout=6.0)
            for line in (result.stdout or "").splitlines():
                if line.strip().lower().startswith("version:"):
                    version = line.split(":", 1)[1].strip()
                    break
                if "Mesa" in line and "OpenGL core profile version string" in line:
                    version = line.split(":", 1)[1].strip()
                    break
        if not version:
            dpkg = run(["dpkg-query", "-W", "-f=${Version}", "libgl1-mesa-dri"], timeout=5.0)
            if dpkg.returncode == 0 and dpkg.stdout.strip():
                version = f"paquet libgl1-mesa-dri {dpkg.stdout.strip()}"
        self._mesa_version = version or "inconnue"
        return self._mesa_version

    def _temperature(self) -> float | None:
        try:
            import psutil

            for chip, entries in (psutil.sensors_temperatures() or {}).items():
                if chip in {"thinkpad", "coretemp"}:
                    for entry in entries:
                        if (entry.label or "").upper() == "GPU":
                            return entry.current
        except (OSError, AttributeError):
            pass
        return None

    def _scan_errors(self) -> tuple[int, int]:
        """Compte les erreurs du pilote graphique récentes (mis en cache)."""
        now = time.monotonic()
        if now - self._errors_checked_at < self.error_ttl_seconds:
            return self._error_count, self._resets

        since = f"-{int(self.journal_lookback_minutes)} min"
        result = run(
            ["journalctl", "-k", "--no-pager", "-o", "short-iso", "--since", since],
            timeout=10.0,
        )
        count = 0
        resets = 0
        recent: list[str] = []
        if result.returncode == 0 and result.stdout:
            for line in result.stdout.splitlines():
                lowered = line.lower()
                if not ("xe " in lowered or "i915" in lowered or "drm" in lowered):
                    continue
                if any(pattern.lower() in lowered for pattern in ERROR_PATTERNS):
                    count += 1
                    if "reset" in lowered or "hang" in lowered:
                        resets += 1
                    recent.append(line.strip()[:300])
        self._error_count = count
        self._resets = resets
        self._recent = recent[-10:]
        self._errors_checked_at = now
        return count, resets

    def _note(self, message: str) -> None:
        if message not in self._notes:
            self._notes.append(message)
