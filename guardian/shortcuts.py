"""Raccourcis clavier GNOME pour la dictée (équivalent de Windows + H).

Les raccourcis sont stockés dans GSettings (`custom-keybindings`) : aucune
extension, aucun privilège, et la désinstallation est un simple `--remove`.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from .util import run

SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
KEY_PATH_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
ENTRY_NAME = "linux-guardian-dictation/"
KEY_PATH = KEY_PATH_BASE + ENTRY_NAME
DEFAULT_BINDING = "<Super>t"
#: Service qui capture réellement les raccourcis dans GNOME.
MEDIA_KEYS_UNIT = "org.gnome.SettingsDaemon.MediaKeys.service"

#: Schémas GNOME où chercher un conflit avant d'accepter une combinaison.
CONFLICT_SCHEMAS: tuple[str, ...] = (
    "org.gnome.desktop.wm.keybindings",
    "org.gnome.shell.keybindings",
    "org.gnome.mutter.keybindings",
    "org.gnome.mutter.wayland.keybindings",
    "org.gnome.settings-daemon.plugins.media-keys",
)

#: Combinaisons proposées : (combinaison, libellé, remarque).
SUGGESTIONS: tuple[tuple[str, str, str], ...] = (
    ("<Super>t", "Super + T", "valeur par défaut"),
    ("<Control><Alt>h", "Ctrl + Alt + H", "comme Windows + H"),
    ("<Super>F9", "Super + F9", "souvent libre"),
    ("<Control><Alt>d", "Ctrl + Alt + D", "mnémonique « dictée »"),
    ("<Control><Alt>space", "Ctrl + Alt + Espace", "accessible au clavier"),
)

#: Alias acceptés à la saisie.
MODIFIERS = {
    "ctrl": "Control",
    "control": "Control",
    "alt": "Alt",
    "shift": "Shift",
    "super": "Super",
    "meta": "Super",
    "win": "Super",
}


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


def validate_binding(text: str) -> tuple[str, str]:
    """Normalise « super+t » ou « ctrl+alt+d » en `<Super>t` / `<Control><Alt>d`.

    Renvoie (combinaison, message d'erreur). Une combinaison doit contenir au
    moins un modificateur : une touche seule n'est jamais acceptée.
    """
    raw = (text or "").strip()
    if not raw:
        return "", "combinaison vide"
    # `<Super>F9` et « Super + F9 » doivent être lus de la même façon.
    normalized = re.sub(r"<([A-Za-z]+)>", r" \1 ", raw).replace("+", " ")
    tokens = [token for token in normalized.split() if token]
    modifiers: list[str] = []
    key = ""
    for token in tokens:
        lowered = token.lower().strip("<>")
        if lowered in MODIFIERS:
            name = MODIFIERS[lowered]
            if name not in modifiers:
                modifiers.append(name)
            continue
        if key:
            return "", "une seule touche finale est autorisée"
        key = token.strip("<>")
    if not key:
        return "", "touche finale manquante (exemple : Super + T)"
    if not modifiers:
        return "", "ajoutez au moins un modificateur (Super, Ctrl, Alt)"
    if len(key) > 1 and key.upper() not in {
        "SPACE", "TAB", "RETURN", "ESCAPE", "BACKSPACE", "INSERT", "DELETE",
        "HOME", "END", "PAGEUP", "PAGEDOWN", "UP", "DOWN", "LEFT", "RIGHT",
        *[f"F{index}" for index in range(1, 13)],
    }:
        return "", f"touche inconnue : {key}"
    if len(key) == 1:
        key = key.lower()
    elif key.upper() == "SPACE":
        key = "space"
    else:
        key = key.upper()
    return "".join(f"<{name}>" for name in modifiers) + key, ""


def conflicts(binding: str) -> list[str]:
    """Combinaisons déjà utilisées par GNOME pour cette touche.

    `gsettings list-recursively` renvoie « schéma clé valeur » : on compare la
    valeur combinaison par combinaison, pour que `<Super>t` ne soit pas confondu
    avec `<Super>Tab`.
    """
    wanted = binding.strip().lower()
    found: list[str] = []
    for schema in CONFLICT_SCHEMAS:
        result = run(["gsettings", "list-recursively", schema], timeout=8)
        if result.returncode != 0:
            continue
        for line in (result.stdout or "").splitlines():
            parts = line.split(" ", 2)
            if len(parts) != 3:
                continue
            key, value = parts[1], parts[2].strip()
            tokens = {
                token.strip().strip("'\"")
                for token in value.strip("[]").split(",")
            }
            if wanted in {token.lower() for token in tokens}:
                label = f"{schema.split('.')[-1]}:{key}"
                if label not in found:
                    found.append(label)
    return found


def reload_media_keys() -> tuple[bool, str]:
    """Redémarre gsd-media-keys : il relit les raccourcis et reprend les touches.

    Sans cela, GNOME garde l'ancienne capture et la nouvelle combinaison reste
    muette jusqu'à la prochaine session.
    """
    result = run(["systemctl", "--user", "restart", MEDIA_KEYS_UNIT], timeout=25)
    if result.returncode == 0:
        return True, "raccourcis GNOME rechargés"
    fallback = run(["killall", "gsd-media-keys"], timeout=10)
    if fallback.returncode == 0:
        return True, "raccourcis GNOME rechargés (repli)"
    return False, "impossible de recharger les raccourcis GNOME"


def grab_status(wait_seconds: float = 2.5) -> tuple[bool, str]:
    """La touche est-elle réellement capturée ? (journal de gsd-media-keys)"""
    mark = time.strftime("%Y-%m-%d %H:%M:%S")
    time.sleep(wait_seconds)
    result = run(
        ["journalctl", "--user", "-u", MEDIA_KEYS_UNIT, "--since", mark, "--no-pager"], timeout=20
    )
    text = result.stdout or ""
    if "Failed to grab accelerator" in text and "custom:" in text and ENTRY_NAME in text:
        return False, "la combinaison est déjà prise par une autre application"
    if result.returncode != 0:
        return True, "état de capture non vérifiable (journal indisponible)"
    return True, "combinaison capturée par le système"


def apply_binding(binding: str, extra: str = "--type --notify") -> tuple[bool, str]:
    """Installe la combinaison, recharge GNOME puis vérifie la capture réelle."""
    cleaned, error = validate_binding(binding)
    if error:
        return False, error
    taken = conflicts(cleaned)
    if taken:
        return False, f"{cleaned} est déjà utilisé par : {', '.join(taken[:3])}"
    ok, detail = install(binding=cleaned, extra=extra)
    if not ok:
        return False, detail
    reload_ok, reload_detail = reload_media_keys()
    grabbed, grab_detail = grab_status()
    if not grabbed:
        return False, f"{cleaned} enregistré mais {grab_detail}"
    suffix = "" if reload_ok else f" ({reload_detail})"
    return True, f"{cleaned} actif — {grab_detail}{suffix}"


def diagnose() -> list[str]:
    """Diagnostic lisible du raccourci (installation, capture, commande, cible)."""
    current = state()
    lines: list[str] = []
    lines.append(f"Entrée GNOME   : {'présente' if current.installed else 'absente'}")
    if current.installed:
        lines.append(f"Combinaison    : {current.binding or '(vide)'}")
        lines.append(f"Commande       : {current.command or '(vide)'}")
        grabbed, detail = grab_status(wait_seconds=0.0)
        lines.append(f"Capture        : {detail}")
        taken = conflicts(current.binding) if current.binding else []
        if taken:
            lines.append(f"Conflit GNOME  : {', '.join(taken[:3])}")
    else:
        lines.append("Installation   : linux-guardian shortcut --set \"Super + T\"")

    from .dictation import detect_capture, detect_engines, venv_python

    engines = detect_engines(venv_python() or "")
    lines.append(f"Micro          : {detect_capture() or 'aucun'}")
    lines.append(f"Moteur         : {', '.join(engine.name for engine in engines) or 'aucun'}")
    lines.append("Commande test  : linux-guardian dictate --notify   (écrit le texte dans ce terminal)")
    return lines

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
