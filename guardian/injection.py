"""Injection de texte au niveau clavier (ydotool), pour les applications sans AT-SPI.

Les terminaux (VTE) et les applications Chromium sans mode accessibilité
n'exposent aucun champ modifiable : impossible d'y insérer du texte par AT-SPI.
`ydotool` écrit alors de vraies frappes clavier via `/dev/uinput`.

Conditions et garde-fous :

* l'accès à `/dev/uinput` vient de la règle udev `uaccess` (script
  `scripts/setup-ydotool.sh`) : aucun privilège permanent, seul l'utilisateur de
  la session locale l'obtient ;
* jamais d'injection dans une fenêtre de Linux Guardian (on pourrait écrire dans
  son propre champ de saisie) ;
* la longueur est bornée et le texte est transmis par l'entrée standard
  (`--file -`), jamais par une ligne de commande construite à la main ;
* toute injection est journalisée et peut être refusée (`dictation.inject`).
"""

from __future__ import annotations

import os
import shutil

from . import keymap
from .util import run

#: Longueur maximale injectée d'un coup (une dictée reste courte).
MAX_CHARS = 4000
#: Pause entre deux frappes : trop court, certains terminaux perdent des touches.
KEY_DELAY_MS = 8
#: Nombre maximal de touches envoyées à `ydotool` en une fois.
CHUNK_KEYS = 800


def available() -> tuple[bool, str]:
    """ydotool utilisable ? (binaire présent et `/dev/uinput` accessible)"""
    if shutil.which("ydotool") is None:
        return False, (
            "ydotool absent : sudo apt install ydotool, puis "
            "sudo bash scripts/setup-ydotool.sh"
        )
    uinput = "/dev/uinput"
    if not os.path.exists(uinput):
        return False, "module uinput inactif : sudo modprobe uinput"
    if not os.access(uinput, os.W_OK):
        return False, (
            "/dev/uinput réservé à root : sudo bash scripts/setup-ydotool.sh "
            "(règle udev uaccess), puis se reconnecter si nécessaire"
        )
    return True, "ydotool prêt"


def type_text(text: str, key_delay_ms: int = KEY_DELAY_MS) -> tuple[bool, str]:
    """Écrit `text` comme s'il était tapé au clavier, dans la fenêtre focalisée."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return False, "texte vide"
    if len(cleaned) > MAX_CHARS:
        return False, f"texte trop long pour l'injection ({len(cleaned)} caractères, maximum {MAX_CHARS})"
    ok, detail = available()
    if not ok:
        return False, detail

    # Frappe par codes de touches lue sur la disposition réelle : accents et
    # ponctuation français passent, contrairement à `ydotool type` (table US).
    layout_ok, _layout_detail = keymap.available()
    if layout_ok:
        keys, missing = keymap.keys_for_text(cleaned)
        if keys:
            for start in range(0, len(keys), CHUNK_KEYS):
                chunk = keys[start:start + CHUNK_KEYS]
                result = run(
                    ["ydotool", "key", "--key-delay", str(max(1, key_delay_ms)), *chunk],
                    timeout=180,
                )
                if result.returncode != 0:
                    message = (result.stderr or result.stdout or "").strip().splitlines()
                    reason = message[-1] if message else f"code {result.returncode}"
                    return False, f"injection refusée : {reason[:160]}"
            note = f"{len(cleaned)} caractères transmis au clavier"
            if missing:
                note += f" ({len(missing)} caractère(s) non typable(s) : {''.join(missing[:5])})"
            return True, note

    result = run(
        ["ydotool", "type", "--key-delay", str(max(1, key_delay_ms)), "--file", "-"],
        timeout=90,
        stdin=cleaned,
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip().splitlines()
        reason = message[-1] if message else f"code {result.returncode}"
        return False, f"injection refusée : {reason[:160]}"
    return True, f"{len(cleaned)} caractères transmis au clavier (table par défaut)"
