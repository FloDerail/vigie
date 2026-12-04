"""Fenêtre de préférences, générée depuis `guardian.settings`.

Chaque réglage modifiable y apparaît une seule fois, avec son libellé, son aide et
ses bornes. La modification est enregistrée immédiatement dans
`~/.config/linux-guardian/config.toml` ; une valeur invalide est refusée et la
configuration reste intacte.
"""

from __future__ import annotations

from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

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
            title="Préférences de Linux Guardian",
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
            subtitle="Chaque changement est écrit dans ~/.config/linux-guardian/config.toml",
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
            description="Vérifications utiles pour la voix et la dictée.",
        )
        group.add(self._voice_test_row())
        group.add(self._shortcut_row())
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

    def _shortcut_row(self) -> Adw.ActionRow:
        from .. import shortcuts

        state = shortcuts.state()
        installed = state.installed
        row = Adw.ActionRow(
            title="Raccourci de dictée",
            subtitle=(
                f"Actif : {pretty_binding(state.binding) or 'Super + T'}"
                if installed
                else "Non enregistré — installez-le pour dicter avec Super + T"
            ),
        )
        button = Gtk.Button(label="Retirer" if installed else "Installer")
        button.add_css_class("flat")
        button.connect("clicked", self._on_shortcut, row, installed)
        row.add_suffix(button)
        return row

    def _zram_row(self) -> Adw.ActionRow:
        from pathlib import Path

        active = Path("/dev/zram0").exists()
        row = Adw.ActionRow(
            title="zram (swap compressé en RAM)",
            subtitle=(
                "Actif : les pages sortantes sont compressées, sans écrire sur le SSD"
                if active
                else "Inactif — installation proposée par install.sh (commande affichée, jamais lancée seule)"
            ),
        )
        if not active:
            button = Gtk.Button(label="Commande")
            button.add_css_class("flat")
            button.connect(
                "clicked",
                lambda *_: row.set_subtitle("sudo bash scripts/setup-zram.sh   (puis --revert pour revenir)"),
            )
            row.add_suffix(button)
        return row

    # --- lignes de réglage -------------------------------------------------
    def _current(self, setting: settings.Setting) -> Any:
        value = self.config.get(setting.key, setting.default)
        return setting.default if value is None else value

    def _row(self, setting: settings.Setting) -> Gtk.Widget:
        value = self._current(setting)
        row: Gtk.Widget
        if setting.kind == settings.BOOL:
            row = Adw.SwitchRow(title=setting.label, subtitle=setting.help, active=bool(value))
            row.connect("notify::active", self._on_bool, setting)  # type: ignore[attr-defined]
        elif setting.kind == settings.CHOICE:
            model = Gtk.StringList.new(list(setting.choices))
            row = Adw.ComboRow(title=setting.label, subtitle=setting.help, model=model)
            row.set_selected(list(setting.choices).index(value) if value in setting.choices else 0)
            row.connect("notify::selected", self._on_choice, setting)  # type: ignore[attr-defined]
        else:
            minimum = setting.minimum if setting.minimum is not None else 0
            maximum = setting.maximum if setting.maximum is not None else 100
            row = Adw.SpinRow.new_with_range(minimum, maximum, setting.step or 1)
            row.set_title(setting.label)
            if setting.help:
                row.set_subtitle(setting.help)
            if setting.kind == settings.FLOAT and hasattr(row, "set_digits"):
                row.set_digits(1)
            row.set_value(float(value))
            row.connect("notify::value", self._on_number, setting)  # type: ignore[attr-defined]
        self._rows[setting.key] = row
        return row

    # --- enregistrement ----------------------------------------------------
    def _commit(self, values: dict[str, Any]) -> bool:
        modified, errors, _path = settings.apply(values, self.config)
        if errors:
            self._say("Refusé : " + " · ".join(errors), error=True)
            return False
        if not modified:
            return True
        summary = " · ".join(
            f"{settings.BY_KEY[key].label} = {after}" for key, (_before, after) in modified.items()
        )
        self._say("Enregistré : " + summary)
        if self._on_changed is not None:
            self._on_changed(self.config)
        return True

    def _say(self, message: str, error: bool = False) -> None:
        if self._status is not None:
            self._status.set_subtitle(("⚠ " if error else "✓ ") + message)

    # --- rappels -----------------------------------------------------------
    def _on_bool(self, row: Any, _param: Any, setting: settings.Setting) -> None:
        if row.get_active() == bool(self._current(setting)):
            return
        if not self._commit({setting.key: bool(row.get_active())}):
            row.set_active(bool(self._current(setting)))

    def _on_choice(self, row: Any, _param: Any, setting: settings.Setting) -> None:
        index = int(row.get_selected())
        if index < 0 or index >= len(setting.choices):
            return
        value = setting.choices[index]
        if value == self._current(setting):
            return
        if not self._commit({setting.key: value}):
            current = self._current(setting)
            row.set_selected(list(setting.choices).index(current) if current in setting.choices else 0)

    def _on_number(self, row: Any, _param: Any, setting: settings.Setting) -> None:
        value: Any = round(float(row.get_value()), 1) if setting.kind == settings.FLOAT else int(row.get_value())
        if setting.kind == settings.INT:
            value = int(value)
        if value == self._current(setting):
            return
        if not self._commit({setting.key: value}):
            row.set_value(float(self._current(setting)))

    def _on_restart(self, _button: Any, row: Adw.ActionRow) -> None:
        ok, detail = settings.restart_daemon()
        row.set_subtitle(detail)
        self._say(detail, error=not ok)

    def _on_voice_test(self, _button: Any, row: Adw.ActionRow) -> None:
        from ..util import run

        result = run(
            ["spd-say", "-w", "Test de la voix de Linux Guardian. Les alertes critiques peuvent être annoncées."],
            timeout=30,
        )
        if result.returncode == 0:
            row.set_subtitle("Phrase prononcée par speech-dispatcher")
            self._say("Voix testée")
        else:
            row.set_subtitle("speech-dispatcher indisponible : installez speech-dispatcher (paquet système)")
            self._say("Voix indisponible", error=True)

    def _on_shortcut(self, button: Any, row: Adw.ActionRow, installed: bool) -> None:
        from .. import shortcuts

        ok, detail = shortcuts.remove() if installed else shortcuts.install()
        if ok:
            label = "Raccourci retiré" if installed else "Raccourci installé : Super + T"
            row.set_subtitle(label)
            button.set_label("Installer" if installed else "Retirer")
            self._on_changed_state = not installed
        else:
            row.set_subtitle(detail or "échec")
        self._say(detail if ok else (detail or "Raccourci inchangé"), error=not ok)
