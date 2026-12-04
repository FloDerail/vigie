"""Surveillance de l'affichage : écrans connectés, résolutions, session graphique."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..util import read_text, run

DRM_ROOT = Path("/sys/class/drm")
MONITORS_XML = Path.home() / ".config" / "monitors.xml"

#: Sortie texte de `gdbus call … Mutter.DisplayConfig.GetCurrentState`.
CONNECTOR_RE = re.compile(r"\(\('([A-Za-z0-9\-]+)', '([^']*)', '([^']*)'")
MODE_RE = re.compile(r"\('(\d+x\d+@[\d.]+)', (\d+), (\d+), ([\d.]+), [\d.]+, \[[^\]]*\], (\{[^}]*\})")
DISPLAY_NAME_RE = re.compile(r"'display-name': <'([^']+)'>")


@dataclass
class Display:
    connector: str
    status: str
    enabled: bool
    resolution: str
    refresh_hz: float | None
    internal: bool
    label: str = ""

    @property
    def connected(self) -> bool:
        return self.status == "connected"

    @property
    def active(self) -> bool:
        return self.connected and self.enabled

    def as_dict(self) -> dict[str, object]:
        return {
            "connector": self.connector,
            "status": self.status,
            "enabled": self.enabled,
            "resolution": self.resolution,
            "refresh_hz": self.refresh_hz,
            "internal": self.internal,
            "label": self.label,
        }


@dataclass
class DisplaysSnapshot:
    session_type: str
    desktop: str
    displays: list[Display] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def connected_count(self) -> int:
        return sum(1 for display in self.displays if display.connected)

    @property
    def enabled_count(self) -> int:
        return sum(1 for display in self.displays if display.active)

    def as_dict(self) -> dict[str, object]:
        return {
            "session_type": self.session_type,
            "desktop": self.desktop,
            "connected": self.connected_count,
            "enabled": self.enabled_count,
            "displays": [display.as_dict() for display in self.displays],
            "issues": self.issues,
        }


@dataclass
class DisplaysWatcher:
    """Lit l'état des connecteurs DRM et interroge Mutter pour les modes actifs."""

    _refresh_cache: dict[str, float] = field(default_factory=dict)
    _mutter_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    _mutter_checked_at: float = field(default=0.0)
    _mutter_errors_checked: float = 0.0
    _mutter_errors: int = 0

    def detect(self) -> DisplaysSnapshot:
        session_type = os.environ.get("XDG_SESSION_TYPE", "") or self._guess_session()
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "") or "inconnu"

        mutter = self._mutter_state()
        displays: list[Display] = []
        for entry in sorted(DRM_ROOT.glob("card[0-9]*-*")):
            connector = entry.name.split("-", 1)[1]
            status = (read_text(entry / "status", "unknown") or "unknown").lower()
            enabled = (read_text(entry / "enabled", "disabled") or "disabled").lower() == "enabled"
            modes = (read_text(entry / "modes", "") or "").splitlines()
            resolution = modes[0].strip() if modes else ""
            internal = connector.startswith("eDP") or connector.startswith("LVDS") or connector.startswith("DSI")

            active = self._mutter_entry(connector, mutter)
            refresh = active.get("refresh_hz")
            if active.get("resolution"):
                resolution = str(active["resolution"])
                enabled = enabled or bool(active)
            elif enabled and not refresh:
                refresh = self._refresh_from_monitors_xml(connector)

            displays.append(
                Display(
                    connector=connector,
                    status=status,
                    enabled=enabled,
                    resolution=resolution,
                    refresh_hz=refresh,
                    internal=internal,
                    label=str(active.get("label", "")),
                )
            )

        issues = self._check_issues(displays)
        return DisplaysSnapshot(
            session_type=session_type,
            desktop=desktop,
            displays=displays,
            issues=issues,
        )

    # --- Mutter -----------------------------------------------------------
    @staticmethod
    def _mutter_entry(connector: str, mutter: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Retrouve un connecteur, en tenant compte des noms abrégés de Mutter.

        Mutter nomme les sorties « HDMI-1 » là où le noyau expose « HDMI-A-1 ».
        """
        candidates = [connector]
        if connector.startswith("HDMI-A-"):
            candidates.append(connector.replace("HDMI-A-", "HDMI-"))
        if connector.startswith("DP-"):
            candidates.append(connector.replace("DP-", "DP-", 1))
        for candidate in candidates:
            if candidate in mutter:
                return mutter[candidate]
        return {}
    def _mutter_state(self, ttl: float = 20.0) -> dict[str, dict[str, Any]]:
        """Modes actifs par connecteur, via le protocole Wayland de Mutter (lecture seule)."""
        import time

        now = time.monotonic()
        if now - self._mutter_checked_at < ttl:
            return self._mutter_cache

        self._mutter_checked_at = now
        result = run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.gnome.Mutter.DisplayConfig",
                "--object-path",
                "/org/gnome/Mutter/DisplayConfig",
                "--method",
                "org.gnome.Mutter.DisplayConfig.GetCurrentState",
            ],
            timeout=8.0,
        )
        if result.returncode != 0 or not result.stdout:
            self._mutter_cache = {}
            return {}

        self._mutter_cache = self._parse_mutter(result.stdout)
        return self._mutter_cache

    @staticmethod
    def _parse_mutter(output: str) -> dict[str, dict[str, Any]]:
        """Extrait connecteur → (résolution, fréquence, nom commercial) du mode actif."""
        state: dict[str, dict[str, Any]] = {}
        # Chaque moniteur commence par : (('CONNECTEUR', 'VENDEUR', 'PRODUIT', ...
        starts = [(match.start(), match.group(1)) for match in CONNECTOR_RE.finditer(output)]
        for index, (position, connector) in enumerate(starts):
            end = starts[index + 1][0] if index + 1 < len(starts) else len(output)
            block = output[position:end]

            current_mode = None
            for mode in MODE_RE.finditer(block):
                if "is-current': <true>" in mode.group(5):
                    current_mode = mode
            label_match = DISPLAY_NAME_RE.search(block)
            entry: dict[str, Any] = {
                "label": label_match.group(1) if label_match else "",
            }
            if current_mode is not None:
                entry["resolution"] = f"{current_mode.group(2)}x{current_mode.group(3)}"
                try:
                    entry["refresh_hz"] = round(float(current_mode.group(4)), 1)
                except ValueError:
                    entry["refresh_hz"] = None
            state[connector] = entry
        return state

    # --- détails ----------------------------------------------------------
    def _guess_session(self) -> str:
        if os.environ.get("WAYLAND_DISPLAY"):
            return "wayland"
        if os.environ.get("DISPLAY"):
            return "x11"
        return "inconnue"

    def _refresh_from_monitors_xml(self, connector: str) -> float | None:
        """Repli : fréquence lue dans la configuration GNOME lorsque Mutter est absent."""
        if connector in self._refresh_cache:
            return self._refresh_cache[connector]
        if not MONITORS_XML.exists():
            return None
        content = read_text(MONITORS_XML, "") or ""
        for block in re.findall(r"<monitor>.*?</monitor>", content, re.DOTALL):
            if f"<connector>{connector}</connector>" not in block:
                continue
            match = re.search(r"<rate>([\d.]+)</rate>", block)
            if match:
                rate = float(match.group(1))
                self._refresh_cache[connector] = rate
                return rate
        return None

    def _check_issues(self, displays: list[Display]) -> list[str]:
        issues: list[str] = []
        connected = [d for d in displays if d.connected]
        enabled = [d for d in displays if d.active]
        disabled = [d for d in connected if not d.enabled]
        if disabled:
            issues.append(
                "connecteur(s) branché(s) mais désactivé(s) : " + ", ".join(d.connector for d in disabled)
            )
        low_refresh = [d for d in enabled if d.refresh_hz and d.refresh_hz < 50]
        if low_refresh:
            issues.append(
                "fréquence basse : " + ", ".join(f"{d.connector} {d.refresh_hz:.0f} Hz" for d in low_refresh)
            )
        differing = {d.resolution for d in enabled}
        if len(differing) > 1 and len(enabled) > 1:
            issues.append("résolutions hétérogènes (mise à l'échelle par écran, coût GPU)")
        if len(connected) != len(enabled):
            issues.append(f"{len(connected)} écran(s) connecté(s) pour {len(enabled)} actif(s)")
        return issues

    def compositor_errors(self, lookback_minutes: float = 30.0) -> int:
        """Compte les erreurs du compositeur GNOME (Mutter) récentes."""
        import time

        if time.monotonic() - self._mutter_errors_checked < 120:
            return self._mutter_errors
        result = run(
            [
                "journalctl",
                "--user",
                "--no-pager",
                "-o",
                "cat",
                "--since",
                f"-{int(lookback_minutes)} min",
                "--grep",
                "gnome-shell|mutter",
            ],
            timeout=10.0,
        )
        count = 0
        if result.returncode == 0 and result.stdout:
            for line in result.stdout.splitlines():
                lowered = line.lower()
                if "error" in lowered or "assertion" in lowered or "failed" in lowered:
                    count += 1
        self._mutter_errors = count
        self._mutter_errors_checked = time.monotonic()
        return count
