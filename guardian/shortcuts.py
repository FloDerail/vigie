"""Raccourcis clavier GNOME pour la dictée (équivalent de Windows + H).

Les raccourcis sont stockés dans GSettings (`custom-keybindings`) : aucune
extension, aucun privilège, et la désinstallation est un simple `--remove`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .util import run

SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
KEY_PATH_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
ENTRY_NAME = "linux-guardian-dictation/"
KEY_PATH = KEY_PATH_BASE + ENTRY_NAME
DEFAULT_BINDING = "<Super>t"


@dataclass
class ShortcutState:
    installed: bool
    binding: str = ""
    command: str = ""
    name: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "installed": self.installed,
            "binding": self.binding,
            "command": self.command,
            "name": self.name,
        }


def _launcher() -> Path:
    """Lanceur CLI du projet, indépendamment du PATH de la session."""
    return Path(__file__).resolve().parent.parent / "bin" / "linux-guardian"


def dictation_command(extra: str = "--type --notify") -> str:
    return f"{_launcher()} dictate {extra}".strip()


def _custom_list() -> list[str]:
    result = run(["gsettings", "get", SCHEMA, "custom-keybindings"], timeout=6)
    if result.returncode != 0:
        return []
    raw = (result.stdout or "").strip()
    if not raw or raw in ("@as []", "[]"):
        return []
    # Format GVariant : ['/chemin/a/', '/chemin/b/']
    items = []
    for chunk in raw.strip("[]").split(","):
        cleaned = chunk.strip().strip("'\"")
        if cleaned:
            items.append(cleaned)
    return items


def _gset(key: str, value: str) -> tuple[bool, str]:
    result = run(["gsettings", "set", f"{SCHEMA}.custom-keybinding:{KEY_PATH}", key, value], timeout=6)
    return result.returncode == 0, (result.stderr or "").strip()[:200]


def state() -> ShortcutState:
    installed = KEY_PATH in _custom_list()
    binding = run(["gsettings", "get", f"{SCHEMA}.custom-keybinding:{KEY_PATH}", "binding"], timeout=6)
    command = run(["gsettings", "get", f"{SCHEMA}.custom-keybinding:{KEY_PATH}", "command"], timeout=6)
    name = run(["gsettings", "get", f"{SCHEMA}.custom-keybinding:{KEY_PATH}", "name"], timeout=6)
    return ShortcutState(
        installed=installed,
        binding=(binding.stdout or "").strip().strip("'\""),
        command=(command.stdout or "").strip().strip("'\""),
        name=(name.stdout or "").strip().strip("'\""),
    )


def install(binding: str = DEFAULT_BINDING, extra: str = "--type --notify") -> tuple[bool, str]:
    """Enregistre le raccourci de dictée (Super+T par défaut)."""
    if run(["gsettings", "get", SCHEMA, "custom-keybindings"], timeout=6).returncode != 0:
        return False, "GSettings GNOME indisponible dans cette session"

    for key, value in (
        ("name", "Linux Guardian : dictée vocale"),
        ("command", dictation_command(extra)),
        ("binding", binding),
    ):
        ok, error = _gset(key, value)
        if not ok:
            return False, f"écriture refusée pour {key} : {error}"

    current = _custom_list()
    if KEY_PATH not in current:
        current.append(KEY_PATH)
        variant = "[" + ", ".join(f"'{item}'" for item in current) + "]"
        result = run(["gsettings", "set", SCHEMA, "custom-keybindings", variant], timeout=6)
        if result.returncode != 0:
            return False, (result.stderr or "").strip()[:200] or "enregistrement impossible"
    return True, f"raccourci {binding} enregistré ({dictation_command(extra)})"


def remove() -> tuple[bool, str]:
    """Retire le raccourci de Linux Guardian, sans toucher aux autres."""
    current = _custom_list()
    if KEY_PATH not in current:
        return True, "raccourci absent"
    remaining = [item for item in current if item != KEY_PATH]
    variant = "[" + ", ".join(f"'{item}'" for item in remaining) + "]"
    result = run(["gsettings", "set", SCHEMA, "custom-keybindings", variant], timeout=6)
    if result.returncode != 0:
        return False, (result.stderr or "").strip()[:200] or "suppression impossible"
    return True, "raccourci retiré"
