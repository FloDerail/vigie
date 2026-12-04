"""Génération de rapports de diagnostic exportables (JSON et HTML)."""

from __future__ import annotations

import html
import json
import platform
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import __version__, paths
from ..config import load_config
from ..database import Database
from ..util import anonymize, iso, read_text, run
from .journal import JournalScanner
from .timeline import audit_shutdowns

SEVERITY_LABEL = {"info": "information", "warning": "avertissement", "critical": "critique"}


@dataclass
class SystemProfile:
    """Description matérielle et logicielle au moment du rapport."""

    hostname: str
    distribution: str
    kernel: str
    session: str
    desktop: str
    cpu: str
    memory_total_gb: float
    swap_total_gb: float
    gpu: str
    driver: str
    mesa: str
    screens: list[str]

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def collect_profile() -> SystemProfile:
    os_release = read_text("/etc/os-release", "") or ""
    pretty = ""
    for line in os_release.splitlines():
        if line.startswith("PRETTY_NAME="):
            pretty = line.split("=", 1)[1].strip().strip('"')
            break

    kernel = platform.release()
    session = read_text("/proc/self/environ", "") or ""  # peu fiable ; complété ci-dessous
    import os

    session_type = os.environ.get("XDG_SESSION_TYPE", "inconnue")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "inconnu")

    cpu = "inconnu"
    try:
        import psutil

        memory_total_gb = psutil.virtual_memory().total / 2**30
        swap_total_gb = psutil.swap_memory().total / 2**30
    except Exception:  # noqa: BLE001
        memory_total_gb = swap_total_gb = 0.0
    info = read_text("/proc/cpuinfo", "") or ""
    for line in info.splitlines():
        if line.lower().startswith("model name"):
            cpu = line.split(":", 1)[1].strip()
            break

    gpu = driver = mesa = ""
    try:
        from ..monitoring.gpu import GpuWatcher

        watcher = GpuWatcher()
        snapshot = watcher.detect()
        gpu, driver, mesa = snapshot.model, snapshot.driver, snapshot.mesa_version
    except Exception:  # noqa: BLE001
        pass

    screens: list[str] = []
    try:
        from ..monitoring.displays import DisplaysWatcher

        for display in DisplaysWatcher().detect().displays:
            if display.connected:
                state = "actif" if display.active else "désactivé"
                screens.append(f"{display.connector} {display.resolution or '?'} ({state})")
    except Exception:  # noqa: BLE001
        pass

    return SystemProfile(
        hostname=platform.node(),
        distribution=pretty or "inconnue",
        kernel=kernel,
        session=session_type,
        desktop=desktop,
        cpu=cpu,
        memory_total_gb=round(memory_total_gb, 1),
        swap_total_gb=round(swap_total_gb, 1),
        gpu=gpu,
        driver=driver,
        mesa=mesa,
        screens=screens,
    )


def _recommendations(events: list[dict[str, Any]], boots: list[dict[str, Any]]) -> list[str]:
    """Déduit des recommandations concrètes à partir des catégories observées."""
    categories: dict[str, int] = {}
    for event in events:
        categories[event["category"]] = categories.get(event["category"], 0) + 1
    tips: list[str] = []

    if categories.get("memory") or categories.get("oom"):
        tips.append(
            "Mémoire sous tension avec OOM killer : réduire le nombre d'onglets simultanés, "
            "fermer les applications inutilisées avant les sessions Drift."
        )
    if categories.get("swap"):
        tips.append(
            "Swap saturée : envisager l'activation de zram (mémoire compressée) ou une swap plus grande "
            "sur le SSD — opération à valider explicitement, avec sauvegarde préalable."
        )
    if categories.get("gpu") or categories.get("display"):
        tips.append(
            "Anomalies graphiques détectées : tester avec un seul écran externe pour isoler un problème "
            "de configuration multi-écrans, sans désactiver le pilote xe."
        )
    if categories.get("leak"):
        tips.append(
            "Croissance mémoire anormale d'une application : sauvegarder le travail puis redémarrer "
            "l'application concernée manuellement."
        )
    if categories.get("blocked") or categories.get("disk"):
        tips.append(
            "Attentes d'entrée-sortie élevées : la contention disque/swap précède souvent un gel complet."
        )
    if any(boot.get("suspicious") for boot in boots):
        tips.append(
            "Au moins un arrêt non propre a été enregistré : utiliser la chronologie pour comparer les "
            "30 minutes précédant l'arrêt."
        )
    if not tips:
        tips.append("Aucune anomalie marquante sur la période analysée.")
    return tips


def build_report_data(hours: float = 24.0, anonymize_output: bool = True) -> dict[str, Any]:
    """Construit la structure complète du rapport (sans écrire de fichier)."""
    database = Database()
    try:
        config = load_config()
        since = time.time() - hours * 3600
        events = [
            {
                "ts": event.ts,
                "date": iso(event.ts),
                "category": event.category,
                "severity": event.severity,
                "resource": event.resource,
                "process": event.process,
                "message": event.message,
                "values": event.values,
                "recommendation": event.recommendation,
            }
            for event in database.recent_events(limit=800, since=since)
        ]
        samples = [
            {
                "date": iso(row["ts"]),
                "mem_percent": row["mem_percent"],
                "mem_avail_mb": row["mem_avail_mb"],
                "swap_percent": row["swap_percent"],
                "cpu_percent": row["cpu_percent"],
                "gpu_freq_mhz": row["gpu_freq_mhz"],
                "mem_pressure": row["mem_pressure"],
                "io_pressure": row["io_pressure"],
            }
            for row in database.samples_since(since, limit=4000)
        ]
        incidents = [
            {
                "started": iso(row["started_ts"]),
                "ended": iso(row["ended_ts"]) if row["ended_ts"] else None,
                "kind": row["kind"],
                "severity": row["severity"],
                "summary": row["summary"],
                "details": json.loads(row["details_json"]) if row["details_json"] else {},
            }
            for row in database.incidents(limit=50)
        ]
        actions = [
            {
                "date": iso(row["ts"]),
                "name": row["name"],
                "target": row["target"],
                "dry_run": bool(row["dry_run"]),
                "success": bool(row["success"]),
                "detail": row["detail"],
                "freed_mb": row["freed_mb"],
            }
            for row in database.actions(limit=100)
        ]
        boots = audit_shutdowns(database)
        counts = {
            "samples": database.count("samples"),
            "events": database.count("events"),
            "actions": database.count("actions"),
            "incidents": database.count("incidents"),
        }
    finally:
        database.close()

    findings = [finding.as_dict() for finding in JournalScanner().scan(minutes=30)]
    profile = collect_profile()

    data: dict[str, Any] = {
        "generator": f"Linux Guardian {__version__}",
        "generated_at": iso(time.time()),
        "period_hours": hours,
        "profile": profile.as_dict(),
        "config_summary": {
            "interval_seconds": config.normal_interval,
            "retention_days": config.retention_days,
            "auto_corrections": config.corrections_allowed,
            "dry_run": config.dry_run,
            "watchlist": list(config.watchlist.keys()),
        },
        "counts": counts,
        "events": events,
        "samples": samples,
        "incidents": incidents,
        "actions": actions,
        "boots": boots,
        "journal_findings": findings,
        "recommendations": _recommendations(events, boots),
        "privacy_note": (
            "Ce rapport ne contient ni contenu de documents, ni mots de passe, ni URL complètes. "
            "Les chemins personnels et adresses sont neutralisés."
        ),
    }

    if anonymize_output:
        data = _anonymize_structure(data)
    return data


def _anonymize_structure(value: Any) -> Any:
    if isinstance(value, str):
        return anonymize(value)
    if isinstance(value, list):
        return [_anonymize_structure(item) for item in value]
    if isinstance(value, dict):
        return {key: _anonymize_structure(item) for key, item in value.items()}
    return value


def generate_report(hours: float = 24.0, fmt: str = "json", output_dir: Path | None = None) -> Path:
    """Écrit un rapport horodaté et renvoie son chemin."""
    config = load_config()
    always_anonymize = bool(config.get("diagnostics.anonymize_reports", True))
    data = build_report_data(hours=hours, anonymize_output=always_anonymize)
    target_dir = Path(output_dir) if output_dir else paths.report_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")

    if fmt == "json":
        path = target_dir / f"rapport-{stamp}.json"
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return path
    if fmt == "html":
        path = target_dir / f"rapport-{stamp}.html"
        path.write_text(render_html(data), encoding="utf-8")
        return path
    raise ValueError("format de rapport inconnu (json ou html attendu)")


def render_html(data: dict[str, Any]) -> str:
    """Rend un rapport HTML autonome, lisible et sans dépendance externe."""
    profile = data.get("profile", {})
    esc = html.escape

    def rows(events: list[dict[str, Any]]) -> str:
        if not events:
            return '<tr><td colspan="4" class="muted">Aucun événement sur la période.</td></tr>'
        output = []
        for event in events[:400]:
            severity = event.get("severity", "info")
            badge = {"critical": "⛔ critique", "warning": "⚠️ avertissement", "info": "ℹ️ info"}.get(
                severity, severity
            )
            output.append(
                "<tr>"
                f"<td class='mono'>{esc(str(event.get('date', '')))}</td>"
                f"<td><span class='badge {esc(severity)}'>{esc(badge)}</span></td>"
                f"<td>{esc(str(event.get('category', '')))}</td>"
                f"<td>{esc(str(event.get('message', '')))}{_detail(event)}</td>"
                "</tr>"
            )
        return "\n".join(output)

    def boots_rows(boots: list[dict[str, Any]]) -> str:
        if not boots:
            return '<tr><td colspan="4" class="muted">Historique des démarrages indisponible.</td></tr>'
        output = []
        for boot in boots:
            state = "⛔ non propre" if not boot.get("clean_shutdown") else "✅ propre"
            if boot.get("suspicious") and boot.get("clean_shutdown"):
                state = "⚠️ session courte"
            output.append(
                "<tr>"
                f"<td class='mono'>{esc(str(boot.get('first', '')))}</td>"
                f"<td class='mono'>{esc(str(boot.get('last', '')))}</td>"
                f"<td>{esc(str(boot.get('duration_minutes', '')))} min</td>"
                f"<td>{state}</td>"
                "</tr>"
            )
        return "\n".join(output)

    def list_items(items: list[str]) -> str:
        if not items:
            return "<li class='muted'>Rien à signaler.</li>"
        return "\n".join(f"<li>{esc(item)}</li>" for item in items)

    screens = ", ".join(profile.get("screens", [])) or "n/d"
    findings = [
        {
            "date": iso(item.get("ts", 0)),
            "severity": item.get("severity", "info"),
            "category": item.get("category", ""),
            "message": f"[{item.get('source', '')}] {item.get('message', '')}"
            + (f" (×{item.get('occurrences')})" if item.get("occurrences", 1) > 1 else ""),
        }
        for item in data.get("journal_findings", [])
    ]
    categories = {}
    for event in data.get("events", []):
        categories[event.get("category", "?")] = categories.get(event.get("category", "?"), 0) + 1
    category_rows = "\n".join(
        f"<tr><td>{esc(name)}</td><td class='mono'>{count}</td></tr>"
        for name, count in sorted(categories.items(), key=lambda item: item[1], reverse=True)
    ) or '<tr><td colspan="2" class="muted">Aucune anomalie.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rapport Linux Guardian — {esc(str(data.get('generated_at', '')))}</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: -apple-system, "Inter", "Cantarell", sans-serif;
    margin: 0; padding: 40px 24px; background: #f5f5f7; color: #1d1d1f;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1080px; margin: 0 auto; }}
  h1 {{ font-size: 28px; font-weight: 650; letter-spacing: -0.02em; margin: 0 0 4px; }}
  h2 {{ font-size: 17px; font-weight: 600; margin: 36px 0 12px; }}
  .sub {{ color: #6e6e73; font-size: 14px; margin-bottom: 28px; }}
  .card {{
    background: #fff; border-radius: 16px; padding: 20px 22px;
    box-shadow: 0 1px 3px rgba(0,0,0,.06), 0 8px 24px rgba(0,0,0,.04);
    margin-bottom: 18px;
  }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }}
  .kv {{ font-size: 14px; }}
  .kv span {{ display: block; color: #6e6e73; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th {{ text-align: left; font-weight: 600; color: #6e6e73; font-size: 12px;
        text-transform: uppercase; letter-spacing: .04em; padding: 8px 10px; border-bottom: 1px solid #e5e5ea; }}
  td {{ padding: 8px 10px; border-bottom: 1px solid #f0f0f2; vertical-align: top; }}
  .mono {{ font-family: "SF Mono", "JetBrains Mono", monospace; font-size: 12.5px; white-space: nowrap; }}
  .badge {{ border-radius: 999px; padding: 2px 9px; font-size: 11.5px; white-space: nowrap; }}
  .badge.critical {{ background: #ffe5e5; color: #b3261e; }}
  .badge.warning {{ background: #fff4e0; color: #96590a; }}
  .badge.info {{ background: #e8f0fe; color: #1b4fa8; }}
  .muted {{ color: #8e8e93; }}
  ul {{ margin: 8px 0 0 18px; padding: 0; }}
  li {{ margin-bottom: 6px; }}
  footer {{ margin-top: 32px; font-size: 12px; color: #8e8e93; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #161618; color: #f2f2f7; }}
    .card {{ background: #1f1f22; box-shadow: none; border: 1px solid #2c2c30; }}
    td {{ border-color: #2a2a2e; }} th {{ border-color: #33333a; }}
    .badge.critical {{ background: #4a1b1b; color: #ffb4ab; }}
    .badge.warning {{ background: #4a3a1b; color: #ffd48a; }}
    .badge.info {{ background: #1b2f4a; color: #a8c7ff; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <h1>Rapport de diagnostic Linux Guardian</h1>
  <div class="sub">Généré le {esc(str(data.get('generated_at', '')))} — période analysée : {esc(str(data.get('period_hours', 24)))} heures</div>

  <div class="card">
    <div class="grid">
      <div class="kv"><span>Système</span>{esc(str(profile.get('distribution', '')))}</div>
      <div class="kv"><span>Noyau</span>{esc(str(profile.get('kernel', '')))}</div>
      <div class="kv"><span>Session</span>{esc(str(profile.get('session', '')))} / {esc(str(profile.get('desktop', '')))}</div>
      <div class="kv"><span>Processeur</span>{esc(str(profile.get('cpu', '')))}</div>
      <div class="kv"><span>Mémoire</span>{esc(str(profile.get('memory_total_gb', '')))} Go — swap {esc(str(profile.get('swap_total_gb', '')))} Go</div>
      <div class="kv"><span>GPU / pilote</span>{esc(str(profile.get('gpu', '')))} — {esc(str(profile.get('driver', '')))}</div>
      <div class="kv"><span>Mesa</span>{esc(str(profile.get('mesa', '')))}</div>
      <div class="kv"><span>Écrans</span>{esc(screens)}</div>
    </div>
  </div>

  <h2>Synthèse</h2>
  <div class="card">
    <div class="grid">
      <div class="kv"><span>Mesures enregistrées</span>{esc(str(data.get('counts', {}).get('samples', 0)))}</div>
      <div class="kv"><span>Événements</span>{esc(str(data.get('counts', {}).get('events', 0)))}</div>
      <div class="kv"><span>Incidents</span>{esc(str(data.get('counts', {}).get('incidents', 0)))}</div>
      <div class="kv"><span>Actions effectuées</span>{esc(str(data.get('counts', {}).get('actions', 0)))}</div>
    </div>
  </div>

  <h2>Actions recommandées</h2>
  <div class="card"><ul>{list_items(data.get('recommendations', []))}</ul></div>

  <h2>Répartition des anomalies</h2>
  <div class="card"><table><thead><tr><th>Catégorie</th><th>Nombre</th></tr></thead><tbody>{category_rows}</tbody></table></div>

  <h2>Chronologie des événements</h2>
  <div class="card"><table><thead><tr><th>Date</th><th>Gravité</th><th>Catégorie</th><th>Message</th></tr></thead>
  <tbody>{rows(data.get('events', []))}</tbody></table></div>

  <h2>Anomalies relevées dans les journaux (30 dernières minutes)</h2>
  <div class="card"><table><thead><tr><th>Date</th><th>Gravité</th><th>Catégorie</th><th>Message</th></tr></thead>
  <tbody>{rows(findings)}</tbody></table></div>

  <h2>Historique des démarrages</h2>
  <div class="card"><table><thead><tr><th>Début</th><th>Fin</th><th>Durée</th><th>Extinction</th></tr></thead>
  <tbody>{boots_rows(data.get('boots', []))}</tbody></table></div>

  <footer>
    {esc(str(data.get('privacy_note', '')))}
    — Rapport produit par {esc(str(data.get('generator', 'Linux Guardian')))}.
  </footer>
</div>
</body>
</html>
"""


def _detail(event: dict[str, Any]) -> str:
    recommendation = event.get("recommendation") or ""
    if not recommendation:
        return ""
    return f"<br><span class='muted'>{html.escape(recommendation)}</span>"
