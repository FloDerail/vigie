"""Fenêtre de préférences, générée depuis `vigie.settings`.

Chaque réglage modifiable y apparaît une seule fois, avec son libellé, son aide et
ses bornes. La modification est enregistrée immédiatement dans
`~/.config/vigie/config.toml` ; une valeur invalide est refusée et la
configuration reste intacte.
"""

from __future__ import annotations

import threading
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from .. import settings  # noqa: E402
from ..config import Config, load_config  # noqa: E402

def pretty_binding(binding: str) -> str:
    """`<Super>t` → `Super + T` : lisible et sans balise interprétée comme du markup."""
    cleaned = binding.replace("<", " ").replace(">", " + ")
    parts = [" ".join(part.split()) for part in cleaned.split(" + ")]
    return " + ".join(part.upper() if len(part) == 1 else part for part in parts if part)


ICONS = {
    "general": "preferences-system-symbolic",
    "protection": "security-high-symbolic",
    "thresholds": "speedometer-symbolic",
    "voice": "audio-input-microphone-symbolic",
    "ai": "system-run-symbolic",
}


class PreferencesWindow(Adw.PreferencesWindow):
    """Préférences : voix, dictée, seuils, protection, assistant."""

    def __init__(
        self,
        application: Any = None,
        parent: Any = None,
        on_changed: Callable[[Config], None] | None = None,
    ) -> None:
        super().__init__(
            application=application,
            title="Préférences de Vigie",
            default_width=700,
            default_height=780,
        )
        if parent is not None:
            self.set_transient_for(parent)
        self.config = load_config()
        self._on_changed = on_changed
        self._rows: dict[str, Gtk.Widget] = {}
        self._status: Adw.ActionRow | None = None
        self._build()

    # --- construction -----------------------------------------------------
    def _build(self) -> None:
        for code, label in settings.GROUPS:
            page = Adw.PreferencesPage(title=label, icon_name=ICONS.get(code, "preferences-system-symbolic"))
            group = Adw.PreferencesGroup()
            page.add(group)
            if code == "general":
                group.add(self._status_row())
            for setting in settings.for_group(code):
                group.add(self._row(setting))
            if code == "general":
                page.add(self._service_group())
            if code == "voice":
                page.add(self._tools_group())
            self.add(page)

    def _status_row(self) -> Adw.ActionRow:
        self._status = Adw.ActionRow(
            title="Enregistrement immédiat",
            subtitle="Chaque changement est écrit dans ~/.config/vigie/config.toml",
        )
        self._status.add_prefix(Gtk.Image.new_from_icon_name("object-select-symbolic"))
        return self._status

    def _service_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Application des réglages",
            description=(
                "La surveillance tourne dans un service utilisateur : il relit sa configuration "
                "au démarrage. Redémarrez-le pour appliquer les seuils et la fréquence."
            ),
        )
        current = settings.current(self.config)
        row = Adw.ActionRow(
            title="Service de surveillance",
            subtitle=f"Intervalle actuel : {current['general.interval_seconds']} s",
        )
        button = Gtk.Button(label="Redémarrer")
        button.add_css_class("flat")
        button.connect("clicked", self._on_restart, row)
        row.add_suffix(button)
        group.add(row)
        return group

    def _tools_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Outils",
            description="Vérifications utiles pour les annonces vocales d'alertes.",
        )
        group.add(self._voice_test_row())
        group.add(self._zram_row())
        return group

    def _voice_test_row(self) -> Adw.ActionRow:
        row = Adw.ActionRow(
            title="Tester la voix",
            subtitle="Prononce une phrase avec speech-dispatcher (aucune donnée envoyée)",
        )
        button = Gtk.Button(label="Tester")
        button.add_css_class("flat")
        button.connect("clicked", self._on_voice_test, row)
        row.add_suffix(button)
        return row

    def _on_voice_test(self, _button: Any, row: Adw.ActionRow) -> None:
        from ..util import run

        result = run(
            ["spd-say", "-w", "Test de la voix de Vigie. Les alertes critiques peuvent être annoncées."],
            timeout=30,
        )
        if result.returncode == 0:
            row.set_subtitle("Phrase prononcée par speech-dispatcher")
            self._say("Voix testée")
        else:
            row.set_subtitle("speech-dispatcher indisponible : installez speech-dispatcher (paquet système)")
            self._say("Voix indisponible", error=True)
