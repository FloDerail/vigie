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

    # `ydotool type` frappe en table américaine : le texte est traduit depuis la
    # disposition réelle (é → « 2 », a → « q »), sinon il sort des « éé(((( ».
    payload = cleaned
    notes: list[str] = []
    layout_ok, _layout_detail = keymap.available()
    if layout_ok:
        payload, missing, approximated = keymap.translate(cleaned)
        if missing:
            notes.append(f"{len(missing)} caractère(s) non typable(s) : {''.join(missing[:5])}")
        if approximated:
            notes.append(f"{len(approximated)} approximé(s) : {''.join(approximated[:5])}")
        if not payload:
            return False, "aucun caractère transmissible au clavier"

    result = run(
        ["ydotool", "type", "--key-delay", str(max(1, key_delay_ms)), "--file", "-"],
        timeout=120,
        input=payload,
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip().splitlines()
        reason = message[-1] if message else f"code {result.returncode}"
        return False, f"injection refusée : {reason[:160]}"
    note = f"{len(cleaned)} caractères transmis au clavier"
    if notes:
        note += " (" + " ; ".join(notes) + ")"
    return True, note
