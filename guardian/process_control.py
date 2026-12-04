"""Arrêt de processus demandé explicitement par l'utilisateur, avec garde-fous stricts.

Cette fonctionnalité est **toujours manuelle** : Linux Guardian ne tue jamais un
processus de sa propre initiative, même en cas de consommation mémoire excessive.

Protections appliquées :

* PID 1, threads du noyau et processus de session (compositeur, systemd, bus,
  audio, greffon d'affichage) sont **intouchables** ;
* Linux Guardian ne peut pas se tuer lui-même ni tuer son propre service ;
* envoi **SIGTERM d'abord** (l'application peut sauvegarder), SIGKILL seulement
  après une seconde confirmation explicite ;
* les applications protégées par la charte (Drift, GNOME Shell) sont refusées ;
* chaque tentative est journalisée avec son résultat.
"""

from __future__ import annotations

import os
import signal
import time
from dataclasses import dataclass

import psutil

#: Noms de processus qui ne doivent jamais être arrêtés par l'interface.
PROTECTED_NAMES: frozenset[str] = frozenset(
    {
        "systemd",
        "init",
        "gnome-shell",
        "gnome-session-binary",
        "gnome-session",
        "mutter",
        "xorg",
        "xwayland",
        "gdm",
        "gdm3",
        "gdm-session-worker",
        "dbus-daemon",
        "dbus-broker",
        "systemd-journald",
        "systemd-logind",
        "systemd-oomd",
        "pipewire",
        "wireplumber",
        "pulseaudio",
        "polkitd",
        "accounts-daemon",
        "upowerd",
        "thermald",
        "kworker",
        "kswapd",
        "kcompactd",
        "kthreadd",
    }
)

#: Applications que la charte interdit de fermer automatiquement.
PROTECTED_APPS: frozenset[str] = frozenset({"Drift", "GNOME Shell"})


@dataclass
class KillResult:
    pid: int
    name: str
    requested: str  # "terminate" | "force"
    ok: bool
    detail: str
    signal_used: str = ""
    dry_run: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "pid": self.pid,
            "name": self.name,
            "requested": self.requested,
            "ok": self.ok,
            "detail": self.detail,
            "signal_used": self.signal_used,
            "dry_run": self.dry_run,
        }


def _process(pid: int) -> psutil.Process | None:
    try:
        return psutil.Process(pid)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None


def can_terminate(pid: int, app: str = "") -> tuple[bool, str]:
    """Vérifie qu'un arrêt est autorisé. Renvoie (autorisé, motif)."""
    # Les règles de politique passent avant l'existence du processus : une
    # application protégée reste refusée même si le PID a changé.
    if app and app in PROTECTED_APPS:
        return False, f"{app} est protégée par la charte (aucun arrêt autorisé)"
    if pid <= 1:
        return False, "PID 1 ou invalide : processus vital du système"
    if pid == os.getpid():
        return False, "Linux Guardian ne peut pas se terminer lui-même"
    process = _process(pid)
    if process is None:
        return False, "processus introuvable (déjà terminé ?)"

    try:
        name = (process.name() or "").lower()
        cmdline = process.cmdline()
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        return False, "accès refusé à ce processus"

    if name in PROTECTED_NAMES or any(name.startswith(prefix) for prefix in ("kworker", "ksoftirqd", "migration")):
        return False, f"{name} est un composant système essentiel"
    if not cmdline:
        return False, "thread du noyau : ne peut pas être arrêté"

    try:
        if process.status() == psutil.STATUS_ZOMBIE:
            return False, "processus déjà terminé (zombie)"
        if process.status() == psutil.STATUS_DISK_SLEEP:
            return (
                False,
                "processus bloqué en attente d'entrée-sortie (état D) : SIGKILL resterait sans effet",
            )
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        pass

    # Ne jamais arrêter un ancêtre de Linux Guardian (service, terminal, shell).
    try:
        own_chain = {proc.pid for proc in psutil.Process().parents()}
        if pid in own_chain:
            return False, "processus parent de Linux Guardian (arrêt interdit)"
    except (psutil.Error, OSError):
        pass

    if process.ppid() == 1 and name in {"systemd"}:
        return False, "processus système essentiel"
    return True, ""


def terminate(
    pid: int, force: bool = False, dry_run: bool = False, app: str = "", wait_seconds: float = 3.0
) -> KillResult:
    """Arrête un processus (SIGTERM, puis SIGKILL si `force`)."""
    requested = "force" if force else "terminate"
    process = _process(pid)
    name = (process.name() if process else "?") or "?"

    allowed, reason = can_terminate(pid, app)
    if not allowed:
        return KillResult(pid, name, requested, False, reason, dry_run=dry_run)

    if dry_run:
        signal_name = "SIGKILL" if force else "SIGTERM"
        return KillResult(
            pid,
            name,
            requested,
            True,
            f"{signal_name} serait envoyé à {name} (simulation)",
            signal_name,
            dry_run=True,
        )

    sig = signal.SIGKILL if force else signal.SIGTERM
    signal_name = "SIGKILL" if force else "SIGTERM"
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        return KillResult(pid, name, requested, False, "processus déjà terminé", signal_name)
    except PermissionError:
        return KillResult(pid, name, requested, False, "permission refusée", signal_name)
    except OSError as exc:
        return KillResult(pid, name, requested, False, f"erreur : {exc}", signal_name)

    # Un SIGTERM laisse le temps à l'application de sauvegarder son travail.
    deadline = time.monotonic() + (wait_seconds if not force else 1.0)
    while time.monotonic() < deadline:
        if not psutil.pid_exists(pid) or _process(pid) is None:
            return KillResult(
                pid, name, requested, True, f"{name} arrêté proprement ({signal_name})", signal_name
            )
        time.sleep(0.2)

    if force:
        return KillResult(
            pid, name, requested, True, f"SIGKILL envoyé à {name} (arrêt forcé)", signal_name
        )
    return KillResult(
        pid,
        name,
        requested,
        True,
        f"SIGTERM envoyé ; {name} ne s'est pas encore arrêté (données peut-être en cours de sauvegarde)",
        signal_name,
    )


def terminate_app(
    app: str, pids: list[int], force: bool = False, dry_run: bool = False
) -> list[KillResult]:
    """Arrête tous les processus d'une application, un par un, avec garde-fous."""
    results: list[KillResult] = []
    for pid in pids:
        results.append(terminate(pid, force=force, dry_run=dry_run, app=app))
    return results


def protected_apps() -> list[str]:
    return sorted(PROTECTED_APPS)


def describe(pid: int) -> dict[str, object] | None:
    """Informations lisibles sur un processus (pour l'interface)."""
    process = _process(pid)
    if process is None:
        return None
    try:
        info = process.as_dict(
            attrs=["pid", "ppid", "name", "status", "username", "memory_info", "cpu_percent", "cmdline"]
        )
    except (psutil.Error, ValueError):
        return None
    allowed, reason = can_terminate(pid)
    memory = info.get("memory_info")
    return {
        "pid": info["pid"],
        "ppid": info.get("ppid"),
        "name": info.get("name"),
        "status": info.get("status"),
        "user": info.get("username"),
        "rss_mb": round(memory.rss / 1048576, 1) if memory else 0.0,
        "cpu_percent": round(info.get("cpu_percent") or 0.0, 1),
        "command": " ".join((info.get("cmdline") or [])[:3])[:120],
        "terminable": allowed,
        "reason": reason,
    }
