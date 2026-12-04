"""Frappe de texte sur la disposition clavier réelle, via `ydotool type`.

`ydotool 0.1.8` frappe des touches de la table **américaine** : sur un clavier
français, « é » devient « 2 » et « a » devient « q ». La parade consiste à
traduire le texte avant de le confier à `ydotool type` : chaque caractère est
remplacé par le caractère américain dont la touche produit le caractère voulu
sur la disposition active (« é » → « 2 », « à » → « 0 », « a » → « q »).

La correspondance est lue sur X (`xmodmap -pke`), donc elle suit la disposition
réellement configurée (AZERTY, QWERTZ, Dvorak…), et non une table figée.

Limites assumées, annoncées à l'utilisateur :

* les caractères qui exigent **AltGr** (€, @, #, {…) ne peuvent pas être
  produits par `ydotool type`, qui ne gère que Maj : ils sont remplacés par un
  équivalent français lisible (€ → « euros », @ → « arobase ») ;
* les **majuscules accentuées** (É, À, Ç…) passent par la lettre nue et sont
  signalées comme approximées ;
* les lettres à **touche morte** (ê, â, ë…) sont composées, comme le ferait un
  utilisateur : touche morte puis lettre.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field

from .util import run

#: Table américaine : code evdev → caractère sans Maj (source : ydotool type).
US_UNSHIFTED: dict[int, str] = {
    2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9",
    11: "0", 12: "-", 13: "=", 16: "q", 17: "w", 18: "e", 19: "r", 20: "t",
    21: "y", 22: "u", 23: "i", 24: "o", 25: "p", 26: "[", 27: "]", 28: "\n",
    30: "a", 31: "s", 32: "d", 33: "f", 34: "g", 35: "h", 36: "j", 37: "k",
    38: "l", 39: ";", 40: "'", 41: "`", 43: "\\", 44: "z", 45: "x", 46: "c",
    47: "v", 48: "b", 49: "n", 50: "m", 51: ",", 52: ".", 53: "/", 57: " ",
    15: "\t",
}

#: Même table avec Maj.
US_SHIFTED: dict[int, str] = {
    2: "!", 3: "@", 4: "#", 5: "$", 6: "%", 7: "^", 8: "&", 9: "*", 10: "(",
    11: ")", 12: "_", 13: "+", 26: "{", 27: "}", 39: ":", 40: '"', 41: "~",
    43: "|", 51: "<", 52: ">", 53: "?",
}

#: Nom de keysym X11 → caractère. Les lettres et chiffres se nomment eux-mêmes.
KEYSYM_CHARS: dict[str, str] = {
    "space": " ", "Tab": "\t", "Return": "\n", "KP_Enter": "\n",
    "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$",
    "percent": "%", "ampersand": "&", "apostrophe": "'", "parenleft": "(",
    "parenright": ")", "asterisk": "*", "plus": "+", "comma": ",",
    "minus": "-", "period": ".", "slash": "/", "colon": ":", "semicolon": ";",
    "less": "<", "equal": "=", "greater": ">", "question": "?", "at": "@",
    "bracketleft": "[", "backslash": "\\", "bracketright": "]", "asciicircum": "^",
    "underscore": "_", "grave": "`", "braceleft": "{", "bar": "|",
    "braceright": "}", "asciitilde": "~", "eacute": "é", "egrave": "è",
    "agrave": "à", "ugrave": "ù", "ccedilla": "ç", "ecircumflex": "ê",
    "acircumflex": "â", "icircumflex": "î", "ocircumflex": "ô",
    "ucircumflex": "û", "ediaeresis": "ë", "idiaeresis": "ï", "udiaeresis": "ü",
    "ydiaeresis": "ÿ", "oe": "œ", "ae": "æ", "guillemotleft": "«",
    "guillemotright": "»", "EuroSign": "€", "dead_circumflex": "^",
    "dead_diaeresis": "¨", "dead_grave": "`", "dead_acute": "´",
    "dead_tilde": "~", "dead_cedilla": "¸",
}

#: Remplaçants typographiques (aucune perte de sens, aucune touche exotique).
SUBSTITUTIONS: dict[str, str] = {
    "—": " - ", "–": "-", "…": "...", "\u00a0": " ", "’": "'", "“": '"',
    "”": '"', "•": "-", "«": '"', "»": '"',
}

#: Caractères inaccessibles par `ydotool type` (AltGr) → équivalent prononcé.
ALTGR_WORDS: dict[str, str] = {
    "€": " euros ", "@": " arobase ", "#": " dièse ", "{": "(", "}": ")",
    "|": "/", "\\": "/", "~": "-", "µ": " micro ", "§": " paragraphe ",
    "°": " degrés ", "`": "'", "^": "'", "¨": '"', "´": "'", "¸": ",",
}

#: Majuscules accentuées : la lettre nue est écrite, et l'approximation annoncée.
APPROXIMATIONS: dict[str, str] = {
    "É": "E", "È": "E", "Ê": "E", "Ë": "E", "À": "A", "Â": "A", "Ù": "U",
    "Û": "U", "Ü": "U", "Ç": "C", "Î": "I", "Ï": "I", "Ô": "O", "Ÿ": "Y",
    "Œ": "OE", "Æ": "AE", "ü": "u", "Ü": "U", "ÿ": "y",
}

#: Lettres obtenues par une touche morte : caractère → (touche morte, base).
COMPOSE: dict[str, tuple[str, str]] = {
    "ê": ("dead_circumflex", "e"), "â": ("dead_circumflex", "a"),
    "î": ("dead_circumflex", "i"), "ô": ("dead_circumflex", "o"),
    "û": ("dead_circumflex", "u"), "ë": ("dead_diaeresis", "e"),
    "ï": ("dead_diaeresis", "i"), "ü": ("dead_diaeresis", "u"),
    "ÿ": ("dead_diaeresis", "y"),
}

#: Colonnes de `xmodmap -pke` utilisées et modificateur correspondant.
#: 0 = aucune, 1 = Maj, 4 = AltGr, 5 = Maj + AltGr.
LEVELS: tuple[tuple[int, str], ...] = ((0, ""), (1, "Maj"), (4, "AltGr"), (5, "Maj+AltGr"))


@dataclass
class Layout:
    """Correspondance caractère → (code evdev, colonne), lue sur X."""

    #: caractère → (code evdev, colonne) ; colonne 0 = sans modificateur.
    chars: dict[str, tuple[int, int]] = field(default_factory=dict)
    #: nom de touche morte → (code evdev, colonne).
    dead: dict[str, tuple[int, int]] = field(default_factory=dict)
    source: str = ""

    def find(self, char: str) -> tuple[int, int] | None:
        return self.chars.get(char)


_layout: Layout | None = None


def _chars_of(name: str) -> str:
    """Caractère produit par un keysym X11 ('' si inconnu)."""
    if name in ("NoSymbol", ""):
        return ""
    if len(name) == 1:
        return name
    if name.startswith("U") and len(name) >= 5:
        try:
            return chr(int(name[1:], 16))
        except ValueError:
            return ""
    return KEYSYM_CHARS.get(name, "")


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
        # ydotool parle en codes evdev ; xmodmap en codes X11 (décalage de 8).
        evdev = keycode - 8
        if evdev <= 0:
            continue
        symbols = parts[1].split()
        # Les colonnes 0 et 1 sont prioritaires : moins de modificateurs.
        for column, _label in LEVELS:
            if column >= len(symbols):
                continue
            name = symbols[column]
            if name in ("NoSymbol", ""):
                continue
            if name.startswith("dead_"):
                layout.dead.setdefault(name, (evdev, column))
                continue
            char = _chars_of(name)
            if char and char not in layout.chars:
                layout.chars[char] = (evdev, column)
    layout.source = "xmodmap"
    _layout = layout
    return layout


def available() -> tuple[bool, str]:
    """La disposition est-elle exploitable pour traduire le texte ?"""
    layout = read_layout()
    if not layout.chars:
        return False, f"disposition clavier illisible ({layout.source})"
    return True, f"disposition lue ({len(layout.chars)} caractères)"


def _shifted_token(evdev: int) -> str | None:
    """Caractère américain obtenu avec Maj sur ce code de touche."""
    if evdev in US_SHIFTED:
        return US_SHIFTED[evdev]
    plain = US_UNSHIFTED.get(evdev)
    if plain and plain.isalpha():
        return plain.upper()
    return None


def _token(char: str, layout: Layout) -> str | None:
    """Caractère américain à envoyer pour obtenir `char` (None si impossible).

    `ydotool type` prend du texte : il choisit lui-même Maj quand le caractère
    américain l'exige. On renvoie donc le caractère américain, pas un code.
    """
    found = layout.find(char)
    if found is None:
        return None
    evdev, column = found
    if column == 0:
        return US_UNSHIFTED.get(evdev)
    if column == 1:
        return _shifted_token(evdev)
    return None  # AltGr : `ydotool type` ne sait pas le maintenir.


def translate(text: str) -> tuple[str, list[str], list[str]]:
    """Traduit un texte pour `ydotool type`.

    Renvoie ``(texte américain, caractères impossibles, caractères approximés)``.
    """
    layout = read_layout()
    output: list[str] = []
    missing: list[str] = []
    approximated: list[str] = []
    for char in str(text or ""):
        for piece in SUBSTITUTIONS.get(char, char):
            token = _token(piece, layout)
            if token is not None:
                output.append(token)
                continue
            composition = COMPOSE.get(piece)
            if composition is not None:
                dead_keys = layout.dead.get(composition[0])
                base_token = _token(composition[1], layout)
                if dead_keys is not None and base_token is not None:
                    dead_token = _token(_chars_of(composition[0]), layout)
                    # La touche morte est saisie par son propre caractère US.
                    if dead_token is None:
                        dead_token = US_UNSHIFTED.get(dead_keys[0]) if dead_keys[1] == 0 else None
                    if dead_token is not None:
                        output.append(dead_token + base_token)
                        continue
            if piece in ALTGR_WORDS:
                words = ALTGR_WORDS[piece]
                if all(_token(letter, layout) is not None for letter in words):
                    output.extend(_token(letter, layout) for letter in words)
                    approximated.append(piece)
                    continue
            if piece in APPROXIMATIONS:
                letter = APPROXIMATIONS[piece]
                tokens = [_token(item, layout) for item in letter]
                if all(token is not None for token in tokens):
                    output.extend(tokens)
                    approximated.append(piece)
                    continue
            missing.append(piece)
    return "".join(output), missing, approximated
