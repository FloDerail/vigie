"""Frappe de texte par codes de touches, selon la disposition clavier réelle.

`ydotool type` (0.1.8) utilise une table américaine : les caractères accentués
français y sont perdus. Ici, la table est lue depuis X (`xmodmap -pke`), donc
elle correspond **à la disposition active** (AZERTY, QWERTZ, Dvorak…), et chaque
caractère devient une suite de touches `code:1 code:0`, avec Maj ou AltGr si la
touche l'exige. Les caractères obtenus par touche morte (ê, â, ë…) sont composés.

Aucune donnée n'est interprétée par un shell : les suites sont passées en
arguments à `ydotool key`.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field

from .util import run

#: Codes des modificateurs (evdev).
KEY_SHIFT = 42
KEY_RIGHT_SHIFT = 54
KEY_ALTGR = 100
KEY_RIGHT_ALTGR = 108
KEY_CAPS = 66

#: Caractère → nom de keysym X11.
KEYSYMS: dict[str, str] = {
    " ": "space",
    "\n": "Return",
    "\t": "Tab",
    "!": "exclam",
    '"': "quotedbl",
    "#": "numbersign",
    "$": "dollar",
    "%": "percent",
    "&": "ampersand",
    "'": "apostrophe",
    "(": "parenleft",
    ")": "parenright",
    "*": "asterisk",
    "+": "plus",
    ",": "comma",
    "-": "minus",
    ".": "period",
    "/": "slash",
    ":": "colon",
    ";": "semicolon",
    "<": "less",
    "=": "equal",
    ">": "greater",
    "?": "question",
    "@": "at",
    "[": "bracketleft",
    "\\": "backslash",
    "]": "bracketright",
    "^": "asciicircum",
    "_": "underscore",
    "`": "grave",
    "{": "braceleft",
    "|": "bar",
    "}": "braceright",
    "~": "asciitilde",
    "é": "eacute",
    "É": "Eacute",
    "è": "egrave",
    "È": "Egrave",
    "ê": "ecircumflex",
    "Ê": "Ecircumflex",
    "â": "acircumflex",
    "Â": "Acircumflex",
    "î": "icircumflex",
    "Î": "Icircumflex",
    "ô": "ocircumflex",
    "Ô": "Ocircumflex",
    "û": "ucircumflex",
    "Û": "Ucircumflex",
    "ë": "ediaeresis",
    "Ë": "Ediaeresis",
    "ï": "idiaeresis",
    "Ï": "Idiaeresis",
    "ü": "udiaeresis",
    "Ü": "Udiaeresis",
    "ÿ": "ydiaeresis",
    "ç": "ccedilla",
    "Ç": "Ccedilla",
    "à": "agrave",
    "À": "Agrave",
    "ù": "ugrave",
    "Ù": "Ugrave",
    "œ": "oe",
    "Œ": "OE",
    "«": "guillemotleft",
    "»": "guillemotright",
    "°": "degree",
    "€": "EuroSign",
    "§": "section",
    "…": "ellipsis",
    "’": "rightsinglequotemark",
}

#: Majuscules accentuées : obtenues avec Verr. Maj sur la minuscule correspondante.
UPPER_ACCENTS: dict[str, str] = {
    "É": "é",
    "È": "è",
    "Ê": "ê",
    "Â": "â",
    "Î": "î",
    "Ô": "ô",
    "Û": "û",
    "Ë": "ë",
    "Ï": "ï",
    "Ü": "ü",
    "Ÿ": "ÿ",
    "Ç": "ç",
    "À": "à",
    "Ù": "ù",
    "Œ": "œ",
}

#: Remplaçants quand la touche n'existe pas sur la disposition active.
SUBSTITUTIONS: dict[str, str] = {
    "—": " - ",
    "–": "-",
    "…": "...",
    "\u00a0": " ",
    "’": "'",
    "“": '"',
    "”": '"',
    "•": "-",
}

#: Caractères à composer avec une touche morte : caractère → (touche morte, base).
COMPOSE: dict[str, tuple[str, str]] = {
    "ê": ("dead_circumflex", "e"),
    "Ê": ("dead_circumflex", "E"),
    "â": ("dead_circumflex", "a"),
    "Â": ("dead_circumflex", "A"),
    "î": ("dead_circumflex", "i"),
    "Î": ("dead_circumflex", "I"),
    "ô": ("dead_circumflex", "o"),
    "Ô": ("dead_circumflex", "O"),
    "û": ("dead_circumflex", "u"),
    "Û": ("dead_circumflex", "U"),
    "ë": ("dead_diaeresis", "e"),
    "Ë": ("dead_diaeresis", "E"),
    "ï": ("dead_diaeresis", "i"),
    "Ï": ("dead_diaeresis", "I"),
    "ü": ("dead_diaeresis", "u"),
    "Ü": ("dead_diaeresis", "U"),
    "ÿ": ("dead_diaeresis", "y"),
}


def _letters() -> None:
    """Complète la table pour les lettres et chiffres (keysym = caractère)."""
    for code in range(ord("a"), ord("z") + 1):
        KEYSYMS.setdefault(chr(code), chr(code))
        KEYSYMS.setdefault(chr(code - 32), chr(code))
    for digit in "0123456789":
        KEYSYMS.setdefault(digit, digit)


_letters()


@dataclass
class Layout:
    """Correspondance keysym → touches, lue sur la disposition active."""

    #: keysym → (code de touche, niveau) ; niveau 0 = aucune, 1 = Maj, 4 = AltGr.
    keysyms: dict[str, tuple[int, int]] = field(default_factory=dict)
    source: str = ""

    def keys_for(self, keysym: str) -> tuple[int, int] | None:
        return self.keysyms.get(keysym)


_layout: Layout | None = None


def read_layout(refresh: bool = False) -> Layout:
    """Lit `xmodmap -pke` une seule fois (mise en cache)."""
    global _layout
    if _layout is not None and not refresh:
        return _layout
    layout = Layout()
    if shutil.which("xmodmap") is None or not os.environ.get("DISPLAY"):
        layout.source = "xmodmap indisponible"
        _layout = layout
        return layout
    result = run(["xmodmap", "-pke"], timeout=15)
    if result.returncode != 0:
        layout.source = "xmodmap en échec"
        _layout = layout
        return layout
    for line in (result.stdout or "").splitlines():
        if not line.startswith("keycode "):
            continue
        parts = line.split("=", 1)
        if len(parts) != 2:
            continue
        try:
            keycode = int(parts[0].split()[1])
        except (IndexError, ValueError):
            continue
        symbols = parts[1].split()
        # Niveaux utiles : 0 (none), 1 (Maj), 4 (AltGr), 5 (Maj+AltGr).
        for level, symbol in ((0, 0), (1, 1), (4, 4), (5, 5)):
            if level < len(symbols):
                name = symbols[level]
                if name and name != "NoSymbol" and name not in layout.keysyms:
                    layout.keysyms[name] = (keycode, symbol)
    layout.source = "xmodmap"
    _layout = layout
    return layout


def _press(keycode: int, level: int) -> list[str]:
    """Séquence de touches pour un caractère, modificateurs compris."""
    modifiers: list[list[int]] = []
    if level in (1, 5):
        modifiers.append([KEY_SHIFT])
    if level in (4, 5):
        modifiers.append([KEY_ALTGR])
    sequence: list[str] = []
    for group in modifiers:
        for code in group:
            sequence.append(f"{code}:1")
    sequence.append(f"{keycode}:1")
    sequence.append(f"{keycode}:0")
    for group in reversed(modifiers):
        for code in reversed(group):
            sequence.append(f"{code}:0")
    return sequence


def keys_for_text(text: str) -> tuple[list[str], list[str]]:
    """Convertit un texte en séquence `code:1 code:0` pour `ydotool key`.

    Renvoie (touches, caractères non typables). Les caractères inconnus sont
    signalés plutôt que remplacés silencieusement.
    """
    layout = read_layout()
    keys: list[str] = []
    missing: list[str] = []
    for character in text:
        # Majuscules accentuées : Verr. Maj est plus fiable que les niveaux XKB.
        lower = UPPER_ACCENTS.get(character)
        if lower is not None:
            lowered_keys, _lowered = keys_for_text(lower)
            if lowered_keys:
                keys.extend([f"{KEY_CAPS}:1", f"{KEY_CAPS}:0"])
                keys.extend(lowered_keys)
                keys.extend([f"{KEY_CAPS}:1", f"{KEY_CAPS}:0"])
                continue
        keysym = KEYSYMS.get(character)
        found = layout.keys_for(keysym) if keysym else None
        if found is not None:
            keycode, level = found
            keys.extend(_press(keycode, level))
            continue
        composition = COMPOSE.get(character)
        if composition is not None:
            dead, base = composition
            dead_key = layout.keys_for(dead)
            base_key = layout.keys_for(KEYSYMS.get(base, base))
            if dead_key is not None and base_key is not None:
                keys.extend(_press(*dead_key))
                keys.extend(_press(*base_key))
                continue
        substitute = SUBSTITUTIONS.get(character)
        if substitute is not None:
            substitute_keys, _missing = keys_for_text(substitute)
            keys.extend(substitute_keys)
            continue
        missing.append(character)
    return keys, missing


def available() -> tuple[bool, str]:
    """La frappe par codes de touches est-elle exploitable ?"""
    layout = read_layout()
    if not layout.keysyms:
        return False, f"disposition clavier illisible ({layout.source})"
    return True, f"disposition lue ({len(layout.keysyms)} touches)"
