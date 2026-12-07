"""Chemins de l'application, conformes à la XDG Base Directory Specification."""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "vigie"


def _xdg(env_var: str, default: str) -> Path:
    value = os.environ.get(env_var, "").strip()
    base = Path(value) if value else Path.home() / default
    return base / APP_DIR_NAME


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config")


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share")


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state")


def cache_dir() -> Path:
    return _xdg("XDG_CACHE_HOME", ".cache")


def config_path() -> Path:
    return config_dir() / "config.toml"


def default_config_path() -> Path:
    """Configuration de référence livrée avec le projet."""
    return Path(__file__).resolve().parent.parent / "config" / "default.toml"


def db_path() -> Path:
    return data_dir() / "vigie.db"


def log_dir() -> Path:
    return state_dir() / "logs"


def report_dir() -> Path:
    return data_dir() / "reports"


def tmp_dir() -> Path:
    return data_dir() / "tmp"


def state_file() -> Path:
    return state_dir() / "state.json"


def corrections_flag() -> Path:
    """Si ce fichier existe, toutes les corrections automatiques sont désactivées."""
    return state_dir() / "CORRECTIONS_DISABLED"


def notifications_flag() -> Path:
    """Si ce fichier existe, les notifications de bureau sont coupées."""
    return state_dir() / "NOTIFICATIONS_DISABLED"


def ensure_dirs() -> None:
    for directory in (config_dir(), data_dir(), state_dir(), log_dir(), report_dir(), tmp_dir()):
        directory.mkdir(parents=True, exist_ok=True)
