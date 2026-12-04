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
#: Cible systemd associée : c'est la **seule** manière autorisée de le recharger
#: (`RefuseManualStart=true` sur l'unité ; `PartOf=` sur la cible).
MEDIA_KEYS_TARGET = "org.gnome.SettingsDaemon.MediaKeys.target"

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


def media_keys_active() -> bool:
    """Le service de raccourcis GNOME tourne-t-il ?"""
    result = run(["systemctl", "--user", "is-active", MEDIA_KEYS_UNIT], timeout=10)
    return (result.stdout or "").strip() == "active"


def reload_media_keys() -> tuple[bool, str]:
    """Recharge les raccourcis GNOME par la cible systemd, seule voie autorisée.

    L'unité porte `RefuseManualStart=true` : `systemctl restart …service` est
    refusé (« may be requested by dependency only »). Il faut passer par
    `…MediaKeys.target`. Tuer le processus est proscrit : `Restart=on-failure`
    ne relance pas un arrêt propre, et **tous** les raccourcis de la session
    (volume, luminosité, captures) cesseraient alors de fonctionner.
    """
    result = run(["systemctl", "--user", "restart", MEDIA_KEYS_TARGET], timeout=30)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:160]
        return False, f"rechargement impossible : {detail or 'code ' + str(result.returncode)}"
    for _attempt in range(12):
        if media_keys_active():
            return True, "raccourcis GNOME rechargés"
        time.sleep(0.25)
    return False, f"service de raccourcis arrêté : systemctl --user restart {MEDIA_KEYS_TARGET}"


def grab_status(mark: str = "", wait_seconds: float = 2.0) -> tuple[bool, str]:
    """La touche a-t-elle été capturée au dernier démarrage du service ?

    Le message d'échec est écrit au démarrage de `gsd-media-keys` : la marque
    temporelle doit donc être prise **avant** le rechargement, sinon on conclut à
    tort à une réussite.
    """
    if not media_keys_active():
        return False, "service de raccourcis GNOME arrêté (aucune touche globale active)"
    if wait_seconds > 0:
        time.sleep(wait_seconds)
    since = mark or time.strftime("%Y-%m-%d %H:%M:%S")
    result = run(
        ["journalctl", "--user", "-u", MEDIA_KEYS_UNIT, "--since", since, "--no-pager"], timeout=20
    )
    if result.returncode != 0:
        return True, "état de capture non vérifiable (journal indisponible)"
    text = result.stdout or ""
    failing = [line for line in text.splitlines() if "Failed to grab accelerator" in line and ENTRY_NAME in line]
    if failing:
        # Un échec peut aussi signaler une touche gardée par une application :
        # sans indice plus précis, on reste factuel.
        return False, "la combinaison est déjà prise par une autre application"
    return True, "combinaison capturée par le système"


def last_grab_message(lines: int = 400) -> str:
    """Résultat de capture du **dernier** démarrage du service (diagnostic).

    Les échecs anciens (autre combinaison, autre session) ne doivent pas être
    présentés comme l'état actuel : on repart du dernier « Started ».
    """
    result = run(
        ["journalctl", "--user", "-u", MEDIA_KEYS_UNIT, "-n", str(lines), "--no-pager"], timeout=20
    )
    entries = (result.stdout or "").splitlines()
    starts = [
        index for index, line in enumerate(entries) if "Started org.gnome.SettingsDaemon.MediaKeys.service" in line
    ]
    window = entries[starts[-1]:] if starts else entries
    failing = [line for line in window if ENTRY_NAME in line and "Failed to grab accelerator" in line]
    if failing:
        return "échec de capture au dernier démarrage (combinaison déjà prise)"
    return "aucun échec au dernier démarrage — touche capturée"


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
    mark = time.strftime("%Y-%m-%d %H:%M:%S")
    reload_ok, reload_detail = reload_media_keys()
    if not reload_ok:
        return False, f"{cleaned} enregistré, mais {reload_detail}"
    grabbed, grab_detail = grab_status(mark=mark)
    if not grabbed:
        return False, f"{cleaned} enregistré mais {grab_detail}"
    return True, f"{cleaned} actif — {grab_detail}"


def probe(binding: str) -> tuple[bool, str]:
    """Installe la combinaison puis vérifie qu'elle est réellement capturée."""
    return apply_binding(binding)


def pick_available(limit: int = 4) -> tuple[str, str]:
    """Première combinaison proposée qui est **réellement** capturable.

    Un conflit GSettings ne dit pas tout : une application peut garder une touche
    sans qu'elle apparaisse dans les schémas (`<Super>t` sur certains systèmes).
    Seule une installation suivie d'une relecture du journal tranche.
    """
    attempts: list[str] = []
    last = "aucune combinaison testable"
    for binding, label, _note in SUGGESTIONS[:limit]:
        taken = conflicts(binding)
        if taken:
            last = f"{label} déjà utilisé par {taken[0]}"
            continue
        ok, detail = apply_binding(binding)
        if ok:
            return binding, f"{label} — {detail}"
        attempts.append(label)
        last = f"{label} : {detail}"
    return "", last + (f" (essayées : {', '.join(attempts)})" if attempts else "")


def diagnose() -> list[str]:
    """Diagnostic lisible du raccourci (installation, capture, commande, cible)."""
    current = state()
    lines: list[str] = []
    lines.append(f"Entrée GNOME   : {'présente' if current.installed else 'absente'}")
    lines.append(f"Service touches: {'actif' if media_keys_active() else 'ARRÊTÉ — systemctl --user restart ' + MEDIA_KEYS_TARGET}")
    if current.installed:
        lines.append(f"Combinaison    : {current.binding or '(vide)'}")
        lines.append(f"Commande       : {current.command or '(vide)'}")
        lines.append(f"Capture        : {last_grab_message()}")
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
