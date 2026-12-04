"""Interface en ligne de commande de Vigie."""

from __future__ import annotations

import argparse
import json
import sys
import time

from . import __version__, paths
from .config import load_config
from .daemon import Daemon, read_state, setup_logging, state_age
from .database import Database
from .recovery.actions import ActionContext, SAFE_ACTIONS, enabled_safe_actions
from .util import human_mb, iso

SEVERITY_MARK = {"critical": "⛔", "warning": "⚠️ ", "info": "ℹ️ "}


# --- commandes -------------------------------------------------------------
def cmd_status(_args: argparse.Namespace) -> int:
    state = read_state()
    age = state_age(state)
    if state and age < 30:
        _print_state(state, age)
        return 0

    print("Le démon ne publie pas d'état récent ; mesure directe en cours…\n")
    from .monitoring.engine import MonitorEngine

    config = load_config()
    snapshot = MonitorEngine(config).collect()
    memory = snapshot.memory
    cpu = snapshot.cpu
    print(f"Santé du système : {snapshot.health_label} ({snapshot.health_score}/100)")
    for reason in snapshot.health_reasons:
        print(f"  · {reason}")
    print()
    print(f"Mémoire   : {memory.percent:5.1f} % — {human_mb(memory.used_mb)} / {human_mb(memory.total_mb)}"
          f" ({human_mb(memory.available_mb)} disponibles)")
    print(f"Swap      : {memory.swap_percent:5.1f} % — {human_mb(memory.swap_used_mb)} / {human_mb(memory.swap_total_mb)}"
          f" ({memory.swap_in_kbs + memory.swap_out_kbs:.0f} Kio/s)")
    print(f"CPU       : {cpu.percent:5.1f} % — charge {cpu.load1:.2f}"
          + (f", {cpu.package_temp_c:.0f} °C" if cpu.package_temp_c else ""))
    print(f"GPU       : {snapshot.gpu.model} — pilote {snapshot.gpu.driver}, Mesa {snapshot.gpu.mesa_version}")
    print(f"Écrans    : {snapshot.displays.enabled_count} actif(s) / {snapshot.displays.connected_count} connecté(s)"
          f" — session {snapshot.displays.session_type}")
    print(f"Disque    : {snapshot.disk.free_gb:.0f} Gio libres ({snapshot.disk.free_percent:.0f} %),"
          f" IO {snapshot.disk.read_mbs + snapshot.disk.write_mbs:.1f} Mio/s")
    print("\nApplications les plus gourmandes :")
    for group in snapshot.groups[:6]:
        print(f"  {group.app:<18} {group.rss_mb:8.0f} Mio  {group.cpu_percent:5.1f} %  "
              f"{group.processes} processus")
    return 0


def _print_state(state: dict, age: float) -> None:
    snapshot = state.get("snapshot", {})
    memory = snapshot.get("memory", {})
    cpu = snapshot.get("cpu", {})
    health = state.get("health", {})
    print(f"Vigie {state.get('version')} — état publié il y a {age:.0f} s (PID {state.get('pid')})")
    print(f"Corrections : {'activées' if state.get('corrections_enabled') else 'désactivées'}"
          f"{' (simulation)' if state.get('dry_run') else ''}")
    print(f"Surveillance : {state.get('interval')} s (rapide {state.get('fast_interval')} s),"
          f" consommation propre {state.get('self_rss_mb')} Mio")
    from .notifications import build_speaker

    speaker = build_speaker(load_config())
    print(
        f"Voix         : {'activée' if speaker.active else 'désactivée'}"
        f" (seuil {speaker.min_severity}, français)"
    )
    print()
    print(f"Santé      : {health.get('label', '?')} ({health.get('score', 0)}/100)")
    for reason in health.get("reasons", [])[:6]:
        print(f"  · {reason}")
    print()
    print(f"Mémoire    : {memory.get('percent', 0):5.1f} % — {memory.get('used_mb', 0)} Mio utilisés,"
          f" {memory.get('available_mb', 0)} Mio disponibles")
    print(f"Swap       : {memory.get('swap_percent', 0):5.1f} % — {memory.get('swap_used_mb', 0)} Mio"
          f" ({memory.get('swap_in_kbs', 0) + memory.get('swap_out_kbs', 0):.0f} Kio/s)")
    print(f"CPU        : {cpu.get('percent', 0):5.1f} % — charge {cpu.get('load1', 0)}")
    alerts = state.get("alerts", [])
    print()
    if alerts:
        print("Alertes en cours :")
        for alert in alerts[:8]:
            print(f"  {SEVERITY_MARK.get(alert['severity'], '·')} {alert['message']}")
    else:
        print("Aucune alerte active.")


def cmd_watch(args: argparse.Namespace) -> int:
    config = load_config()
    if args.dry_run:
        config.set("protection.dry_run", True)
    if args.interval:
        config.set("general.interval_seconds", float(args.interval))
    daemon = Daemon(config=config, verbose=args.verbose)
    return daemon.run()


def cmd_check(_args: argparse.Namespace) -> int:
    """Audit de compatibilité (lecture seule)."""
    from .diagnostics.report import collect_profile
    from .monitoring.displays import DisplaysWatcher
    from .monitoring.gpu import GpuWatcher

    profile = collect_profile()
    gpu = GpuWatcher().detect()
    displays = DisplaysWatcher().detect()

    print(f"Vigie {__version__} — audit de compatibilité\n")
    checks: list[tuple[str, bool, str]] = []
    checks.append(("Python 3.11+", sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}"))
    try:
        import psutil

        checks.append(("psutil", True, f"version {psutil.__version__}"))
    except ImportError:
        checks.append(("psutil", False, "module absent (sudo apt install python3-psutil)"))
    checks.append(("SQLite", True, f"{__import__('sqlite3').sqlite_version}"))
    checks.append(("Session Wayland/X11", True, f"{displays.session_type} — {profile.desktop}"))
    checks.append(("Pilote graphique xe/i915", gpu.driver in {"xe", "i915"}, f"{gpu.driver} ({gpu.pci_id})"))
    checks.append(("Mesa", bool(gpu.mesa_version), gpu.mesa_version))
    checks.append(("Écrans détectés", displays.connected_count > 0,
                   f"{displays.connected_count} connecté(s), {displays.enabled_count} actif(s)"))

    for tool in ("journalctl", "notify-send", "sensors"):
        import shutil

        found = shutil.which(tool)
        checks.append((f"Outil {tool}", bool(found), found or "absent (facultatif)"))

    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401

        checks.append(("GTK 4 + libadwaita (tableau de bord)", True, "disponibles"))
    except (ImportError, ValueError):
        checks.append(("GTK 4 + libadwaita (tableau de bord)", False,
                       "sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"))

    width = max(len(label) for label, _, _ in checks)
    for label, ok, detail in checks:
        mark = "✅" if ok else "⚠️ "
        print(f"{mark} {label.ljust(width)}  {detail}")

    print()
    print(f"Système    : {profile.distribution}, noyau {profile.kernel}")
    print(f"Processeur : {profile.cpu}")
    print(f"Mémoire    : {profile.memory_total_gb} Go — swap {profile.swap_total_gb} Go")
    if gpu.notes:
        for note in gpu.notes:
            print(f"Note GPU   : {note}")
    for issue in displays.issues:
        print(f"Affichage  : {issue}")
    return 0 if all(ok for label, ok, _ in checks if "facultatif" not in label and "absent" not in label) else 1


def cmd_events(args: argparse.Namespace) -> int:
    database = Database()
    try:
        events = database.recent_events(limit=args.limit, min_severity=args.severity)
        if not events:
            print("Aucun événement enregistré.")
            return 0
        for event in events:
            mark = SEVERITY_MARK.get(event.severity, "·")
            print(f"{mark} {iso(event.ts)}  [{event.category}] {event.message}")
            if event.recommendation:
                print(f"    → {event.recommendation}")
    finally:
        database.close()
    return 0


def cmd_timeline(args: argparse.Namespace) -> int:
    from .diagnostics import build_timeline

    database = Database()
    try:
        timeline = build_timeline(database, minutes=args.minutes)
    finally:
        database.close()
    if not timeline.entries:
        print(f"Aucun événement sur les {args.minutes} dernières minutes.")
        return 0
    print(f"Chronologie des {args.minutes} dernières minutes :\n")
    for entry in timeline.entries:
        mark = SEVERITY_MARK.get(entry.severity, "·")
        suffix = f" (×{entry.occurrences})" if entry.occurrences > 1 else ""
        print(f"{entry.time_label} {mark} [{entry.category}/{entry.source}] {entry.text[:160]}{suffix}")
    print("\nRépartition :", json.dumps(timeline.summary_by_category(), ensure_ascii=False))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from .diagnostics.report import generate_report

    path = generate_report(hours=args.hours, fmt=args.format)
    print(f"Rapport généré : {path}")
    if args.open:
        from .util import run

        run(["xdg-open", str(path)], timeout=5.0)
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    """Mode simulation : montre ce qui serait fait, sans rien modifier."""
    config = load_config()
    print("Mode simulation (DRY RUN) — aucune modification ne sera effectuée.\n")
    print("Configuration effective :")
    print(f"  intervalle {config.normal_interval} s / rapide {config.fast_interval} s,"
          f" échantillon {config.sample_interval} s")
    print(f"  corrections automatiques : {'activées' if config.corrections_allowed else 'désactivées'}"
          f"{' (fichier de coupure présent)' if not config.corrections_allowed else ''}")
    print(f"  mode simulation : {'oui' if config.dry_run else 'non'}")
    print(f"  applications suivies : {', '.join(config.watchlist) or 'aucune'}")
    from .notifications import build_speaker

    speaker = build_speaker(config)
    print(
        f"  annonces vocales : {'activées' if speaker.active else 'désactivées'}"
        f" (seuil {speaker.min_severity}, {'spd-say disponible' if speaker.available else 'spd-say absent'})"
    )
    print(f"  protégées (jamais fermées) : {', '.join(map(str, config.get('recovery.never_auto_restart', [])))}")
    print(f"  confirmation obligatoire : {', '.join(map(str, config.get('recovery.require_confirmation', [])))}")
    print()
    print("Actions de niveau 2 qui seraient exécutées :")
    context = ActionContext(config=config, dry_run=True)
    for name in enabled_safe_actions(config):
        action = SAFE_ACTIONS.get(name)
        if action is None:
            continue
        outcome = action(context)
        print(f"  · {outcome.detail}")
    print()
    print("Actions exclues par conception : drop_caches, kill de processus gourmands,")
    print("fermeture forcée d'applications, redémarrage GNOME/Wayland/pilote, nettoyage système.")
    return 0


def cmd_disable_corrections(_args: argparse.Namespace) -> int:
    paths.ensure_dirs()
    flag = paths.corrections_flag()
    flag.write_text(f"Corrections automatiques désactivées le {iso(time.time())}\n", encoding="utf-8")
    print(f"Corrections automatiques désactivées ({flag}).")
    print("Le démon applique ce changement dès le prochain cycle ; aucune action ne sera exécutée.")
    return 0


def cmd_enable_corrections(_args: argparse.Namespace) -> int:
    flag = paths.corrections_flag()
    if flag.exists():
        flag.unlink()
    print("Corrections automatiques réactivées (actions bénignes uniquement).")
    return 0


def cmd_dashboard(_args: argparse.Namespace) -> int:
    from .dashboard.app import main as dashboard_main

    return dashboard_main()


def cmd_processes(args: argparse.Namespace) -> int:
    """Liste les processus les plus gourmands, avec leur mémoire proportionnelle."""
    from .config import load_config
    from .monitoring.engine import MonitorEngine
    from .process_control import can_terminate

    config = load_config()
    snapshot = MonitorEngine(config).collect()
    print(f"{'PID':>7}  {'APPLICATION':<20} {'MÉMOIRE':>9} {'CPU':>5}  {'ÉTAT':<10} TERMINABLE")
    for process in snapshot.processes[: args.limit]:
        allowed, reason = can_terminate(process.pid)
        mark = "oui" if allowed else f"non ({reason[:38]})"
        name = (process.app or process.name)[:20]
        print(
            f"{process.pid:>7}  {name:<20} {process.rss_mb:>7.0f} Mio {process.cpu_percent:>4.0f}%  "
            f"{process.status:<10} {mark}"
        )
    print("\nArrêt : vigie kill <PID>            (SIGTERM, l'application peut sauvegarder)")
    print("        vigie kill <PID> --force     (SIGKILL, arrêt immédiat)")
    return 0


def cmd_kill(args: argparse.Namespace) -> int:
    """Arrête un processus ; par défaut, montre seulement ce qui serait fait."""
    from .database import Database
    from .process_control import terminate

    force = bool(args.force)
    apply = bool(args.yes) and not args.dry_run
    result = terminate(args.pid, force=force, dry_run=not apply)
    database = Database()
    try:
        database.add_action(
            name="kill_process",
            target=str(args.pid),
            success=result.ok,
            detail=result.detail,
            dry_run=result.dry_run,
        )
    finally:
        database.close()

    print(f"{result.detail}")
    if result.dry_run:
        print("\nSimulation : rien n'a été envoyé. Pour agir réellement :")
        print(f"  vigie kill {args.pid}" + (" --force" if force else "") + " --yes")
    return 0 if result.ok else 1


def cmd_updates(args: argparse.Namespace) -> int:
    """Liste les mises à jour disponibles ; n'installe jamais rien."""
    import json as json_module

    from .updates import check_updates, update_hint

    report = check_updates()
    if args.json:
        print(json_module.dumps(report.as_dict(), ensure_ascii=False, indent=1))
        return 0

    if not report.entries:
        print("Aucune mise à jour disponible." + (f" ({'; '.join(report.errors)})" if report.errors else ""))
        return 0

    print(f"{report.count} mise(s) à jour disponible(s) : {report.by_source()}\n")
    current_source = ""
    for entry in report.entries:
        if entry.source != current_source:
            current_source = entry.source
            print(f"[{current_source}]")
        version = entry.version or "?"
        suffix = f" (installé : {entry.current})" if entry.current else ""
        print(f"  {entry.name:<40} → {version}{suffix}")
        limit = 40
        if entry.name and len(entry.name) > limit:
            print(" " * 6 + entry.name)
    print("\nVigie n'installe aucune mise à jour et ne demande aucun privilège.")
    print("Gestionnaire GNOME : gnome-software --mode=updates")
    for source in report.by_source():
        hint = update_hint(source)
        if hint:
            print(f"  {source:<8} {hint}")
    if report.errors:
        print(f"\nNotes : {'; '.join(report.errors)}")
    return 0


def cmd_free(args: argparse.Namespace) -> int:
    """Libère ce qui peut l'être sans risque, puis explique la mémoire réellement utilisée."""
    from .recovery import RecoveryManager
    from .util import human_mb
    from .monitoring.engine import MonitorEngine

    config = load_config()
    if args.dry_run:
        config.set("protection.dry_run", True)
    database = Database()
    try:
        manager = RecoveryManager(config, database)
        outcomes = manager.maintenance(force=True)
    finally:
        database.close()

    print("Actions d'entretien :")
    for outcome in outcomes:
        print(f"  · {outcome.detail}")
    if not outcomes:
        print("  (aucune action activée)")

    snapshot = MonitorEngine(config).collect()
    memory = snapshot.memory
    print("\nMémoire :")
    print(f"  utilisée        {human_mb(memory.used_mb)} sur {human_mb(memory.total_mb)} ({memory.percent:.0f} %)")
    print(f"  disponible      {human_mb(memory.available_mb)}")
    print(f"  cache/buffers   {human_mb(memory.reclaimable_mb)} — déjà réutilisable, ne pas « vider »")
    print(f"  swap            {human_mb(memory.swap_used_mb)} sur {human_mb(memory.swap_total_mb)}")
    print(
        "\nÀ savoir : le cache de pages n'est pas de la mémoire perdue, il est rendu "
        "instantanément aux applications. Vider les caches (drop_caches) dégrade les "
        "performances et n'est donc jamais fait automatiquement."
    )
    print("Leviers réels : fermer des onglets, arrêter les applications inutilisées,")
    print("et — avec votre accord — ajouter zram ou agrandir le swap.")
    return 0


def cmd_blackbox(args: argparse.Namespace) -> int:
    """Boîte noire anti-gel : état, contenu et rapport du dernier gel."""
    import json as _json

    from . import blackbox
    from .config import load_config

    config = load_config()
    if args.enable or args.disable:
        from .settings import apply, parse_assignments

        values, parse_errors = parse_assignments(
            [f"blackbox.enabled={'true' if args.enable else 'false'}"]
        )
        if parse_errors:
            print(" ; ".join(parse_errors))
            return 1
        modified, errors, _path = apply(values, config)
        if errors:
            print(" ; ".join(errors))
            return 1
        print(
            "Boîte noire activée." if args.enable else "Boîte noire désactivée (plus d'instantanés écrits)."
        )
        print("Redémarrage du service nécessaire : vigie settings --restart" if modified else "")
        return 0

    if args.report:
        rapport = blackbox.freeze_report(float(config.get("blackbox.gap_seconds", 90) or 90))
        if rapport is None:
            print("Aucun gel retrouvé dans la boîte noire : le journal est continu.")
            return 0
        if args.json:
            print(_json.dumps(rapport, ensure_ascii=False, indent=2))
            return 0
        gel = rapport["gel"]
        print("Gel le plus récent retrouvé dans la boîte noire")
        print(f"  Dernier instantané : {gel['dernier_instant']}")
        print(f"  Reprise            : {gel['reprise']}")
        print(f"  Silence            : {gel['durée_sans_journal_s'] // 60} min {gel['durée_sans_journal_s'] % 60} s")
        etat = gel["état_au_moment_du_gel"]
        print(
            f"  État à cet instant : mémoire {etat.get('mem_pct')} %, "
            f"{etat.get('avail_mb')} Mio disponibles, swap {etat.get('swap_pct')} %, "
            f"pression mémoire {etat.get('psi_mem')}, IO {etat.get('psi_io')}, "
            f"charge {etat.get('load')}"
        )
        avant = rapport["minutes_avant"]
        print()
        print("Les 30 minutes qui précèdent")
        for cle in ("instantanés", "début", "fin", "mémoire_max_%", "mémoire_disponible_min_Mio",
                    "swap_max_%", "pression_mémoire_max", "pression_io_max"):
            if cle in avant:
                print(f"  {cle:28} {avant[cle]}")
        if avant.get("applications"):
            print(f"  {'applications':28} {', '.join(avant['applications'])}")
        return 0

    if args.tail:
        for item in blackbox.read_records(limit=args.tail):
            print(_json.dumps(item, ensure_ascii=False))
        return 0

    etat = blackbox.status(config)
    if args.json:
        print(_json.dumps(etat, ensure_ascii=False, indent=2))
        return 0
    print("Boîte noire anti-gel")
    print(f"  Activée        : {'oui' if etat['activé'] else 'non'}")
    print(f"  Intervalle     : {etat['intervalle_s']:g} s ({etat['taille_max_Mio']:g} Mio max, 2 fichiers)")
    print(f"  Fichier        : {etat['fichier']} ({etat['taille_Kio']} Kio)")
    print(f"  Instantanés    : {etat['instantanés']} (dernier : {etat['dernier']})")
    print(f"  Gel détecté    : {'oui' if etat['gel_détecté'] else 'aucun'}")
    if etat["gel_détecté"]:
        print("  Rapport        : vigie blackbox --report")
    return 0


def cmd_swap(args: argparse.Namespace) -> int:
    """Diagnostic du swap : qui l'occupe, faut-il le vider, que faire durablement."""
    from .swap import advice, consumers, drain, plan_drain, read_status

    status = read_status()
    print("Swap :")
    print(
        f"  occupation      {human_mb(status.used_mb)} sur {human_mb(status.total_mb)} "
        f"({status.percent:.0f} %)"
    )
    print(f"  RAM disponible  {human_mb(status.ram_available_mb)} sur {human_mb(status.ram_total_mb)}")
    print(f"  swappiness      {status.swappiness}")
    for device in status.devices:
        kind = "zram (compressé)" if device.zram else device.kind
        print(
            f"  appareil        {device.filename} — {kind}, "
            f"{human_mb(device.used_mb)} sur {human_mb(device.size_mb)}"
        )

    top = consumers(limit=int(args.consumers or 8))
    if top:
        print("\nApplications dont les pages sont dans le swap :")
        for consumer in top:
            print(f"  {consumer.swap_mb:8.0f} Mio  {consumer.name} ({consumer.pids} processus)")
    else:
        print("\nAucune application ne détient de pages dans le swap actuellement.")

    plan = plan_drain(status)
    print("\nVidage du swap :")
    verdict = "possible" if plan.allowed else "refusé"
    print(f"  {verdict} — {plan.reason}")
    for command_parts in plan.commands:
        print(f"  commande        {' '.join(command_parts)}")
    print("  rappel          vider le swap ne rend pas la mémoire : il faut ensuite de la RAM libre")

    if args.drain:
        result = drain(plan, confirmed=bool(args.yes), dry_run=not args.yes)
        print(f"\nRésultat : {result.detail}")
        if not result.dry_run and result.ok:
            print(f"  swap {result.before_percent:.0f} % → {result.after_percent:.0f} %")

    if args.advice or args.drain or not args.quiet:
        print("\nQue faire durablement :")
        for line in advice(status, top):
            print(f"  · {line}")
    return 0 if (not args.drain or plan.allowed) else 1


def cmd_settings(args: argparse.Namespace) -> int:
    """Affiche ou modifie les réglages (voix, dictée, seuils, protection, IA)."""
    from . import settings as settings_mod

    config = load_config()

    if args.json:
        print(json.dumps(settings_mod.current(config), indent=2, ensure_ascii=False))
        return 0

    if not args.set:
        for line in settings_mod.describe(config):
            print(line.rstrip())
        print("Modifier : vigie settings --set voice.enabled=true")
        return 0

    values, errors = settings_mod.parse_assignments(args.set)
    if errors:
        for error in errors:
            print(error)
        return 2
    modified, problems, path = settings_mod.apply(values, config)
    if problems:
        print("Réglages refusés (aucune modification) :")
        for problem in problems:
            print(f"  · {problem}")
        return 2
    if not modified:
        print("Aucun changement : les valeurs demandées sont déjà en place.")
        return 0

    print(f"Enregistré dans {path} :")
    for key, (before, after) in modified.items():
        print(f"  · {settings_mod.BY_KEY[key].label} : {before} → {after}")

    if args.restart:
        ok, detail = settings_mod.restart_daemon()
        print(("Service : " if ok else "Service (échec) : ") + detail)
    else:
        print("Le service relit sa configuration au redémarrage : vigie settings --restart")
    return 0


def cmd_shortcut(args: argparse.Namespace) -> int:
    """Gère le raccourci clavier de dictée : installer, changer, diagnostiquer."""
    from . import shortcuts

    if args.remove:
        ok, detail = shortcuts.remove()
        print(detail)
        return 0 if ok else 1

    if args.suggestions:
        print("Combinaisons proposées :")
        for binding, label, note in shortcuts.SUGGESTIONS:
            taken = shortcuts.conflicts(binding)
            state = f"pris : {', '.join(taken[:2])}" if taken else "libre"
            print(f"  {label:22s} {binding:22s} {state}{' — ' + note if note else ''}")
        return 0

    if args.check:
        cleaned, error = shortcuts.validate_binding(args.check)
        if error:
            print(f"Combinaison refusée : {error}")
            return 2
        taken = shortcuts.conflicts(cleaned)
        print(f"{cleaned} : " + (f"déjà utilisé par {', '.join(taken[:3])}" if taken else "libre"))
        return 0 if not taken else 1

    if args.diagnose:
        for line in shortcuts.diagnose():
            print(line)
        return 0

    if args.auto:
        print("Recherche d'une combinaison réellement capturable (quelques secondes)…")
        binding, detail = shortcuts.pick_available()
        print(detail if binding else f"aucune combinaison libre : {detail}")
        return 0 if binding else 1

    wanted = args.set or (args.binding if args.install else "")
    if not wanted:
        current = shortcuts.state()
        print(f"Raccourci installé : {'oui' if current.installed else 'non'}")
        if current.installed:
            print(f"  combinaison : {current.binding}")
            print(f"  commande    : {current.command}")
        print("\nChanger   : vigie shortcut --set \"Super + H\"")
        print("Proposer  : vigie shortcut --suggestions")
        print("Diagnostic: vigie shortcut --diagnose")
        return 0

    ok, detail = shortcuts.apply_binding(wanted)
    print(detail)
    if ok:
        cleaned, _error = shortcuts.validate_binding(wanted)
        print("Appuyez sur cette combinaison dans un champ de texte pour dicter.")
        print(f"Désactivation : vigie shortcut --remove   (combinaison {cleaned})")
    else:
        print("Essayez une autre combinaison : vigie shortcut --suggestions")
    return 0 if ok else 1


def cmd_inject(args: argparse.Namespace) -> int:
    """Écrit un texte au clavier dans la fenêtre qui a le focus (test de ydotool)."""
    from . import injection

    ok, detail = injection.available()
    if not ok:
        print(detail)
        return 1
    delay = max(0, int(args.delay))
    if delay:
        print(f"Injection dans {delay} s — placez le curseur dans la fenêtre cible.")
        time.sleep(delay)
    typed, typed_detail = injection.type_text(args.text)
    print(typed_detail)
    if typed and any(ord(character) > 127 for character in args.text):
        print(
            "Note : le texte contient des caractères accentués. Si le résultat est incorrect "
            "dans cette application, activez son accessibilité (chrome://accessibility) ou "
            "utilisez une application compatible AT-SPI."
        )
    return 0 if typed else 1


def cmd_dictate(args: argparse.Namespace) -> int:
    """Dictée vocale locale (parole → texte), sans envoi audio sur Internet."""
    from .config import load_config as _load
    from . import delivery
    from .dictation import describe_state, dictate
    from .notifications import build_speaker
    from .util import run as _run

    config = _load()
    state = describe_state(config)

    if args.target:
        from .typing import environment_ok, find_target

        target, _node = find_target()
        print(f"Fenêtre active : {target.window or '—'}")
        print(f"Champ ciblé    : {target.label}")
        print(f"Détail         : {target.detail}")
        ready, detail = environment_ok()
        print(f"Écriture directe : {'oui' if ready else 'non'} — {detail}")
        return 0 if target.found else 1

    if args.state:
        from .hud import describe as describe_hud

        print(f"Capture micro : {state['capture'] or 'aucune'}")
        print(f"Moteurs       : {', '.join(state['engines']) or 'aucun'}")
        print(f"Arrêt         : au silence ({float(config.get('dictation.silence_seconds', 1.2)):g} s)")
        print(f"Plafond       : {float(config.get('dictation.max_seconds', 120) or 0):.0f} s (0 = illimité)")
        print(f"Bulle         : {describe_hud(config)['mode']}")
        print(f"Prêt          : {'oui' if state['ready'] else 'non'}")
        if state["hint"]:
            print()
            print(state["hint"])
        return 0

    if not state["ready"]:
        print(state["hint"])
        return 1

    silence = float(config.get("dictation.silence_seconds", 1.2) or 1.2)
    limit = float(args.seconds) if args.seconds is not None else float(config.get("dictation.max_seconds", 0) or 0)
    ceiling = f", plafond {limit:.0f} s" if limit > 0 else ""
    print(f"Parlez maintenant… (arrêt après {silence:g} s de silence{ceiling})")
    result = dictate(seconds=args.seconds, config=config, engine_name=args.engine or "")
    if not result.ok:
        print(f"Échec ({result.engine}) : {result.detail}")
        return 1

    print(f"\nTranscription ({result.engine}, {result.seconds:.1f} s) :")
    print(f"  {result.text}")

    write_into_field = (
        args.type or bool(config.get("dictation.type_into_field", True))
    ) and not args.no_type
    delivered = delivery.deliver(
        result.text, config, write=write_into_field, speak=True if args.speak else None
    )
    if write_into_field:
        print(f"Écriture dans le champ actif : {delivered.write_detail}")
    if delivered.speak_detail:
        print(f"Lecture vocale : {delivered.speak_detail}")

    if args.notify or bool(config.get("dictation.notify", True)):
        body = result.text[:180] if not write_into_field else "Texte inséré dans le champ actif."
        _run(
            ["notify-send", "--app-name", "Vigie", "--urgency", "low",
             "--icon", "audio-input-microphone-symbolic", "Dictée", body],
            timeout=5,
        )

    answer = ""
    if args.ask or bool(config.get("dictation.then_ask", False)):
        from .ai import ask

        print("\nEnvoi à l'assistant IA…")
        ai_result = ask(result.text, config, hours=float(config.get("ai.hours", 6)))
        if ai_result.ok:
            answer = ai_result.text
            print(answer)
        else:
            print(f"Analyse impossible : {ai_result.error}")

    if args.speak or bool(config.get("ai.speak", False)):
        speaker = build_speaker(config)
        speaker.enabled = True
        speaker.min_severity = "info"
        speaker.cooldown_seconds = 0.0
        spoken = answer or ("" if delivered.spoken else result.text)
        if spoken:
            speaker.announce(spoken[:240], severity="info", title="")
    return 0


def cmd_ai_providers(_args: argparse.Namespace) -> int:
    """Liste les assistants IA utilisables en ligne de commande."""
    from .ai import describe_providers

    print("Assistants détectés (aucune clé d'API n'est stockée par Vigie) :\n")
    for entry in describe_providers():
        mark = "✅" if entry["disponible"] else "—"
        print(f"{mark} {entry['nom']:<8} {entry['libelle']:<28} {entry['note']}")
        if entry["disponible"]:
            print(f"          commande : {entry['commande']}")
    print("\nUtilisation : vigie ask \"pourquoi ma session a-t-elle figé ?\"")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    """Analyse le diagnostic avec un assistant IA (envoi explicite uniquement)."""
    from .ai import ask
    from .database import Database

    config = load_config()
    if not bool(config.get("ai.enabled", True)):
        print("Analyse IA désactivée dans la configuration ([ai] enabled = false).")
        return 1

    question = " ".join(args.question).strip() or (
        "Analyse l'état actuel du poste et explique les anomalies récentes."
    )
    hours = float(args.hours or config.get("ai.hours", 6))

    if args.print_prompt:
        result = ask(question, config, args.provider, hours, args.timeout, print_prompt=True)
        if not result.ok:
            print(f"Indisponible : {result.error}")
            return 1
        print(f"--- Prompt qui serait envoyé à {result.provider} (aperçu, rien n'est transmis) ---")
        print(result.prompt)
        return 0

    print(f"Analyse en cours avec {args.provider or config.get('ai.provider', 'auto')}…")
    print("Données envoyées : agrégats et messages anonymisés du diagnostic "
          f"({hours:.0f} h). Aucun fichier personnel n'est transmis.")
    print("(aperçu exact possible avec --print-prompt)\n")

    result = ask(question, config, args.provider, hours, args.timeout)
    database = Database()
    try:
        database.add_action(
            name="ai_analysis",
            target=result.provider,
            success=result.ok,
            detail=(
                f"{question[:120]} — {result.duration_seconds:.0f} s"
                if result.ok
                else f"échec : {result.error[:160]}"
            ),
        )
    finally:
        database.close()

    if not result.ok:
        print(f"Échec de l'analyse ({result.provider}) : {result.error}")
        return 1

    print(result.text)
    print(f"\n— analyse produite par {result.provider} en {result.duration_seconds:.0f} s")

    if args.speak or bool(config.get("ai.speak", False)):
        from .notifications import build_speaker

        speaker = build_speaker(config)
        speaker.enabled = True
        speaker.min_severity = "info"
        speaker.cooldown_seconds = 0.0
        if speaker.announce(result.summary(), severity="info", title="Analyse terminée"):
            print("Résumé prononcé à voix haute.")
    return 0


def cmd_voice_test(_args: argparse.Namespace) -> int:
    """Vérifie la synthèse vocale (même si les annonces sont désactivées)."""
    from .notifications import build_speaker

    config = load_config()
    speaker = build_speaker(config)
    if not speaker.available:
        print("Synthèse vocale indisponible : installez speech-dispatcher (spd-say).")
        return 1
    speaker.enabled = True
    speaker.min_severity = "info"
    speaker.cooldown_seconds = 0.0
    text = (
        "Vigie. Ceci est un test de synthèse vocale. "
        "Les alertes critiques pourront être annoncées à voix haute."
    )
    ok = speaker.announce(message=text, severity="info", title="")
    if ok:
        print("Annonce vocale envoyée (voix française, speech-dispatcher).")
        print(f"État des annonces : {'activées' if speaker.active else 'désactivées'}"
              f" — seuil : {config.get('voice.min_severity', 'critical')}")
        return 0
    print("Échec de l'annonce vocale : vérifiez speech-dispatcher (spd-say -L).")
    return 1


def cmd_voice_on(_args: argparse.Namespace) -> int:
    from .notifications import build_speaker, set_voice

    set_voice(True)
    speaker = build_speaker(load_config())
    print("Annonces vocales activées.")
    print(f"  seuil annoncé : {speaker.min_severity}"
          f" | temporisation {speaker.cooldown_seconds:.0f} s"
          f" | maximum {speaker.max_per_hour}/heure")
    print("  modification immédiate ; coupez avec : vigie voice-off")
    return 0


def cmd_voice_off(_args: argparse.Namespace) -> int:
    from .notifications import set_voice

    set_voice(False)
    print("Annonces vocales coupées.")
    return 0


def cmd_notify_test(_args: argparse.Namespace) -> int:
    from .notifications import Notifier

    notifier = Notifier(enabled=True, cooldown_seconds=0)
    ok = notifier.notify(
        "Test de notification",
        "Vigie peut afficher des alertes sur votre bureau.",
        severity="info",
        key="test",
    )
    print("Notification envoyée." if ok else "Notification impossible (notify-send absent ?).")
    return 0 if ok else 1


def cmd_db_stats(_args: argparse.Namespace) -> int:
    database = Database()
    try:
        print(f"Base : {database.path} ({database.size_mb():.2f} Mio)")
        for table in ("samples", "events", "incidents", "actions"):
            print(f"  {table:<10} {database.count(table)} enregistrement(s)")
        last = database.last_sample()
        if last is not None:
            print(f"Dernière mesure : {iso(last['ts'])} — mémoire {last['mem_percent']:.0f} %,"
                  f" swap {last['swap_percent']:.0f} %")
        boots = database.get_meta("shutdown_audit", {})
        if boots:
            print(f"Audit des démarrages : {len(boots.get('boots', []))} entrée(s)")
    finally:
        database.close()
    return 0


def cmd_service_status(_args: argparse.Namespace) -> int:
    from .util import run

    result = run(["systemctl", "--user", "status", "vigie.service", "--no-pager"], timeout=8.0)
    print(result.stdout or result.stderr)
    return 0


# --- analyse des arguments -------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vigie",
        description="Vigie — surveillance et protection du poste Linux (Zorin OS, GNOME, Wayland).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exemples :\n"
            "  vigie status\n"
            "  vigie watch --dry-run --verbose\n"
            "  vigie dashboard\n"
            "  vigie report --hours 24 --format html --open\n"
            "  vigie disable-corrections\n"
            "  vigie ask \"pourquoi ma session a-t-elle figé ?\"\n"
            "  vigie voice-test\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"Vigie {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("status", help="état actuel du système et du service")
    subparsers.add_parser("check", help="audit de compatibilité (lecture seule)")
    subparsers.add_parser("dashboard", help="ouvrir le tableau de bord graphique")
    subparsers.add_parser("simulate", help="mode simulation : montre les actions sans les exécuter")
    subparsers.add_parser("db-stats", help="statistiques de la base locale")
    subparsers.add_parser("service-status", help="état du service systemd utilisateur")
    subparsers.add_parser("notify-test", help="vérifier les notifications bureau")
    processes = subparsers.add_parser("processes", help="processus gourmands et possibilité de les arrêter")
    processes.add_argument("--limit", type=int, default=20)

    kill = subparsers.add_parser("kill", help="arrêter un processus (simulation par défaut)")
    kill.add_argument("pid", type=int)
    kill.add_argument("--force", action="store_true", help="SIGKILL au lieu de SIGTERM")
    kill.add_argument("--yes", action="store_true", help="confirme l'arrêt réel")
    kill.add_argument("--dry-run", action="store_true", help="simulation explicite")

    updates = subparsers.add_parser("updates", help="mises à jour disponibles (lecture seule)")
    updates.add_argument("--json", action="store_true")

    swap = subparsers.add_parser("swap", help="diagnostic du swap et vidage prudent (simulation par défaut)")
    swap.add_argument("--consumers", type=int, default=8, help="nombre d'applications affichées")
    swap.add_argument("--drain", action="store_true", help="préparer le vidage du swap")
    swap.add_argument("--yes", action="store_true", help="exécuter réellement le vidage (root requis)")
    swap.add_argument("--advice", action="store_true", help="afficher seulement les conseils durables")
    swap.add_argument("--quiet", action="store_true", help="masquer les conseils")
    blackbox = subparsers.add_parser(
        "blackbox", help="boîte noire anti-gel : ce que faisait la machine avant de se figer"
    )
    blackbox.add_argument("--report", action="store_true", help="rapport du dernier gel retrouvé")
    blackbox.add_argument("--tail", type=int, default=0, metavar="N", help="afficher les N derniers instantanés")
    blackbox.add_argument("--json", action="store_true", help="sortie JSON")
    blackbox.add_argument("--enable", action="store_true", help="activer l'enregistrement")
    blackbox.add_argument("--disable", action="store_true", help="désactiver l'enregistrement")

    free = subparsers.add_parser("free", help="libérer ce qui peut l'être et lire la mémoire réelle")
    free.add_argument("--dry-run", action="store_true")

    inject = subparsers.add_parser("inject", help="écrire un texte au clavier (test de ydotool)")
    inject.add_argument("text", help="texte à taper dans la fenêtre focalisée")
    inject.add_argument("--delay", type=int, default=5, help="délai avant frappe (secondes, défaut 5)")
    dictate = subparsers.add_parser("dictate", help="dictée vocale locale (parole → texte)")
    dictate.add_argument("--seconds", type=float, default=None, help="plafond en secondes (0 = illimité)")
    dictate.add_argument("--engine", default=None, help="whisper.cpp, openai-whisper ou vosk")
    dictate.add_argument("--ask", action="store_true", help="envoyer la transcription à l'assistant IA")
    dictate.add_argument("--speak", action="store_true", help="prononcer la réponse")
    dictate.add_argument("--state", action="store_true", help="afficher l'état de la dictée")
    dictate.add_argument(
        "--type", action="store_true", help="écrire la transcription dans le champ actif (AT-SPI)"
    )
    dictate.add_argument(
        "--no-type",
        dest="no_type",
        action="store_true",
        help="ne pas écrire dans le champ actif (la phrase reste lue à voix haute)",
    )
    dictate.add_argument("--notify", action="store_true", help="afficher une notification après la dictée")
    dictate.add_argument("--target", action="store_true", help="afficher le champ qui recevrait le texte")

    settings_parser = subparsers.add_parser("settings", help="réglages : voix, dictée, seuils, protection, IA")
    settings_parser.add_argument("--set", nargs="+", metavar="clé=valeur", help="modifier des réglages")
    settings_parser.add_argument("--json", action="store_true", help="sortie JSON des valeurs actuelles")
    settings_parser.add_argument("--restart", action="store_true", help="redémarrer le service après modification")
    shortcut = subparsers.add_parser("shortcut", help="raccourci clavier de dictée (Super+T)")
    shortcut.add_argument("--install", action="store_true", help="installer le raccourci")
    shortcut.add_argument("--remove", action="store_true", help="retirer le raccourci")
    shortcut.add_argument("--status", action="store_true", help="afficher l'état du raccourci")
    short_binding = 'combinaison libre, ex. "Super + H" ou "Ctrl+Alt+D"'
    shortcut.add_argument("--binding", default="<Super>t", help=f"{short_binding} (avec --install)")
    shortcut.add_argument("--set", default=None, metavar="COMBINAISON", help=short_binding)
    shortcut.add_argument("--suggestions", action="store_true", help="combinaisons proposées et libres")
    shortcut.add_argument("--check", default=None, metavar="COMBINAISON", help="vérifier un conflit sans installer")
    shortcut.add_argument("--diagnose", action="store_true", help="diagnostic complet (capture, micro, moteur)")
    shortcut.add_argument(
        "--auto", action="store_true", help="tester les combinaisons proposées et installer la première qui fonctionne"
    )

    subparsers.add_parser("ai-providers", help="assistants IA disponibles en ligne de commande")
    ask_parser = subparsers.add_parser("ask", help="faire analyser le diagnostic par un assistant IA")
    ask_parser.add_argument("question", nargs="*", help="question posée à l'assistant")
    ask_parser.add_argument("--provider", default=None, help="vibe, claude, gemini, ollama (défaut : auto)")
    ask_parser.add_argument("--hours", type=float, default=None, help="fenêtre d'historique en heures")
    ask_parser.add_argument("--timeout", type=float, default=None, help="délai maximal en secondes")
    ask_parser.add_argument("--speak", action="store_true", help="prononcer le résumé de l'analyse")
    ask_parser.add_argument(
        "--print-prompt", action="store_true", help="afficher le prompt sans rien envoyer"
    )

    subparsers.add_parser("voice-test", help="vérifier la synthèse vocale (annonces)")
    subparsers.add_parser("voice-on", help="activer les annonces vocales des alertes")
    subparsers.add_parser("voice-off", help="couper les annonces vocales")
    subparsers.add_parser("disable-corrections", help="désactiver immédiatement les corrections automatiques")
    subparsers.add_parser("enable-corrections", help="réactiver les corrections automatiques")

    watch = subparsers.add_parser("watch", help="lancer la surveillance au premier plan")
    watch.add_argument("--interval", type=float, default=None, help="intervalle de surveillance en secondes")
    watch.add_argument("--dry-run", action="store_true", help="aucune modification du système")
    watch.add_argument("--verbose", action="store_true", help="journalisation détaillée sur la sortie d'erreur")

    events = subparsers.add_parser("events", help="derniers événements enregistrés")
    events.add_argument("--limit", type=int, default=25)
    events.add_argument("--severity", choices=["info", "warning", "critical"], default=None)

    timeline = subparsers.add_parser("timeline", help="chronologie des anomalies")
    timeline.add_argument("--minutes", type=float, default=30.0)

    report = subparsers.add_parser("report", help="générer un rapport de diagnostic")
    report.add_argument("--hours", type=float, default=24.0)
    report.add_argument("--format", choices=["json", "html"], default="html")
    report.add_argument("--open", action="store_true", help="ouvrir le rapport après génération")
    return parser


COMMANDS = {
    "status": cmd_status,
    "check": cmd_check,
    "watch": cmd_watch,
    "dashboard": cmd_dashboard,
    "events": cmd_events,
    "timeline": cmd_timeline,
    "report": cmd_report,
    "simulate": cmd_simulate,
    "disable-corrections": cmd_disable_corrections,
    "enable-corrections": cmd_enable_corrections,
    "db-stats": cmd_db_stats,
    "service-status": cmd_service_status,
    "notify-test": cmd_notify_test,
    "processes": cmd_processes,
    "kill": cmd_kill,
    "updates": cmd_updates,
    "free": cmd_free,
    "swap": cmd_swap,
    "blackbox": cmd_blackbox,
    "dictate": cmd_dictate,
    "inject": cmd_inject,
    "shortcut": cmd_shortcut,
    "settings": cmd_settings,
    "ai-providers": cmd_ai_providers,
    "ask": cmd_ask,
    "voice-test": cmd_voice_test,
    "voice-on": cmd_voice_on,
    "voice-off": cmd_voice_off,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    handler = COMMANDS.get(args.command)
    if handler is None:
        parser.print_help()
        return 2
    paths.ensure_dirs()
    try:
        return handler(args)
    except KeyboardInterrupt:
        print("\nInterrompu.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
