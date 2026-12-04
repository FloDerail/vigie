"""Insertion de texte dans le champ actif, via AT-SPI (accessibilité GNOME).

Sous Wayland, aucune application ne peut simuler des frappes clavier sans
privilège particulier. En revanche, l'interface d'accessibilité AT-SPI permet
d'**insérer du texte dans le champ qui a réellement le focus**, ce qui donne une
saisie vocale utilisable partout (GTK, navigateurs, éditeurs…).

Garde-fous :

* on n'écrit que dans la **fenêtre active**, jamais « ailleurs » ;
* on n'écrit que si un champ éditable y a le focus ;
* on refuse d'écrire dans Linux Guardian lui-même ;
* en cas de doute, on n'écrit rien et on le signale (le texte reste disponible
  dans le presse-papiers de la fenêtre de secours).
"""

from __future__ import annotations

import time
from typing import Iterator

import os
from dataclasses import dataclass

import gi

gi.require_version("Atspi", "2.0")

from gi.repository import Atspi  # noqa: E402


@dataclass
class TypingTarget:
    """Champ de saisie visé."""

    found: bool
    application: str = ""
    window: str = ""
    role: str = ""
    detail: str = ""

    @property
    def label(self) -> str:
        if not self.found:
            return self.detail or "aucun champ actif"
        return f"{self.application} — {self.role}"


def accessibility_active() -> bool:
    """L'accessibilité est-elle activée dans GNOME ?"""
    try:
        from .util import run

        result = run(
            ["gsettings", "get", "org.gnome.desktop.interface", "toolkit-accessibility"], timeout=5
        )
        return result.returncode == 0 and "true" in (result.stdout or "").lower()
    except Exception:  # noqa: BLE001
        return False


def _state(node: Atspi.Accessible) -> Atspi.StateSet | None:
    try:
        return node.get_state_set()
    except Exception:  # noqa: BLE001
        return None


def _has_state(node: Atspi.Accessible, state: Atspi.StateType) -> bool:
    states = _state(node)
    try:
        return bool(states and states.contains(state))
    except Exception:  # noqa: BLE001
        return False


def _iter_nodes(
    root: Atspi.Accessible, max_nodes: int = 40000, budget_seconds: float = 4.0
) -> Iterator[Atspi.Accessible]:
    """Parcours profondeur d'abord, avec budget de temps et de nœuds.

    Les arbres riches (Firefox expose plus de 2 000 champs éditables) dépassaient
    l'ancienne limite de 4 000 nœuds avant d'atteindre le champ focalisé : on
    visite donc les nœuds un par un, sans tout matérialiser, en s'arrêtant au
    premier trouvé côté appelant.
    """
    deadline = time.monotonic() + budget_seconds
    stack: list[Atspi.Accessible] = [root]
    visited = 0
    while stack:
        if visited >= max_nodes or time.monotonic() > deadline:
            return
        node = stack.pop()
        visited += 1
        yield node
        try:
            count = node.get_child_count()
        except Exception:  # noqa: BLE001
            continue
        children: list[Atspi.Accessible] = []
        for index in range(count - 1, -1, -1):  # ordre visuel : premier enfant d'abord
            try:
                child = node.get_child_at_index(index)
            except Exception:  # noqa: BLE001
                continue
            if child is not None:
                children.append(child)
        stack.extend(children)


def _walk(node: Atspi.Accessible, depth: int = 0, limit: int = 4000) -> list[Atspi.Accessible]:
    collected: list[Atspi.Accessible] = []
    if depth > 30 or len(collected) > limit:
        return collected
    try:
        count = node.get_child_count()
    except Exception:  # noqa: BLE001
        return collected
    for index in range(count):
        try:
            child = node.get_child_at_index(index)
        except Exception:  # noqa: BLE001
            continue
        if child is None:
            continue
        collected.append(child)
        if len(collected) >= limit:
            break
        collected.extend(_walk(child, depth + 1, limit))
    return collected


def _active_frame() -> tuple[Atspi.Accessible | None, str, str]:
    """Fenêtre active du bureau, avec le nom de l'application."""
    desktop = Atspi.get_desktop(0)
    for index in range(desktop.get_child_count()):
        try:
            application = desktop.get_child_at_index(index)
        except Exception:  # noqa: BLE001
            continue
        if application is None:
            continue
        try:
            app_name = application.get_name() or ""
        except Exception:  # noqa: BLE001
            app_name = ""
        for child_index in range(application.get_child_count()):
            try:
                frame = application.get_child_at_index(child_index)
            except Exception:  # noqa: BLE001
                continue
            if frame is None:
                continue
            if _has_state(frame, Atspi.StateType.ACTIVE):
                try:
                    window_name = frame.get_name() or ""
                except Exception:  # noqa: BLE001
                    window_name = ""
                return frame, app_name, window_name
    return None, "", ""


def active_app() -> tuple[str, str]:
    """Application et fenêtre actives — sert aux garde-fous d'injection."""
    try:
        _frame, app_name, window_name = _active_frame()
    except Exception:  # noqa: BLE001
        return "", ""
    return app_name, window_name


#: Applications qui sont nous (identifiant D-Bus et noms usuels) : l'écriture
#: y est refusée. Aucun titre de fenêtre n'entre dans ce test : « Linux Guardian
#: - GitHub » dans Firefox est une page web, pas notre fenêtre.
OWN_APPS: tuple[str, ...] = ("linux-guardian", "linux guardian", "linuxguardian")

#: Émulateurs de terminal : jamais notre fenêtre, même si leur titre cite le
#: logiciel (un terminal peut afficher « >> Linux Guardian system monitor »).
TERMINAL_APPS: tuple[str, ...] = (
    "gnome-terminal", "konsole", "kgx", "gnome-console", "xterm", "tilix",
    "alacritty", "kitty", "wezterm", "terminology", "guake", "terminator",
    "xfce4-terminal", "mate-terminal", "lxterminal", "urxvt", "foot",
    "ptyxis", "console", "tabby", "hyper",
)


def is_own_window(app_name: str = "", window_name: str = "") -> bool:
    """La fenêtre active est-elle une fenêtre de Linux Guardian ?

    Seul le **nom d'application** désigne vraiment notre logiciel : un titre de
    fenêtre n'est qu'un texte. Un terminal affichant « >> Linux Guardian system
    monitor », ou un onglet Firefox intitulé « Linux Guardian - GitHub », doivent
    rester utilisables.
    """
    app = (app_name or "").strip().lower().replace(" ", "").replace("_", "")
    if any(alias.replace(" ", "") in app for alias in TERMINAL_APPS):
        return False
    return any(alias.replace(" ", "") in app for alias in OWN_APPS)


def find_target() -> tuple[TypingTarget, Atspi.Accessible | None]:
    """Repère le champ éditable qui a le focus dans la fenêtre active."""
    if not accessibility_active():
        return (
            TypingTarget(False, detail="accessibilité GNOME désactivée (écriture directe impossible)"),
            None,
        )

    try:
        frame, app_name, window_name = _active_frame()
    except Exception as exc:  # noqa: BLE001
        return TypingTarget(False, detail=f"AT-SPI indisponible : {exc}"), None

    if frame is None:
        return TypingTarget(False, detail="aucune fenêtre active détectée"), None
    if is_own_window(app_name, window_name):
        return (
            TypingTarget(False, app_name, window_name, detail="fenêtre Linux Guardian : écriture refusée"),
            None,
        )

    # Aucun repli : le texte ne doit aller que dans le champ qui a réellement le
    # focus, pour ne jamais écrire dans un champ choisi au hasard.
    for node in _iter_nodes(frame):  # type: ignore[assignment]
        try:
            if node.get_editable_text_iface() is None:
                continue
        except Exception:  # noqa: BLE001
            continue
        if _has_state(node, Atspi.StateType.FOCUSED):
            try:
                role = node.get_role_name() or ""
            except Exception:  # noqa: BLE001
                role = ""
            return TypingTarget(True, app_name, window_name, role, "champ focalisé"), node

    return TypingTarget(
        False,
        app_name,
        window_name,
        detail="aucun champ de saisie n'a le focus dans la fenêtre active",
    ), None


def insert_text(text: str) -> tuple[bool, str]:
    """Insère le texte dans le champ actif. Renvoie (succès, message)."""
    if not text.strip():
        return False, "texte vide"
    target, node = find_target()
    if not target.found or node is None:
        return False, target.detail or "aucun champ actif"
    try:
        editable = node.get_editable_text_iface()
        if editable is None:
            return False, "champ non modifiable"
        # On écrit au curseur, pas à la fin du document : dans un navigateur, la
        # fin du document n'est pas le champ où l'utilisateur écrit.
        position = 0
        text_iface = node.get_text_iface()
        if text_iface is not None:
            try:
                caret = text_iface.get_caret_offset()
            except Exception:  # noqa: BLE001
                caret = -1
            if caret is not None and caret >= 0:
                position = caret
            else:
                try:
                    position = text_iface.get_character_count()
                except Exception:  # noqa: BLE001
                    position = 0
        ok = editable.insert_text(position, text, len(text))
    except Exception as exc:  # noqa: BLE001
        return False, f"écriture impossible : {exc}"
    if ok:
        return True, f"texte inséré dans {target.label}"
    return False, "le champ a refusé l'insertion"


def chromium_without_accessibility(app_name: str) -> bool:
    """Navigateur Chromium sans mode accessibilité : AT-SPI n'y voit aucun champ."""
    return any(brand in app_name.lower() for brand in ("chrome", "chromium", "opera", "brave", "vivaldi"))


def environment_ok() -> tuple[bool, str]:
    """Vérifie rapidement que l'écriture directe est possible."""
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS") and not os.environ.get("WAYLAND_DISPLAY"):
        return False, "session graphique non détectée"
    if not accessibility_active():
        return False, "activez l'accessibilité : gsettings set org.gnome.desktop.interface toolkit-accessibility true"
    try:
        frame, app, _window = _active_frame()
    except Exception as exc:  # noqa: BLE001
        return False, f"AT-SPI indisponible : {exc}"
    if frame is None:
        return False, "aucune fenêtre active"
    return True, f"prêt (fenêtre active : {app})"
