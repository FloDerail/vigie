"""Panneaux « Mémoire » et « Système » du tableau de bord."""

from __future__ import annotations

from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .. import dictation, process_control  # noqa: E402
from ..util import human_mb  # noqa: E402


def _clear(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


def _card(title: str) -> tuple[Gtk.Box, Gtk.Box]:
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    card.add_css_class("metric-card")
    card.set_hexpand(True)
    label = Gtk.Label(label=title.upper(), xalign=0)
    label.add_css_class("card-title")
    card.append(label)
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    card.append(content)
    return card, content


def _meter(label: str, value_text: str) -> tuple[Gtk.Box, Gtk.LevelBar]:
    row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    name = Gtk.Label(label=label, xalign=0)
    name.set_hexpand(True)
    value = Gtk.Label(label=value_text, xalign=1)
    value.add_css_class("muted")
    head.append(name)
    head.append(value)
    bar = Gtk.LevelBar()
    bar.set_min_value(0)
    bar.set_max_value(100)
    bar.set_value(0)
    row.append(head)
    row.append(bar)
    row.value_label = value  # type: ignore[attr-defined]
    return row, bar


class MemoryPanel(Gtk.Box):
    """Vue détaillée de la mémoire : répartition, applications, arrêt manuel."""

    def __init__(self, on_terminate: Callable[[int, str, bool], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.set_margin_top(20)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)
        self._on_terminate = on_terminate

        breakdown_card, self.breakdown = _card("Répartition de la mémoire")
        self.row_used, self.bar_used = _meter("Mémoire utilisée", "—")
        self.row_swap, self.bar_swap = _meter("Swap (mémoire d'échange)", "—")
        self.breakdown.append(self.row_used)
        self.breakdown.append(self.row_swap)

        self.cache_note = Gtk.Label(label="", xalign=0)
        self.cache_note.add_css_class("muted")
        self.cache_note.set_wrap(True)
        self.breakdown.append(self.cache_note)

        # Qui occupe réellement le swap : la seule information actionnable.
        self.swap_note = Gtk.Label(label="", xalign=0)
        self.swap_note.add_css_class("muted")
        self.swap_note.set_wrap(True)
        self.breakdown.append(self.swap_note)
        self.append(breakdown_card)

        process_card, self.process_box = _card("Applications et processus les plus gourmands")
        self.process_hint = Gtk.Label(
            label=(
                "« Terminer » envoie SIGTERM : l'application peut sauvegarder son travail. "
                "« Forcer » envoie SIGKILL : arrêt immédiat, données non sauvegardées perdues."
            ),
            xalign=0,
        )
        self.process_hint.add_css_class("muted")
        self.process_hint.set_wrap(True)
        self.process_box.append(self.process_hint)
        self.rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.process_box.append(self.rows_box)
        self.append(process_card)

        free_card, free_box = _card("Libérer de la mémoire sans risque")
        free_text = Gtk.Label(
            label=(
                "Le cache de pages n'est pas de la mémoire perdue : Linux le rend "
                "instantanément aux applications. Vider les caches (drop_caches) dégrade "
                "les performances, c'est pourquoi Linux Guardian ne le fait jamais.\n\n"
                "Ce qui aide réellement : fermer des onglets ou des applications inutilisées "
                "via la liste ci-dessus, puis — avec votre accord — ajouter zram ou "
                "agrandir le swap (modification système, décidée par vous)."
            ),
            xalign=0,
        )
        free_text.set_wrap(True)
        free_text.add_css_class("muted")
        free_box.append(free_text)
        self.append(free_card)

    # --- mise à jour ------------------------------------------------------
    def update(self, data: Any) -> None:
        memory = data.memory
        total = memory.get("total_mb") or 1
        used = memory.get("used_mb") or 0
        available = memory.get("available_mb") or 0
        swap_total = memory.get("swap_total_mb") or 0
        swap_used = memory.get("swap_used_mb") or 0

        self.bar_used.set_value(min(100.0, memory.get("percent", 0)))
        self.row_used.value_label.set_text(  # type: ignore[attr-defined]
            f"{human_mb(used)} / {human_mb(total)} ({memory.get('percent', 0):.0f} %)"
        )
        swap_percent = (swap_used / swap_total * 100) if swap_total else 0.0
        self.bar_swap.set_value(min(100.0, swap_percent))
        self.row_swap.value_label.set_text(  # type: ignore[attr-defined]
            f"{human_mb(swap_used)} / {human_mb(swap_total)} ({swap_percent:.0f} %)"
        )

        cached = memory.get("reclaimable_mb") or memory.get("cached_mb") or 0
        swap_io = (memory.get("swap_in_kbs", 0) or 0) + (memory.get("swap_out_kbs", 0) or 0)
        note = (
            f"Disponible pour les applications : {human_mb(available)} · "
            f"cache réutilisable : {human_mb(cached)}"
        )
        if swap_io > 64:
            note += f" · échanges en cours : {swap_io:.0f} Kio/s (signal de tension mémoire)"
        self.cache_note.set_text(note)

        self.swap_note.set_text(self._swap_detail(swap_percent))

        self._fill_processes(data.processes)

    def _swap_detail(self, swap_percent: float) -> str:
        """Applications présentes dans le swap, et pourquoi le vider n'aide pas."""
        if swap_percent < 1:
            return ""
        from ..swap import consumers, plan_drain

        top = consumers(limit=3)
        if not top:
            return ""
        detail = " · ".join(f"{consumer.name} {human_mb(consumer.swap_mb)}" for consumer in top)
        plan = plan_drain()
        verdict = (
            "vidage possible une fois de la RAM libérée"
            if plan.allowed
            else "vidage déconseillé maintenant (RAM disponible insuffisante)"
        )
        return (
            f"Dans le swap : {detail}. Vider le swap ne crée pas de mémoire : les pages "
            f"reviennent en RAM — {verdict}. « linux-guardian swap » détaille zram et le "
            "plafond de swap par application."
        )

    def _fill_processes(self, processes: list[dict[str, Any]]) -> None:
        _clear(self.rows_box)
        if not processes:
            empty = Gtk.Label(label="Aucun processus mesuré.", xalign=0)
            empty.add_css_class("muted")
            self.rows_box.append(empty)
            return

        biggest = max((process.get("rss_mb") or 0) for process in processes) or 1
        for process in processes:
            pid = int(process.get("pid") or 0)
            name = process.get("app") or process.get("name") or f"PID {pid}"
            allowed, reason = process_control.can_terminate(pid, process.get("app", "") or "")

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            label = Gtk.Label(label=f"{name[:26]}", xalign=0)
            label.set_size_request(190, -1)
            label.set_tooltip_text(f"PID {pid} · {process.get('status', '?')} · {process.get('cmd_hint', '') or name}")
            row.append(label)

            bar = Gtk.LevelBar()
            bar.set_min_value(0)
            bar.set_max_value(1)
            bar.set_value(min(1.0, (process.get("rss_mb") or 0) / biggest))
            bar.set_hexpand(True)
            bar.set_valign(Gtk.Align.CENTER)
            row.append(bar)

            value = Gtk.Label(
                label=f"{process.get('rss_mb', 0):.0f} Mio · {process.get('cpu_percent', 0):.0f} %",
                xalign=1,
            )
            value.add_css_class("muted")
            value.set_size_request(130, -1)
            row.append(value)

            terminate = Gtk.Button(label="Terminer")
            terminate.add_css_class("flat")
            terminate.set_sensitive(allowed)
            if not allowed:
                terminate.set_tooltip_text(reason)
            else:
                terminate.connect("clicked", lambda _b, p=pid, n=name: self._on_terminate(p, n, False))
            row.append(terminate)

            force = Gtk.Button(label="Forcer")
            force.add_css_class("destructive-action")
            force.set_sensitive(allowed)
            if not allowed:
                force.set_tooltip_text(reason)
            else:
                force.connect("clicked", lambda _b, p=pid, n=name: self._on_terminate(p, n, True))
            row.append(force)

            self.rows_box.append(row)


class SystemPanel(Gtk.Box):
    """Vue « Système » : mises à jour, entretien, dictée vocale."""

    def __init__(
        self,
        on_check_updates: Callable[[], None],
        on_open_updates: Callable[[], None],
        on_maintenance: Callable[[str], None],
        on_dictate: Callable[[], None],
        on_ai: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.set_margin_top(20)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        # --- mises à jour ---
        updates_card, updates_box = _card("Mises à jour disponibles")
        self.updates_status = Gtk.Label(
            label="Non vérifié. Linux Guardian ne liste que les mises à jour : il n'installe rien.",
            xalign=0,
        )
        self.updates_status.add_css_class("muted")
        self.updates_status.set_wrap(True)
        updates_box.append(self.updates_status)

        updates_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.check_button = Gtk.Button(label="Vérifier maintenant")
        self.check_button.connect("clicked", lambda _b: on_check_updates())
        updates_actions.append(self.check_button)
        self.open_updates_button = Gtk.Button(label="Ouvrir le gestionnaire GNOME")
        self.open_updates_button.add_css_class("flat")
        self.open_updates_button.connect("clicked", lambda _b: on_open_updates())
        updates_actions.append(self.open_updates_button)
        updates_box.append(updates_actions)

        self.updates_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        updates_box.append(self.updates_box)
        self.append(updates_card)

        # --- entretien ---
        maintenance_card, maintenance_box = _card("Entretien sans risque")
        maintenance_text = Gtk.Label(
            label=(
                "Ces actions ne touchent qu'aux fichiers de Linux Guardian : "
                "temporaires, historique, journaux. Aucune donnée personnelle."
            ),
            xalign=0,
        )
        maintenance_text.add_css_class("muted")
        maintenance_text.set_wrap(True)
        maintenance_box.append(maintenance_text)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for label, action in (
            ("Nettoyer les temporaires", "purge_own_temp"),
            ("Élaguer l'historique", "prune_own_database"),
            ("Réduire ma mémoire", "gc_self"),
            ("Rapport diagnostic", "collect_diagnostics"),
        ):
            button = Gtk.Button(label=label)
            button.add_css_class("flat")
            button.connect("clicked", lambda _b, a=action: on_maintenance(a))
            buttons.append(button)
        maintenance_box.append(buttons)

        self.maintenance_status = Gtk.Label(label="", xalign=0)
        self.maintenance_status.add_css_class("muted")
        self.maintenance_status.set_wrap(True)
        maintenance_box.append(self.maintenance_status)
        self.append(maintenance_card)

        # --- dictée ---
        dictation_card, dictation_box = _card("Dictée vocale (parole → texte, locale)")
        self.dictation_status = Gtk.Label(label="", xalign=0)
        self.dictation_status.set_wrap(True)
        self.dictation_status.add_css_class("muted")
        dictation_box.append(self.dictation_status)

        dictation_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.dictate_button = Gtk.Button(label="Dicter 8 secondes")
        self.dictate_button.connect("clicked", lambda _b: on_dictate())
        dictation_actions.append(self.dictate_button)

        ai_button = Gtk.Button(label="Analyser avec l'IA…")
        ai_button.add_css_class("flat")
        ai_button.connect("clicked", lambda _b: on_ai())
        dictation_actions.append(ai_button)
        dictation_box.append(dictation_actions)
        self.append(dictation_card)

        self.refresh_dictation(None)

    # --- états ------------------------------------------------------------
    def set_updates_checking(self, running: bool) -> None:
        self.check_button.set_sensitive(not running)
        self.check_button.set_label("Vérification…" if running else "Vérifier maintenant")

    def set_updates(self, report: Any) -> None:
        _clear(self.updates_box)
        if report is None:
            self.updates_status.set_text("Vérification impossible.")
            return
        if not report.entries:
            self.updates_status.set_text(
                "Tout est à jour." + (f" ({'; '.join(report.errors)})" if report.errors else "")
            )
            return
        counts = report.by_source()
        detail = ", ".join(f"{count} {source}" for source, count in counts.items())
        self.updates_status.set_text(
            f"{report.count} mise(s) à jour disponible(s) — {detail}. "
            "Aucune installation n'est effectuée par Linux Guardian."
        )
        for entry in report.entries[:10]:
            row = Gtk.Label(
                label=f"{entry.source:<8} {entry.name}  →  {entry.version or '?'}",
                xalign=0,
            )
            row.add_css_class("muted")
            self.updates_box.append(row)
        if report.count > 10:
            more = Gtk.Label(label=f"… et {report.count - 10} autre(s)", xalign=0)
            more.add_css_class("muted")
            self.updates_box.append(more)

    def set_maintenance(self, text: str) -> None:
        self.maintenance_status.set_text(text)

    def refresh_dictation(self, config: Any) -> None:
        state = dictation.describe_state(config)
        if state["ready"]:
            engines = ", ".join(state["engines"])  # type: ignore[arg-type]
            self.dictation_status.set_text(
                f"Prêt : capture {state['capture']}, moteur {engines}. "
                "L'audio reste sur la machine et le fichier est effacé après transcription."
            )
            self.dictate_button.set_sensitive(True)
        else:
            hint = str(state["hint"]).splitlines()
            message = (
                f"Capture micro : {state['capture'] or 'aucune'}. "
                f"Moteurs installés : {', '.join(state['engines']) or 'aucun'}.\n"
                + (hint[1] if len(hint) > 1 else hint[0] if hint else "")
            )
            self.dictation_status.set_text(message)
            self.dictate_button.set_sensitive(False)
