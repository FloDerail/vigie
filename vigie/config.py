"""Chargement et validation de la configuration (TOML, sans dépendance externe)."""

from __future__ import annotations

import copy
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths

#: Configuration de secours, utilisée si le fichier livré est absent.
FALLBACK: dict[str, Any] = {
    "general": {
        "interval_seconds": 5,
        "fast_interval_seconds": 2,
        "sample_interval_seconds": 30,
        "retention_days": 14,
        "language": "fr",
    },
    "protection": {
        "auto_corrections": True,
        "dry_run": False,
        "notifications": True,
        "notification_cooldown_seconds": 600,
    },
    "thresholds": {
        "memory": {
            "warn_percent": 85,
            "critical_percent": 93,
            "available_warn_mb": 1500,
            "available_critical_mb": 700,
            "pressure_warn": 10.0,
            "pressure_critical": 30.0,
        },
        "swap": {
            "warn_percent": 60,
            "critical_percent": 85,
            "io_warn_kbs": 4096,
            "io_critical_kbs": 16384,
        },
        "cpu": {"warn_percent": 85, "critical_percent": 95, "sustained_seconds": 120, "throttle_temp_c": 90},
        "freeze": {
            "swap_percent": 70,
            "memory_pressure_some": 25,
            "memory_full_avg10": 5,
            "io_pressure_some": 40,
            "available_percent": 8,
            "min_signals": 3,
        },
        "gpu": {"error_warn": 1, "error_critical": 5},
        "disk": {
            "free_warn_percent": 12,
            "free_critical_percent": 5,
            "io_pressure_warn": 20.0,
            "io_pressure_critical": 50.0,
        },
        "process": {
            "rss_warn_mb": 1500,
            "rss_critical_mb": 3000,
            "leak_slope_mb_per_min": 40.0,
            "leak_min_window_minutes": 10,
            "uninterruptible_warn_seconds": 30,
        },
    },
    "display": {"expected_screens": 3},
    "watchlist": {
        "apps": {
            "Opera": ["opera", "com.opera.Opera"],
            "Firefox": ["firefox", "org.mozilla.firefox"],
            "Claude Desktop": ["claude-desktop", "claude_desktop", "com.anthropic.Claude"],
            "Drift": ["drift", "org.cutwire.Drift"],
            "GNOME Shell": ["gnome-shell"],
            "Nautilus": ["nautilus"],
            "Code": ["code", "com.visualstudio.code"],
        }
    },
    "recovery": {
        "never_auto_restart": ["Drift", "GNOME Shell"],
        "require_confirmation": ["Opera", "Firefox", "Claude Desktop", "Code"],
        "purge_own_temp": True,
        "rotate_own_logs": True,
        "prune_own_database": True,
        "maintenance_interval_seconds": 1800,
    },
    "ai": {
        "enabled": True,
        "provider": "auto",
        "hours": 6,
        "timeout_seconds": 180,
        "max_output_chars": 8000,
        "speak": False,
        "local_model": "llama3.2",
    },
    "dictation": {
        "silence_seconds": 1.2,
        "start_timeout_seconds": 8,
        "max_seconds": 0,
        "silence_threshold": 0,
        "whisper_model": "~/.local/share/vigie/models/ggml-fr-base.bin",
        "vosk_model": "~/.local/share/vigie/models/vosk-model-small-fr-0.22",
        "python": "",
        "openai_whisper_model": "base",
        "then_ask": False,
        "speak_transcript": True,
        "spoken_punctuation": True,
        "type_into_field": True,
        "notify": True,
        "punctuate": True,
        "keyboard_injection": True,
        "bubble": True,
        "bubble_anchor": "bas",
    },
    "blackbox": {
        "enabled": True,
        "interval_seconds": 5,
        "max_megabytes": 8,
        "gap_seconds": 90,
    },
    "voice": {
        "enabled": False,
        "min_severity": "critical",
        "language": "fr",
        "rate": 0,
        "volume": -10,
        "cooldown_seconds": 120,
        "max_per_hour": 6,
    },
    "diagnostics": {
        "journal_lookback_minutes": 30,
        "journal_max_lines": 3000,
        "detect_previous_crash": True,
        "anonymize_reports": True,
    },
    "dashboard": {"refresh_seconds": 2, "sparkline_points": 120},
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


@dataclass
class Config:
    """Configuration effective de Vigie."""

    data: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(FALLBACK))
    path: Path | None = None
    warnings: list[str] = field(default_factory=list)

    # --- accès typé -------------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def interval(self) -> int:
        fast = int(self.get("general.fast_interval_seconds", 2))
        normal = int(self.get("general.interval_seconds", 5))
        return max(1, min(normal, max(1, fast)))

    @property
    def normal_interval(self) -> float:
        return max(1.0, float(self.get("general.interval_seconds", 5)))

    @property
    def fast_interval(self) -> float:
        return max(0.5, float(self.get("general.fast_interval_seconds", 2)))

    @property
    def sample_interval(self) -> float:
        return max(5.0, float(self.get("general.sample_interval_seconds", 30)))

    @property
    def retention_days(self) -> int:
        return max(1, int(self.get("general.retention_days", 14)))

    @property
    def watchlist(self) -> dict[str, list[str]]:
        apps = self.get("watchlist.apps", {})
        if not isinstance(apps, dict):
            return {}
        cleaned: dict[str, list[str]] = {}
        for label, patterns in apps.items():
            if isinstance(patterns, str):
                patterns = [patterns]
            if isinstance(patterns, list):
                cleaned[str(label)] = [str(p) for p in patterns]
        return cleaned

    @property
    def corrections_allowed(self) -> bool:
        """Corrections autorisées : config + absence du fichier de coupure d'urgence."""
        return bool(self.get("protection.auto_corrections", True)) and not paths.corrections_flag().exists()

    @property
    def dry_run(self) -> bool:
        return bool(self.get("protection.dry_run", False))

    def threshold(self, group: str, key: str, default: float) -> float:
        value = self.get(f"thresholds.{group}.{key}", default)
        try:
            return float(value)
        except (TypeError, ValueError):
            self.warnings.append(f"Valeur invalide pour thresholds.{group}.{key} : {value!r}")
            return float(default)

    def save(self, path: Path | None = None) -> Path:
        """Écrit la configuration (format TOML simplifié, voir _dump_toml)."""
        target = path or self.path or paths.config_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_dump_toml(self.data), encoding="utf-8")
        return target

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value


def _dump_toml(data: dict[str, Any], prefix: tuple[str, ...] = ()) -> str:
    """Sérialisation TOML minimale (scalaires, listes, tables imbriquées)."""
    lines: list[str] = []
    scalars: dict[str, Any] = {}
    tables: dict[str, dict[str, Any]] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            tables[key] = value
        else:
            scalars[key] = value
    for key, value in scalars.items():
        lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
    for key, value in tables.items():
        lines.append("")
        lines.append(f"[{'.'.join(prefix + (key,))}]")
        lines.append(_dump_toml(value, prefix + (key,)).lstrip("\n"))
    return "\n".join(lines) + "\n"


def _toml_key(key: str) -> str:
    if key and all(c.isalnum() or c in "-_" for c in key):
        return key
    return '"' + key.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return '"' + str(value) + '"'


def load_config(path: Path | None = None) -> Config:
    """Charge la configuration utilisateur, fusionnée avec les valeurs par défaut."""
    config = Config()
    warnings: list[str] = []

    reference = paths.default_config_path()
    for candidate, label in ((reference, "référence"), (path or paths.config_path(), "utilisateur")):
        if not candidate or not candidate.exists():
            continue
        try:
            with candidate.open("rb") as handle:
                loaded = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            warnings.append(f"Configuration {label} illisible ({candidate}) : {exc}")
            continue
        config.data = _deep_merge(config.data, loaded)
        if label == "utilisateur":
            config.path = candidate

    config.warnings = warnings
    if config.path is None:
        default_user = path or paths.config_path()
        if default_user.exists():
            config.path = default_user
    _validate(config)
    return config


def _validate(config: Config) -> None:
    for key in ("interval_seconds", "fast_interval_seconds", "sample_interval_seconds"):
        value = config.get(f"general.{key}")
        if not isinstance(value, (int, float)) or value <= 0:
            config.warnings.append(f"general.{key} invalide ({value!r}) ; valeur par défaut utilisée")
            config.set(f"general.{key}", FALLBACK["general"][key])
    for group in ("memory", "swap", "cpu", "disk", "process"):
        low = config.threshold(group, "warn_percent", 85)
        high = config.threshold(group, "critical_percent", 95)
        if high < low:
            config.warnings.append(f"thresholds.{group} : critical_percent < warn_percent, valeurs inversées")
            config.set(f"thresholds.{group}.warn_percent", high)
            config.set(f"thresholds.{group}.critical_percent", low)
    if not config.watchlist:
        config.warnings.append("watchlist.apps vide : aucune application prioritaire suivie")
