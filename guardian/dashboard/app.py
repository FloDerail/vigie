"""Tableau de bord graphique Linux Guardian (GTK 4 + libadwaita, compatible Wayland)."""

from __future__ import annotations

import os
import sys
import threading
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from .. import __version__, delivery, dictation, paths, process_control, updates  # noqa: E402
from ..config import load_config  # noqa: E402
from ..database import Database  # noqa: E402
from ..recovery import RecoveryManager  # noqa: E402
from . import data as dashboard_data  # noqa: E402
from .panels import MemoryPanel, SystemPanel  # noqa: E402

APP_ID = "fr.linuxguardian.Guardian"

CSS = """
.metric-card {
  background-color: alpha(@window_fg_color, 0.045);
  border-radius: 16px;
  padding: 14px 16px;
}
.card-title {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  opacity: 0.55;
}
.metric-value {
  font-size: 26px;
  font-weight: 600;
  letter-spacing: -0.02em;
}
.metric-detail {
  font-size: 12px;
  opacity: 0.65;
}
.hero-title {
  font-size: 22px;
  font-weight: 650;
  letter-spacing: -0.02em;
}
.hero-sub {
  font-size: 13px;
  opacity: 0.7;
}
.severity-critical { color: #e0625c; font-weight: 600; }
.severity-warning { color: #d1963f; font-weight: 600; }
.severity-info { color: #4a8fe0; font-weight: 600; }
.row-title { font-weight: 600; }
.muted { opacity: 0.6; font-size: 12px; }
.chip {
  border-radius: 999px;
  padding: 3px 10px;
  background-color: alpha(@window_fg_color, 0.07);
  font-size: 12px;
}
"""


def _scrolled(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    """Enveloppe un panneau dans une zone défilante."""
    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroller.set_vexpand(True)
    scroller.set_child(child)
    return scroller


def _clear(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


class Sparkline(Gtk.DrawingArea):
    """Petit graphique d'évolution, dessiné avec Cairo (aucune dépendance)."""

    def __init__(self, color: tuple[float, float, float] = (0.35, 0.55, 0.95)) -> None:
        super().__init__()
        self.series: list[float] = []
        self.color = color
        self.set_content_height(46)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

    def set_series(self, values: list[float]) -> None:
        self.series = [value for value in values if value is not None][-120:]
        self.queue_draw()

    def _draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        if width <= 2 or height <= 2 or len(self.series) < 2:
            return
        values = self.series
        low = min(values)
        high = max(values)
        span = max(1e-6, high - low)
        step = width / max(1, len(values) - 1)

        def point(index: int) -> tuple[float, float]:
            x = index * step
            y = height - 4 - (values[index] - low) / span * (height - 10)
            return x, y

        # Remplissage dégradé.
        cr.move_to(*point(0))
        for index in range(1, len(values)):
            cr.line_to(*point(index))
        cr.line_to(width, height)
        cr.line_to(0, height)
        cr.close_path()
        cr.set_source_rgba(self.color[0], self.color[1], self.color[2], 0.16)
        cr.fill()

        # Courbe.
        cr.move_to(*point(0))
        for index in range(1, len(values)):
            cr.line_to(*point(index))
        cr.set_source_rgba(self.color[0], self.color[1], self.color[2], 0.95)
        cr.set_line_width(1.8)
        cr.set_line_join(1)  # cairo.LINE_JOIN_ROUND
        cr.stroke()


class HealthRing(Gtk.DrawingArea):
    """Anneau de santé façon macOS, dessiné en Cairo."""

    def __init__(self) -> None:
        super().__init__()
        self.score = 100
        self.set_content_width(116)
        self.set_content_height(116)
        self.set_draw_func(self._draw)

    def set_score(self, score: int) -> None:
        self.score = max(0, min(100, int(score)))
        self.queue_draw()

    def _draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        import math

        cx, cy = width / 2, height / 2
        radius = min(width, height) / 2 - 9
        cr.set_line_width(10)
        cr.set_line_cap(1)
        cr.new_path()
        cr.arc(cx, cy, radius, 0, 2 * math.pi)
        cr.set_source_rgba(0.5, 0.5, 0.55, 0.18)
        cr.stroke()

        if self.score >= 80:
            color = (0.28, 0.68, 0.42)
        elif self.score >= 60:
            color = (0.85, 0.66, 0.25)
        else:
            color = (0.87, 0.33, 0.31)
        cr.new_path()
        start = -math.pi / 2
        cr.arc(cx, cy, radius, start, start + 2 * math.pi * self.score / 100.0)
        cr.set_source_rgba(*color, 0.95)
        cr.stroke()

        cr.set_source_rgba(0.5, 0.5, 0.55, 0.9)
        cr.select_font_face("Cantarell", 0, 1)
        text = str(self.score)
        cr.set_font_size(30)
        extents = cr.text_extents(text)
        cr.move_to(cx - extents.width / 2 - extents.x_bearing, cy + 6)
        cr.set_source_rgba(0.55, 0.55, 0.6, 1.0)
        cr.show_text(text)


class MetricCard(Gtk.Box):
    """Carte de mesure avec valeur, détail et courbe d'évolution."""

    def __init__(self, title: str, color: tuple[float, float, float]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("metric-card")
        self.set_hexpand(True)

        label = Gtk.Label(label=title.upper(), xalign=0)
        label.add_css_class("card-title")
        self.append(label)

        self.value = Gtk.Label(label="—", xalign=0)
        self.value.add_css_class("metric-value")
        self.append(self.value)

        self.detail = Gtk.Label(label="", xalign=0)
        self.detail.add_css_class("metric-detail")
        self.detail.set_wrap(True)
        self.append(self.detail)

        self.spark = Sparkline(color)
        self.append(self.spark)

    def update(self, value: str, detail: str, series: list[float]) -> None:
        self.value.set_text(value)
        self.detail.set_text(detail)
        self.spark.set_series(series)


class GuardianWindow(Adw.ApplicationWindow):
    """Fenêtre principale du tableau de bord."""

    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="Linux Guardian", default_width=1180, default_height=840)
        self.config = load_config()
        self.history: list[dict[str, float]] = []
        self._ai_window = None
        self._preferences = None
        self._ticks = 0

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(True)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        title = Gtk.Label(label="Linux Guardian")
        title.add_css_class("title")
        subtitle = Gtk.Label(label=f"version {__version__}")
        subtitle.add_css_class("subtitle")
        title_box.append(title)
        title_box.append(subtitle)
        header.set_title_widget(title_box)

        self.corrections_button = Gtk.ToggleButton()
        self.corrections_button.set_icon_name("security-high-symbolic")
        self.corrections_button.set_tooltip_text("Activer/désactiver les corrections automatiques")
        self.corrections_button.connect("toggled", self._on_corrections_toggled)
        header.pack_end(self.corrections_button)

        report_button = Gtk.Button(icon_name="document-save-symbolic")
        report_button.set_tooltip_text("Exporter un rapport de diagnostic (HTML)")
        report_button.connect("clicked", self._on_report)
        header.pack_end(report_button)

        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic")
        menu_button.set_menu_model(_build_menu())
        header.pack_end(menu_button)

        # Adw.ApplicationWindow refuse set_titlebar : on passe par Adw.ToolbarView.
        self.toolbar_view = Adw.ToolbarView()
        self.toolbar_view.add_top_bar(header)
        self.set_content(self.toolbar_view)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        root.set_margin_top(24)
        root.set_margin_bottom(24)
        root.set_margin_start(24)
        root.set_margin_end(24)
        scroller.set_child(root)

        # --- bandeau santé ---
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=22)
        hero.add_css_class("metric-card")
        self.ring = HealthRing()
        hero.append(self.ring)
        hero_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hero_text.set_valign(Gtk.Align.CENTER)
        self.hero_title = Gtk.Label(label="Analyse en cours…", xalign=0)
        self.hero_title.add_css_class("hero-title")
        self.hero_sub = Gtk.Label(label="", xalign=0)
        self.hero_sub.add_css_class("hero-sub")
        self.hero_sub.set_wrap(True)
        self.hero_reasons = Gtk.Label(label="", xalign=0)
        self.hero_reasons.add_css_class("muted")
        self.hero_reasons.set_wrap(True)
        hero_text.append(self.hero_title)
        hero_text.append(self.hero_sub)
        hero_text.append(self.hero_reasons)
        hero.append(hero_text)
        root.append(hero)

        # --- cartes de mesure ---
        metrics = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        metrics.set_homogeneous(True)
        self.card_mem = MetricCard("Mémoire vive", (0.35, 0.55, 0.95))
        self.card_swap = MetricCard("Swap", (0.85, 0.6, 0.25))
        self.card_cpu = MetricCard("Processeur", (0.45, 0.75, 0.55))
        self.card_gpu = MetricCard("GPU Intel", (0.65, 0.5, 0.9))
        for card in (self.card_mem, self.card_swap, self.card_cpu, self.card_gpu):
            metrics.append(card)
        root.append(metrics)

        # --- températures + écrans ---
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_homogeneous(True)
        temps_card, self.temps_box = self._make_card("Températures et ventilation")
        displays_card, self.displays_box = self._make_card("Écrans et session graphique")
        row.append(temps_card)
        row.append(displays_card)
        root.append(row)

        # --- applications ---
        apps_card, self.apps_box = self._make_card("Applications les plus gourmandes")
        root.append(apps_card)

        # --- alertes ---
        alerts_card, self.alerts_box = self._make_card("Alertes et recommandations")
        root.append(alerts_card)

        # --- historique ---
        history_card, self.history_box = self._make_card("Historique des incidents")
        root.append(history_card)

        self.footer = Gtk.Label(label="", xalign=0)
        self.footer.add_css_class("muted")
        root.append(self.footer)

        # --- pile de vues : Surveillance / Mémoire / Système --------------
        self.stack = Adw.ViewStack()
        self.stack.add_titled_with_icon(scroller, "live", "Surveillance", "utilities-system-monitor-symbolic")

        self.memory_panel = MemoryPanel(self._on_terminate)
        self.stack.add_titled_with_icon(_scrolled(self.memory_panel), "memory", "Mémoire", "drive-harddisk-symbolic")

        self.system_panel = SystemPanel(
            on_check_updates=self._on_check_updates,
            on_open_updates=self._on_open_updates,
            on_maintenance=self._on_maintenance,
            on_dictate=self._on_dictate,
            on_ai=self._open_ai_window,
        )
        self.stack.add_titled_with_icon(_scrolled(self.system_panel), "system", "Système", "emblem-system-symbolic")

        self.switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.pack_start(self.switcher)

        self.toast_overlay = Adw.ToastOverlay(child=self.stack)
        self.toolbar_view.set_content(self.toast_overlay)


        refresh_seconds = max(1.0, float(self.config.get("dashboard.refresh_seconds", 2)))
        self._refresh()
        GLib.timeout_add(int(refresh_seconds * 1000), self._tick)

    # --- construction -----------------------------------------------------
    @staticmethod
    def _make_card(title: str) -> tuple[Gtk.Box, Gtk.Box]:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("metric-card")
        card.set_hexpand(True)
        label = Gtk.Label(label=title.upper(), xalign=0)
        label.add_css_class("card-title")
        card.append(label)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.append(content)
        return card, content

    # --- actions ----------------------------------------------------------
    def _toast(self, message: str) -> None:
        if len(message) > 180:
            message = message[:177] + "…"
        self.toast_overlay.add_toast(Adw.Toast.new(message))

    def _open_ai_window(self) -> None:
        from .ai_view import AiAnalysisWindow

        if self._ai_window is None:
            self._ai_window = AiAnalysisWindow(self)
        self._ai_window.present()

    def _on_terminate(self, pid: int, name: str, force: bool) -> None:
        """Arrêt d'un processus : confirmation obligatoire, jamais automatique."""
        signal_name = "SIGKILL" if force else "SIGTERM"
        dialog = Adw.MessageDialog(transient_for=self, modal=True)
        dialog.set_heading(f"Arrêter {name} ?")
        if force:
            body = (
                f"SIGKILL terminera immédiatement le processus {pid}. "
                "Les données non sauvegardées de cette application seront perdues."
            )
        else:
            body = (
                f"SIGTERM demande au processus {pid} de se fermer proprement : "
                "l'application peut sauvegarder son travail."
            )
        dialog.set_body(body)
        dialog.add_response("cancel", "Annuler")
        dialog.add_response("confirm", f"Envoyer {signal_name}")
        dialog.set_response_appearance("confirm", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "confirm":
                return
            result = process_control.terminate(pid, force=force, app=name)
            database = Database()
            try:
                database.add_action(
                    name="kill_process",
                    target=str(pid),
                    success=result.ok,
                    detail=result.detail,
                )
            finally:
                database.close()
            self._toast(result.detail)

        dialog.connect("response", on_response)
        dialog.present()

    def _on_check_updates(self) -> None:
        self.system_panel.set_updates_checking(True)

        def worker() -> None:
            try:
                report = updates.check_updates()
            except Exception as error:  # noqa: BLE001
                report = updates.UpdatesReport(errors=[str(error)])
            GLib.idle_add(self._updates_ready, report)

        threading.Thread(target=worker, daemon=True).start()

    def _updates_ready(self, report) -> bool:
        self.system_panel.set_updates_checking(False)
        self.system_panel.set_updates(report)
        return False

    def _on_open_updates(self) -> None:
        ok, detail = updates.open_update_manager()
        self._toast(detail if ok else f"{detail} — utilisez : sudo apt upgrade")

    def open_preferences(self) -> None:
        """Ouvre les préférences ; chaque changement est enregistré immédiatement."""
        from .preferences import PreferencesWindow

        if self._preferences is not None:
            self._preferences.present()
            return
        self._preferences = PreferencesWindow(
            application=self.get_application(), parent=self, on_changed=self._on_settings_changed
        )
        self._preferences.connect("close-request", self._on_preferences_closed)
        self._preferences.present()

    def _on_preferences_closed(self, *_args) -> bool:
        self._preferences = None
        return False

    def _on_settings_changed(self, config) -> None:
        """Relit la configuration après une modification dans les préférences."""
        self.config = config
        self._toast("Préférences enregistrées.")

    def _on_maintenance(self, action: str) -> None:
        database = Database()
        try:
            manager = RecoveryManager(self.config, database)
            outcome = manager.run_action(action)
        finally:
            database.close()
        self.system_panel.set_maintenance(f"{outcome.name} : {outcome.detail}")
        self._toast(outcome.detail)

    def _on_dictate(self) -> None:
        state = dictation.describe_state(self.config)
        if not state["ready"]:
            self._toast(str(state["hint"]).splitlines()[0])
            return
        self._toast("Parlez — l'écoute s'arrête au silence.")

        def worker() -> None:
            result = dictation.dictate(
                seconds=float(self.config.get("dictation.max_seconds", 0) or 0), config=self.config
            )
            # Écriture et lecture faites ici, pendant que la fenêtre cible a
            # encore le focus : présenter une fenêtre du tableau de bord le
            # retirerait et le texte partirait au mauvais endroit.
            delivered = delivery.deliver(result.text, self.config) if result.ok else None
            GLib.idle_add(self._dictation_ready, result, delivered)

        threading.Thread(target=worker, daemon=True).start()

    def _dictation_ready(self, result, delivered=None) -> bool:
        if not result.ok:
            self._toast(f"Dictée : {result.detail}")
            return False
        if delivered is None:
            self._toast(f"Transcription : {result.text}")
            return False
        marks = []
        if delivered.written:
            marks.append("écrit")
        if delivered.spoken:
            marks.append("lu")
        suffix = f" ({', '.join(marks)})" if marks else f" — {delivered.summary()}"
        self._toast(f"Transcription : {result.text}{suffix}")
        if self._ai_window is not None:
            self._ai_window.entry.set_text(result.text)
        return False

    # --- rafraîchissement -------------------------------------------------
    def _tick(self) -> bool:
        try:
            self._refresh()
        except Exception as error:  # noqa: BLE001 - un tableau de bord ne doit pas mourir
            self.hero_title.set_text("Erreur de collecte")
            self.hero_reasons.set_text(str(error))
        return True

    def _refresh(self) -> None:
        data = dashboard_data.fetch()
        self.history = data.history[-120:]

        self.ring.set_score(data.health_score)
        self.hero_title.set_text(f"État général : {data.health_label}")
        self.hero_sub.set_text(
            f"Score {data.health_score}/100 — {len(data.alerts)} alerte(s) active(s)"
            f" — source : {data.source}"
        )
        self.hero_reasons.set_text(" · ".join(data.health_reasons[:4]) or "Aucun facteur dégradant détecté.")

        self.card_mem.update(
            f"{data.memory.get('percent', 0):.0f} %",
            f"{data.memory.get('used_mb', 0)} Mio utilisés · "
            f"{data.memory.get('available_mb', 0)} Mio disponibles",
            [row.get("mem_percent", 0) for row in self.history],
        )
        swap_io = data.memory.get("swap_in_kbs", 0) + data.memory.get("swap_out_kbs", 0)
        self.card_swap.update(
            f"{data.memory.get('swap_percent', 0):.0f} %",
            f"{data.memory.get('swap_used_mb', 0)} / {data.memory.get('swap_total_mb', 0)} Mio"
            + (f" · {swap_io:.0f} Kio/s" if swap_io > 8 else ""),
            [row.get("swap_percent", 0) for row in self.history],
        )
        self.card_cpu.update(
            f"{data.cpu.get('percent', 0):.0f} %",
            f"charge {data.cpu.get('load1', 0)} · {data.cpu.get('freq_mhz', 0)} MHz"
            + (f" · {data.cpu.get('package_temp_c', 0):.0f} °C" if data.cpu.get("package_temp_c") else ""),
            [row.get("cpu_percent", 0) for row in self.history],
        )
        gpu = data.gpu
        gpu_detail = f"{gpu.get('driver', '?')} · Mesa {gpu.get('mesa_version', '?')}"
        if gpu.get("cur_freq_mhz"):
            gpu_detail += f" · {gpu.get('cur_freq_mhz')} MHz"
        self.card_gpu.update(
            f"{gpu.get('error_count', 0)} erreur(s)" if gpu.get("error_count") else "Stable",
            gpu_detail,
            [
                row.get("gpu_freq", 0) / max(1, gpu.get("max_freq_mhz") or 1) * 100
                for row in self.history
            ],
        )

        self._fill_temps(data)
        self._fill_displays(data)
        self._fill_apps(data)
        self._fill_alerts(data)
        self._fill_history(data)

        self.corrections_button.handler_block_by_func(self._on_corrections_toggled)
        self.corrections_button.set_active(bool(data.corrections_enabled))
        self.corrections_button.handler_unblock_by_func(self._on_corrections_toggled)

        self._ticks += 1
        if self._ticks == 1 or self._ticks % 3 == 0:
            # Les lignes de processus portent des boutons : on évite de les
            # reconstruire à chaque cycle pour ne pas gêner un clic.
            self.memory_panel.update(data)

        stamp = datetime.fromtimestamp(data.ts).strftime("%H:%M:%S")
        self.footer.set_text(
            f"Dernière mesure {stamp} · Linux Guardian consomme {data.self_rss_mb:.1f} Mio"
            f"{' · mode simulation' if data.dry_run else ''}"
        )

    def _fill_temps(self, data: dashboard_data.DashboardData) -> None:
        _clear(self.temps_box)
        cpu_temp = data.cpu.get("package_temp_c")
        gpu_temp = data.gpu.get("temperature_c")
        nvme_temp = data.disk.get("nvme_temp_c")
        fan = data.cpu.get("fan_rpm")
        chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        chips.set_homogeneous(True)
        for label, value in (
            ("CPU", f"{cpu_temp:.0f} °C" if cpu_temp else "n/d"),
            ("GPU", f"{gpu_temp:.0f} °C" if gpu_temp else "n/d"),
            ("SSD", f"{nvme_temp:.0f} °C" if nvme_temp else "n/d"),
            ("Ventilateur", f"{fan} tr/min" if fan else "n/d"),
        ):
            chip = Gtk.Label(label=f"{label}  {value}")
            chip.add_css_class("chip")
            chips.append(chip)
        self.temps_box.append(chips)
        if data.cpu.get("throttled"):
            warning = Gtk.Label(label=f"⚠️ Throttling : {data.cpu.get('throttle_reason', '')}", xalign=0)
            warning.add_css_class("severity-warning")
            warning.set_wrap(True)
            self.temps_box.append(warning)

    def _fill_displays(self, data: dashboard_data.DashboardData) -> None:
        _clear(self.displays_box)
        displays = data.displays
        summary = Gtk.Label(
            label=(
                f"{displays.get('enabled', 0)} actif(s) / {displays.get('connected', 0)} connecté(s)"
                f" · session {displays.get('session_type', '?')} ({displays.get('desktop', '?')})"
            ),
            xalign=0,
        )
        summary.set_wrap(True)
        self.displays_box.append(summary)
        for display in displays.get("displays", []):
            if display.get("status") != "connected":
                continue
            state = "actif" if display.get("enabled") else "désactivé"
            hz = f" · {display['refresh_hz']:.0f} Hz" if display.get("refresh_hz") else ""
            row = Gtk.Label(
                label=f"{display.get('connector')} — {display.get('resolution') or '?'} ({state}){hz}",
                xalign=0,
            )
            if not display.get("enabled"):
                row.add_css_class("muted")
            self.displays_box.append(row)
        for issue in displays.get("issues", [])[:3]:
            note = Gtk.Label(label=f"· {issue}", xalign=0)
            note.add_css_class("muted")
            note.set_wrap(True)
            self.displays_box.append(note)

    def _fill_apps(self, data: dashboard_data.DashboardData) -> None:
        _clear(self.apps_box)
        apps = [app for app in data.apps if app.get("app")][:6]
        if not apps:
            empty = Gtk.Label(label="Aucune application prioritaire en cours d'exécution.", xalign=0)
            empty.add_css_class("muted")
            self.apps_box.append(empty)
            return
        biggest = max(app.get("rss_mb", 1) for app in apps) or 1
        for app in apps:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            name = Gtk.Label(label=app.get("app", "?"), xalign=0)
            name.add_css_class("row-title")
            name.set_size_request(150, -1)
            bar = Gtk.LevelBar()
            bar.set_min_value(0)
            bar.set_max_value(1)
            bar.set_value(min(1.0, app.get("rss_mb", 0) / biggest))
            bar.set_hexpand(True)
            bar.set_valign(Gtk.Align.CENTER)
            value = Gtk.Label(
                label=f"{app.get('rss_mb', 0):.0f} Mio · {app.get('cpu_percent', 0):.0f} %"
                f" · {app.get('processes', 0)} proc.",
                xalign=1,
            )
            value.add_css_class("muted")
            row.append(name)
            row.append(bar)
            row.append(value)
            if app.get("unresponsive"):
                badge = Gtk.Label(label="ne répond plus")
                badge.add_css_class("severity-critical")
                row.append(badge)
            self.apps_box.append(row)

    def _fill_alerts(self, data: dashboard_data.DashboardData) -> None:
        _clear(self.alerts_box)
        if not data.alerts:
            ok = Gtk.Label(label="Toutes les ressources sont dans les seuils configurés.", xalign=0)
            ok.add_css_class("muted")
            self.alerts_box.append(ok)
            return
        for alert in data.alerts[:6]:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            head = Gtk.Label(label=f"{_severity_label(alert.get('severity', 'info'))}  {alert.get('message', '')}", xalign=0)
            head.add_css_class(f"severity-{alert.get('severity', 'info')}")
            head.set_wrap(True)
            box.append(head)
            recommendation = alert.get("recommendation")
            if recommendation:
                hint = Gtk.Label(label=f"→ {recommendation}", xalign=0)
                hint.add_css_class("muted")
                hint.set_wrap(True)
                box.append(hint)
            self.alerts_box.append(box)

    def _fill_history(self, data: dashboard_data.DashboardData) -> None:
        _clear(self.history_box)
        if data.incidents:
            for incident in data.incidents[:4]:
                state = "en cours" if not incident.get("ended") else f"clos {incident.get('ended')}"
                label = Gtk.Label(
                    label=f"{incident.get('started')} — {incident.get('summary')} ({state})", xalign=0
                )
                label.set_wrap(True)
                label.add_css_class("muted")
                self.history_box.append(label)
        else:
            none = Gtk.Label(label="Aucun incident critique enregistré.", xalign=0)
            none.add_css_class("muted")
            self.history_box.append(none)
        for action in data.actions[:3]:
            label = Gtk.Label(
                label=f"Action {action.get('name')} — {action.get('detail')} ({action.get('date')})",
                xalign=0,
            )
            label.set_wrap(True)
            label.add_css_class("muted")
            self.history_box.append(label)

    # --- actions ----------------------------------------------------------
    def _on_corrections_toggled(self, button: Gtk.ToggleButton) -> None:
        enabled = dashboard_data.set_corrections(button.get_active())
        self.hero_sub.set_text(
            "Corrections automatiques activées (actions bénignes uniquement)."
            if enabled
            else "Corrections automatiques désactivées immédiatement."
        )

    def _on_report(self, _button: Gtk.Button) -> None:
        try:
            path = dashboard_data.export_report("html")
        except Exception as error:  # noqa: BLE001
            self.hero_sub.set_text(f"Échec de génération du rapport : {error}")
            return
        self.hero_sub.set_text(f"Rapport HTML généré : {os.path.basename(path)}")
        self._open(path)

    def _open(self, path: str) -> None:
        from ..util import run

        run(["xdg-open", str(path)], timeout=5.0)


def _severity_label(severity: str) -> str:
    return {"critical": "⛔", "warning": "⚠️", "info": "ℹ️"}.get(severity, "·")


def _build_menu():
    """Menu principal du tableau de bord."""
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio

    menu = Gio.Menu()
    menu.append("Préférences…", "app.preferences")
    menu.append("Analyser avec l'IA…", "app.ai")
    menu.append("Annonces vocales", "app.voice")
    menu.append("Rapport JSON", "app.report-json")
    menu.append("Dossier des rapports", "app.open-reports")
    menu.append("Quitter", "app.quit")
    return menu


def _voice_is_enabled() -> bool:
    """État effectif des annonces vocales (sans instancier le lecteur)."""
    from .. import paths

    if (paths.state_dir() / "VOICE_DISABLED").exists():
        return False
    if (paths.state_dir() / "VOICE_ENABLED").exists():
        return True
    return bool(load_config().get("voice.enabled", False))


class GuardianApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=0)
        self.window: GuardianWindow | None = None

    def do_activate(self) -> None:
        if self.window is None:
            self.window = GuardianWindow(self)
        self.window.present()

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode("utf-8"))
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        self._build_actions()
        self.set_accels_for_action("app.preferences", ["<Primary>comma", "<Alt>p"])

    def _build_actions(self) -> None:
        from gi.repository import Gio

        def add(name: str, callback) -> None:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)

        def report_json(_action, _param) -> None:
            try:
                path = dashboard_data.export_report("json")
            except Exception as error:  # noqa: BLE001
                print(f"Échec du rapport JSON : {error}", file=sys.stderr)
                return
            print(f"Rapport JSON : {path}")

        def open_reports(_action, _param) -> None:
            from ..util import run

            paths.report_dir().mkdir(parents=True, exist_ok=True)
            run(["xdg-open", str(paths.report_dir())], timeout=5.0)

        def quit_app(_action, _param) -> None:
            self.quit()

        def open_preferences(_action, _param) -> None:
            if self.window is not None:
                self.window.open_preferences()

        def open_ai(_action, _param) -> None:
            if self.window is not None:
                self.window._open_ai_window()

        def toggle_voice(action, _param) -> None:
            from ..notifications import set_voice

            current = bool(action.get_state().get_boolean())
            enabled = set_voice(not current)
            action.set_state(GLib.Variant.new_boolean(enabled))
            if self.window is not None:
                self.window.hero_sub.set_text(
                    "Annonces vocales activées (alertes critiques uniquement)."
                    if enabled
                    else "Annonces vocales coupées."
                )

        voice_action = Gio.SimpleAction.new_stateful(
            "voice", None, GLib.Variant.new_boolean(_voice_is_enabled())
        )
        voice_action.connect("activate", toggle_voice)
        self.add_action(voice_action)

        add("preferences", open_preferences)
        add("ai", open_ai)
        add("report-json", report_json)
        add("open-reports", open_reports)
        add("quit", quit_app)


def main(argv: list[str] | None = None) -> int:
    """Point d'entrée du tableau de bord."""
    paths.ensure_dirs()
    app = GuardianApp()
    return app.run(argv or sys.argv[:1])
