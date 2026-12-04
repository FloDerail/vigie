"""Boîte noire anti-gel : ce que faisait la machine juste avant de se figer.

Un gel dur ne laisse aucun programme vivant pour raconter ce qui s'est passé :
ni le démon, ni le tableau de bord ne peuvent répondre pendant le blocage. La
seule information survivante est celle déjà écrite sur le disque. Un
instantané très court (une ligne JSON, moins de 400 octets) est donc ajouté
toutes les quelques secondes dans ``~/.local/state/vigie/blackbox.jsonl``.

Après un redémarrage, deux questions trouvent une réponse :

* **quand** le poste a cessé de répondre : le dernier instantané, puis un trou ;
* **dans quel état** il était : mémoire, swap, pression PSI, charge, processus
  les plus gourmands, GPU, écrans et températures des minutes précédentes.

Aucune donnée personnelle n'est écrite : noms de processus, chiffres système,
jamais de contenu de document, d'URL ni de titre de fenêtre. Le fichier est
purgé de lui-même (rotation à deux fichiers, taille bornée).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import psutil

from . import paths
from .monitoring.memory import read_pressure

#: Nombre de fichiers conservés (courant + précédent).
KEEP_FILES = 2
#: Intervalle par défaut entre deux instantanés (secondes).
DEFAULT_INTERVAL = 5.0
#: Taille maximale d'un fichier avant rotation (Mio).
DEFAULT_MAX_MB = 8.0
#: Écart (secondes) au-delà duquel on considère que la machine s'est figée.
DEFAULT_GAP_SECONDS = 90.0
#: Nombre de processus mémorisés par instantané.
TOP_PROCESSES = 3


def blackbox_path() -> Path:
    return paths.state_dir() / "blackbox.jsonl"


def _previous_path() -> Path:
    return paths.state_dir() / "blackbox.1.jsonl"


def _settings(config) -> tuple[bool, float, float, float]:
    """(activé, intervalle, taille max, seuil de trou) depuis la configuration."""
    if config is None:
        return True, DEFAULT_INTERVAL, DEFAULT_MAX_MB, DEFAULT_GAP_SECONDS
    enabled = bool(config.get("blackbox.enabled", True))
    interval = max(1.0, float(config.get("blackbox.interval_seconds", DEFAULT_INTERVAL) or DEFAULT_INTERVAL))
    max_mb = max(1.0, float(config.get("blackbox.max_megabytes", DEFAULT_MAX_MB) or DEFAULT_MAX_MB))
    gap = max(30.0, float(config.get("blackbox.gap_seconds", DEFAULT_GAP_SECONDS) or DEFAULT_GAP_SECONDS))
    return enabled, interval, max_mb, gap


def top_processes(limit: int = TOP_PROCESSES) -> list[list[Any]]:
    """Les `limit` processus les plus gourmands (nom, Mio résidents)."""
    found: list[tuple[str, float]] = []
    for process in psutil.process_iter(["name", "memory_info"]):
        try:
            info = process.info
            memory = info.get("memory_info")
            name = (info.get("name") or "").strip()
            if memory is None or not name:
                continue
            found.append((name, round(memory.rss / (1024 * 1024), 1)))
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
            continue
    found.sort(key=lambda item: item[1], reverse=True)
    return [[name, size] for name, size in found[:limit]]


def snapshot() -> dict[str, Any]:
    """Un instantané minimal, sans privilège et sans donnée personnelle."""
    virtual = psutil.virtual_memory()
    swap = psutil.swap_memory()
    load1, load5, load15 = os.getloadavg()
    memory_pressure = read_pressure("memory")
    io_pressure = read_pressure("io")
    cpu_pressure = read_pressure("cpu")
    record: dict[str, Any] = {
        "t": round(time.time(), 1),
        "load": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "mem_pct": round(virtual.percent, 1),
        "avail_mb": round(virtual.available / (1024 * 1024)),
        "swap_pct": round(swap.percent, 1),
        "swap_used_mb": round(swap.used / (1024 * 1024)),
        "psi_mem": round(memory_pressure.get("some_avg10", 0.0), 1),
        "psi_mem_full": round(memory_pressure.get("full_avg10", 0.0), 1),
        "psi_io": round(io_pressure.get("some_avg10", 0.0), 1),
        "psi_io_full": round(io_pressure.get("full_avg10", 0.0), 1),
        "psi_cpu": round(cpu_pressure.get("some_avg10", 0.0), 1),
        "top": top_processes(),
    }
    return record


def record_from_snapshot(snapshot_obj) -> dict[str, Any]:
    """Instantané compact construit depuis un relevé du moteur (sans recalcul)."""
    memory = snapshot_obj.memory
    disk = snapshot_obj.disk
    load1, load5, load15 = os.getloadavg()
    biggest = [
        [group.app, round(group.rss_mb, 1)]
        for group in sorted(snapshot_obj.groups, key=lambda item: item.rss_mb, reverse=True)[:TOP_PROCESSES]
        if group.app
    ]
    if not biggest:
        biggest = top_processes()
    return {
        "t": round(snapshot_obj.ts, 1),
        "load": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "mem_pct": round(memory.percent, 1),
        "avail_mb": round(memory.available_mb),
        "swap_pct": round(memory.swap_percent, 1),
        "swap_used_mb": round(memory.swap_used_mb),
        "psi_mem": round(memory.pressure_some_avg10, 1),
        "psi_mem_full": round(memory.pressure_full_avg10, 1),
        "psi_io": round(getattr(disk, "io_pressure_some", 0.0), 1),
        "psi_io_full": round(getattr(disk, "io_pressure_full", 0.0), 1),
        "psi_cpu": round(read_pressure("cpu").get("some_avg10", 0.0), 1),
        "top": biggest,
    }


def rotate(max_megabytes: float = DEFAULT_MAX_MB) -> bool:
    """Fait tourner le fichier quand il devient trop gros. Renvoie True si tourné."""
    current = blackbox_path()
    try:
        if current.stat().st_size <= max_megabytes * 1024 * 1024:
            return False
    except OSError:
        return False
    previous = _previous_path()
    try:
        if previous.exists():
            previous.unlink()
        current.rename(previous)
    except OSError:
        return False
    return True


def record(snapshot_obj=None, config=None, interval_seconds: float | None = None) -> bool:
    """Ajoute un instantané si l'intervalle est écoulé. Renvoie True si écrit."""
    enabled, interval, max_mb, _gap = _settings(config)
    if not enabled:
        return False
    paths.ensure_dirs()
    target = blackbox_path()
    if interval_seconds is not None:
        interval = max(1.0, float(interval_seconds))
    try:
        if target.exists() and time.time() - target.stat().st_mtime < interval:
            return False
    except OSError:
        pass
    payload = record_from_snapshot(snapshot_obj) if snapshot_obj is not None else snapshot()
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    try:
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        return False
    rotate(max_mb)
    return True


def read_records(limit: int | None = None) -> list[dict[str, Any]]:
    """Relit les instantanés (fichier précédent puis courant)."""
    records: list[dict[str, Any]] = []
    for path in (_previous_path(), blackbox_path()):
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and "t" in item:
                records.append(item)
    records.sort(key=lambda item: float(item.get("t") or 0.0))
    return records[-limit:] if limit else records


def find_gaps(records: list[dict[str, Any]], gap_seconds: float = DEFAULT_GAP_SECONDS) -> list[dict[str, Any]]:
    """Trous de journalisation : la machine a cessé de répondre entre deux points."""
    gaps: list[dict[str, Any]] = []
    for previous, current in zip(records, records[1:]):
        try:
            start = float(previous["t"])
            end = float(current["t"])
        except (KeyError, TypeError, ValueError):
            continue
        if end - start >= gap_seconds:
            gaps.append({"start": start, "end": end, "seconds": end - start, "before": previous, "after": current})
    return gaps


def last_freeze(gap_seconds: float = DEFAULT_GAP_SECONDS) -> dict[str, Any] | None:
    """Le dernier trou observé, avec son contexte (None si aucun)."""
    gaps = find_gaps(read_records(), gap_seconds)
    return gaps[-1] if gaps else None


def summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Résumé chiffré d'une période : pics de mémoire, de swap et de pression."""
    if not records:
        return {}
    memory = [float(item.get("mem_pct") or 0.0) for item in records]
    swap = [float(item.get("swap_pct") or 0.0) for item in records]
    pressure = [float(item.get("psi_mem") or 0.0) for item in records]
    pressure_io = [float(item.get("psi_io") or 0.0) for item in records]
    available = [float(item.get("avail_mb") or 0.0) for item in records]
    counts: dict[str, float] = {}
    for item in records:
        for entry in item.get("top") or []:
            try:
                name, size = entry[0], float(entry[1])
            except (IndexError, TypeError, ValueError):
                continue
            counts[name] = max(counts.get(name, 0.0), size)
    ranked = sorted(counts.items(), key=lambda pair: pair[1], reverse=True)[:5]
    return {
        "instantanés": len(records),
        "début": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(records[0]["t"]))),
        "fin": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(records[-1]["t"]))),
        "mémoire_max_%": round(max(memory), 1),
        "mémoire_disponible_min_Mio": round(min(available)),
        "swap_max_%": round(max(swap), 1),
        "pression_mémoire_max": round(max(pressure), 1),
        "pression_io_max": round(max(pressure_io), 1),
        "applications": [f"{name} ({size:.0f} Mio)" for name, size in ranked],
    }


def freeze_report(gap_seconds: float = DEFAULT_GAP_SECONDS, window_minutes: float = 30.0) -> dict[str, Any] | None:
    """Rapport du dernier gel : ce que la machine faisait dans les minutes d'avant."""
    freeze = last_freeze(gap_seconds)
    records = read_records()
    if freeze is None:
        return None
    window_start = float(freeze["start"]) - window_minutes * 60
    before = [
        item
        for item in records
        if window_start <= float(item.get("t") or 0) <= float(freeze["start"])
    ]
    return {
        "gel": {
            "dernier_instant": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(freeze["start"]))),
            "reprise": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(freeze["end"]))),
            "durée_sans_journal_s": round(float(freeze["seconds"])),
            "état_au_moment_du_gel": {
                key: freeze["before"].get(key)
                for key in ("mem_pct", "avail_mb", "swap_pct", "psi_mem", "psi_mem_full", "psi_io", "load")
            },
        },
        "minutes_avant": summary(before),
        "après_reprise": {
            key: freeze["after"].get(key)
            for key in ("mem_pct", "swap_pct", "psi_mem", "load")
        },
    }


def detect_after_reboot(config=None) -> dict[str, Any] | None:
    """Au démarrage : un gel a-t-il eu lieu depuis le dernier lancement ?

    L'instant est mémorisé pour ne pas répéter l'annonce à chaque redémarrage
    du service.
    """
    _enabled, _interval, _max_mb, gap = _settings(config)
    freeze = last_freeze(gap)
    if freeze is None:
        return None
    marker = paths.state_dir() / "blackbox-last-freeze"
    try:
        seen = float(marker.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        seen = 0.0
    if float(freeze["start"]) <= seen:
        return None
    try:
        paths.ensure_dirs()
        marker.write_text(f"{freeze['start']:.1f}\n", encoding="utf-8")
    except OSError:
        pass
    return freeze


def status(config=None) -> dict[str, Any]:
    """État lisible de la boîte noire (pour la CLI et le tableau de bord)."""
    enabled, interval, max_mb, gap = _settings(config)
    target = blackbox_path()
    records = read_records()
    size = 0
    try:
        size = target.stat().st_size
    except OSError:
        pass
    return {
        "activé": enabled,
        "intervalle_s": interval,
        "taille_max_Mio": max_mb,
        "seuil_gel_s": gap,
        "fichier": str(target),
        "taille_Kio": round(size / 1024, 1),
        "instantanés": len(records),
        "dernier": (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(records[-1]["t"])))
            if records
            else "aucun"
        ),
        "gel_détecté": last_freeze(gap) is not None,
    }
