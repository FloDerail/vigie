"""Livraison d'une dictée : écrire dans l'éditeur actif, puis prononcer.

Deux canaux complémentaires, dans cet ordre :

1. **écriture** — AT-SPI d'abord (aucun privilège, fonctionne dans GNOME, les
   éditeurs natifs et, avec l'accessibilité activée, dans les navigateurs),
   puis injection clavier `ydotool` en repli si l'application n'expose aucun
   champ. La fenêtre de Linux Guardian elle-même est exclue : on n'écrit jamais
   dans ses propres champs ;
2. **parole** — la transcription est lue à voix haute si
   ``dictation.speak_transcript`` est actif (par défaut), afin que l'utilisateur
   entende ce qui vient d'être écrit, y compris quand l'application cible ne
   accepte pas le texte.

Rien n'est jamais forcé : chaque échec est renvoyé avec son motif, sans jamais
interrompre l'autre canal.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Delivery:
    """Résultat d'une livraison : ce qui a été écrit et ce qui a été dit."""

    text: str
    written: bool = False
    write_detail: str = ""
    spoken: bool = False
    speak_detail: str = ""

    @property
    def ok(self) -> bool:
        return self.written or self.spoken

    def summary(self) -> str:
        parts = [f"écriture : {self.write_detail or 'non tentée'}"]
        if self.speak_detail:
            parts.append(f"voix : {self.speak_detail}")
        return " · ".join(parts)


def write_text(text: str, config=None) -> tuple[bool, str]:
    """Écrit le texte dans le champ actif (AT-SPI, puis injection clavier)."""
    from . import injection
    from .typing import (
        active_app,
        chromium_without_accessibility,
        find_target,
        insert_text,
        is_own_window,
    )

    ok, detail = insert_text(text)
    if ok:
        return True, detail

    app_name, window_name = active_app()
    if is_own_window(app_name, window_name):
        return False, "fenêtre Linux Guardian : écriture refusée"

    if config is not None and not bool(config.get("dictation.keyboard_injection", True)):
        return False, "injection clavier désactivée (dictation.keyboard_injection = false)"

    typed, typed_detail = injection.type_text(text)
    if typed:
        return True, f"clavier ({typed_detail})"

    target, _node = find_target()
    hint = ""
    if chromium_without_accessibility(target.application):
        hint = " — activez « Global accessibility mode » dans chrome://accessibility"
    return False, f"{typed_detail}{hint}"


def deliver(
    text: str, config=None, write: bool = True, speak: bool | None = None
) -> Delivery:
    """Écrit puis prononce la transcription. Ne lève jamais d'exception."""
    cleaned = " ".join(str(text or "").split())
    result = Delivery(text=cleaned)
    if not cleaned:
        result.write_detail = result.speak_detail = "texte vide"
        return result

    if write:
        try:
            result.written, result.write_detail = write_text(cleaned, config)
        except Exception as error:  # noqa: BLE001 - la livraison ne doit pas mourir
            result.written, result.write_detail = False, f"échec : {error}"
    else:
        result.write_detail = "écriture désactivée"

    want_speech = speak
    if want_speech is None:
        want_speech = bool(config.get("dictation.speak_transcript", True)) if config is not None else False
    if want_speech:
        from .notifications.voice import speak_text

        try:
            result.spoken, result.speak_detail = speak_text(cleaned, config)
        except Exception as error:  # noqa: BLE001
            result.spoken, result.speak_detail = False, f"échec : {error}"
    else:
        result.speak_detail = ""
    return result
