"""Fenêtre d'analyse assistée par IA du tableau de bord (envoi sur action explicite)."""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .. import ai  # noqa: E402
from ..config import load_config  # noqa: E402

DEFAULT_QUESTION = "Pourquoi ma session a-t-elle figé ? Quelles actions sont sûres ?"


class AiAnalysisWindow(Gtk.Window):
    """Analyse à la demande : aucune donnée ne part avant le clic sur « Analyser »."""

    def __init__(self, parent: Gtk.Window | None = None) -> None:
        super().__init__(title="Analyse IA — Linux Guardian", default_width=800, default_height=660)
        if parent is not None:
            self.set_transient_for(parent)
        self.config = load_config()
        self._result: ai.AiResult | None = None
        self._running = False

        header = Gtk.HeaderBar()
        header.set_show_title_buttons(True)
        self.set_titlebar(header)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(16)
        root.set_margin_bottom(16)
        root.set_margin_start(16)
        root.set_margin_end(16)
        self.set_child(root)

        # --- assistants disponibles ---
        providers = [entry for entry in ai.describe_providers() if entry["disponible"]]
        names = ", ".join(f"{entry['nom']} ({entry['libelle']})" for entry in providers) or "aucun"
        info = Gtk.Label(label=f"Assistants détectés : {names}", xalign=0)
        info.add_css_class("muted")
        info.set_wrap(True)
        root.append(info)

        # --- question ---
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.entry = Gtk.Entry()
        self.entry.set_text(DEFAULT_QUESTION)
        self.entry.set_hexpand(True)
        self.entry.set_placeholder_text("Posez votre question sur l'état du poste")
        self.entry.connect("activate", self._on_run)
        row.append(self.entry)

        self.run_button = Gtk.Button(label="Analyser")
        self.run_button.add_css_class("suggested-action")
        self.run_button.connect("clicked", self._on_run)
        row.append(self.run_button)

        self.spinner = Gtk.Spinner()
        row.append(self.spinner)
        root.append(row)

        note = Gtk.Label(
            label=(
                "Seuls des agrégats et messages anonymisés du diagnostic sont envoyés, "
                "à votre demande. Aucun fichier personnel, aucune clé d'API n'est manipulé par "
                "Linux Guardian : l'authentification est celle de votre CLI."
            ),
            xalign=0,
        )
        note.add_css_class("muted")
        note.set_wrap(True)
        root.append(note)

        # --- réponse ---
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        self.buffer = Gtk.TextBuffer()
        self.view = Gtk.TextView(buffer=self.buffer)
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD)
        self.view.set_top_margin(8)
        self.view.set_left_margin(8)
        self.view.set_right_margin(8)
        scroller.set_child(self.view)
        root.append(scroller)

        # --- actions sur la réponse ---
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.status = Gtk.Label(label="Prêt.", xalign=0)
        self.status.set_hexpand(True)
        self.status.add_css_class("muted")
        actions.append(self.status)

        self.copy_button = Gtk.Button(label="Copier")
        self.copy_button.connect("clicked", self._on_copy)
        self.copy_button.set_sensitive(False)
        actions.append(self.copy_button)

        self.speak_button = Gtk.Button(label="Prononcer")
        self.speak_button.connect("clicked", self._on_speak)
        self.speak_button.set_sensitive(False)
        actions.append(self.speak_button)

        self.prompt_button = Gtk.Button(label="Voir le prompt")
        self.prompt_button.connect("clicked", self._on_show_prompt)
        actions.append(self.prompt_button)
        root.append(actions)

    # --- exécution --------------------------------------------------------
    def _on_run(self, *_args) -> None:
        if self._running:
            return
        question = self.entry.get_text().strip() or DEFAULT_QUESTION
        self._running = True
        self.run_button.set_sensitive(False)
        self.spinner.start()
        self.status.set_text("Analyse en cours…")
        self.copy_button.set_sensitive(False)
        self.speak_button.set_sensitive(False)

        thread = threading.Thread(target=self._worker, args=(question,), daemon=True)
        thread.start()

    def _worker(self, question: str) -> None:
        """Appel réseau hors du fil GTK."""
        hours = float(self.config.get("ai.hours", 6))
        try:
            result = ai.ask(question, self.config, hours=hours)
        except Exception as exc:  # noqa: BLE001 - jamais de crash d'interface
            result = ai.AiResult(False, "?", "", "", 0.0, str(exc))
        GLib.idle_add(self._on_done, result)

    def _on_done(self, result: ai.AiResult) -> bool:
        self._running = False
        self.spinner.stop()
        self.run_button.set_sensitive(True)
        self._result = result

        if not result.ok:
            self.buffer.set_text(f"Analyse impossible ({result.provider}) :\n{result.error}")
            self.status.set_text("Échec — vérifiez l'assistant (quota, connexion).")
            self.prompt_button.set_sensitive(True)
            return False

        self.buffer.set_text(result.text)
        detail = f"{result.provider} · {result.duration_seconds:.0f} s"
        if result.error:
            detail += f" · repli après : {result.error}"
        self.status.set_text(detail)
        self.copy_button.set_sensitive(True)
        self.speak_button.set_sensitive(True)
        self.prompt_button.set_sensitive(True)
        return False

    # --- actions ----------------------------------------------------------
    def _on_copy(self, _button: Gtk.Button) -> None:
        if self._result is None:
            return
        clipboard = Gdk.Display.get_default().get_clipboard()
        clipboard.set(self._result.text)
        self.status.set_text("Analyse copiée dans le presse-papiers.")

    def _on_speak(self, _button: Gtk.Button) -> None:
        if self._result is None or not self._result.ok:
            return
        from ..notifications import build_speaker

        speaker = build_speaker(self.config)
        speaker.enabled = True
        speaker.min_severity = "info"
        speaker.cooldown_seconds = 0.0
        if speaker.announce(self._result.summary(), severity="info", title="Analyse terminée"):
            self.status.set_text("Résumé prononcé à voix haute.")
        else:
            self.status.set_text("Synthèse vocale indisponible.")

    def _on_show_prompt(self, _button: Gtk.Button) -> None:
        """Affiche exactement ce qui a été (ou serait) transmis."""
        if self._result is not None and self._result.prompt:
            self.buffer.set_text(self._result.prompt)
            self.status.set_text("Prompt transmis (données anonymisées).")
            return
        question = self.entry.get_text().strip() or DEFAULT_QUESTION
        preview = ai.ask(question, self.config, hours=float(self.config.get("ai.hours", 6)), print_prompt=True)
        if preview.ok:
            self.buffer.set_text(preview.prompt)
            self.status.set_text("Aperçu du prompt — rien n'a été envoyé.")
        else:
            self.buffer.set_text(f"Aperçu indisponible : {preview.error}")
