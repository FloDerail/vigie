"""Diagnostic du swap et libération **prudente**, jamais automatique.

Le swap ne se règle pas à un pourcentage : il contient des pages de mémoire
réellement déplacées hors de la RAM. Le vider (`swapoff`) oblige le noyau à les
relire en mémoire vive ; si la RAM libre ne suffit pas, le système se met à
« swapper » en boucle et fige — exactement le blocage que Linux Guardian doit
éviter. Ce module :

* mesure l'occupation, les débits et les appareils de swap ;
* identifie les applications dont les pages sont dans le swap (`VmSwap`) ;
* prépare un vidage **conditionnel**, refusé tant que la RAM libre est
  insuffisante, exécuté en simulation par défaut ;
* propose des remèdes durables (zram, plafond de swap par application),
  en commandes affichées mais jamais lancées sans accord explicite.

Rien ici n'est appelé par le démon : seules les commandes `linux-guardian swap`
et le bouton du tableau de bord peuvent déclencher quoi que ce soit.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from .util import read_int, read_text, run

#: Marge de sécurité : la RAM libre doit valoir ce multiple du swap utilisé.
SAFETY_RATIO = 1.5
#: Plus une réserve fixe (Mio) pour que les applications continuent de respirer.
SAFETY_MARGIN_MB = 1024.0
#: En dessous, vider le swap n'apporte rien.
MIN_USEFUL_MB = 64.0
#: Durée de validité du cache des mesures (secondes).
CACHE_SECONDS = 10.0


@dataclass(frozen=True)
class SwapDevice:
    """Un appareil de swap déclaré dans `/proc/swaps`."""

    filename: str
    kind: str
    size_mb: float
    used_mb: float
    priority: int

    @property
    def zram(self) -> bool:
        return self.filename.startswith("/dev/zram") or "zram" in self.kind

    def as_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "type": self.kind,
            "size_mb": round(self.size_mb),
            "used_mb": round(self.used_mb),
            "zram": self.zram,
        }


@dataclass(frozen=True)
class SwapStatus:
    """État du swap et de la mémoire vive au même instant."""

    total_mb: float
    used_mb: float
    free_mb: float
    percent: float
    devices: tuple[SwapDevice, ...]
    swappiness: int
    ram_total_mb: float
    ram_available_mb: float

    @property
    def zram(self) -> bool:
        return any(device.zram for device in self.devices)

    @property
    def saturated(self) -> bool:
        return self.percent >= 90.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "swap_total_mb": round(self.total_mb),
            "swap_used_mb": round(self.used_mb),
            "swap_percent": round(self.percent, 1),
            "swappiness": self.swappiness,
            "zram": self.zram,
            "ram_available_mb": round(self.ram_available_mb),
            "devices": [device.as_dict() for device in self.devices],
        }


@dataclass(frozen=True)
class SwapConsumer:
    """Part du swap attribuée à une application."""

    name: str
    pids: int
    swap_mb: float

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "pids": self.pids, "swap_mb": round(self.swap_mb)}


@dataclass(frozen=True)
class DrainPlan:
    """Ce que ferait un vidage du swap, et s'il est raisonnable de le faire."""

    allowed: bool
    reason: str
    commands: tuple[tuple[str, ...], ...] = ()
    device: str = ""
    swap_used_mb: float = 0.0
    ram_available_mb: float = 0.0
    requires_root: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "commands": [list(command) for command in self.commands],
            "device": self.device,
            "swap_used_mb": round(self.swap_used_mb),
            "ram_available_mb": round(self.ram_available_mb),
        }


@dataclass(frozen=True)
class DrainResult:
    """Résultat d'un vidage (simulation incluse)."""

    ok: bool
    detail: str
    before_percent: float = 0.0
    after_percent: float = 0.0
    dry_run: bool = False


_cache: dict[str, Any] = {"at": 0.0, "status": None, "consumers": None}


def _read_devices(swaps: Path) -> tuple[SwapDevice, ...]:
    devices: list[SwapDevice] = []
    try:
        lines = swaps.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        filename, kind, size, used, priority = parts[:5]
        try:
            devices.append(
                SwapDevice(
                    filename=filename,
                    kind=kind,
                    size_mb=int(size) / 1024,
                    used_mb=int(used) / 1024,
                    priority=int(priority) if priority.lstrip("-").isdigit() else 0,
                )
            )
        except ValueError:
            continue
    return tuple(devices)


def read_status(
    swaps: Path | str = Path("/proc/swaps"),
    swappiness: Path | str = Path("/proc/sys/vm/swappiness"),
    cache: bool = True,
) -> SwapStatus:
    """État du swap : occupation, appareils, swappiness, RAM disponible."""
    now = time.monotonic()
    if cache and _cache["status"] is not None and now - float(_cache["at"]) < CACHE_SECONDS:
        return _cache["status"]  # type: ignore[return-value]

    memory = psutil.swap_memory()
    ram = psutil.virtual_memory()
    status = SwapStatus(
        total_mb=memory.total / 1048576,
        used_mb=memory.used / 1048576,
        free_mb=memory.free / 1048576,
        percent=memory.percent,
        devices=_read_devices(Path(swaps)),
        swappiness=int(read_int(swappiness, 60) or 60),
        ram_total_mb=ram.total / 1048576,
        ram_available_mb=ram.available / 1048576,
    )
    _cache.update({"at": now, "status": status, "consumers": None})
    return status


def consumers(limit: int = 8, proc_root: Path | str = Path("/proc"), cache: bool = True) -> list[SwapConsumer]:
    """Applications dont les pages sont actuellement dans le swap.

    Lit `VmSwap` dans `/proc/<pid>/status` : aucune donnée personnelle, seulement
    un nom de processus et un volume.
    """
    now = time.monotonic()
    if cache and _cache["consumers"] is not None and now - float(_cache["at"]) < CACHE_SECONDS:
        cached: list[SwapConsumer] = _cache["consumers"]
        return cached[:limit]

    root = Path(proc_root)
    totals: dict[str, list[float]] = {}
    try:
        entries = [entry for entry in root.iterdir() if entry.name.isdigit()]
    except OSError:
        return []
    for entry in entries:
        text = read_text(entry / "status", "")
        if not text or "VmSwap:" not in text:
            continue
        swap_kb = 0
        for line in text.splitlines():
            if line.startswith("VmSwap:"):
                value = line.split()[1]
                swap_kb = int(value) if value.isdigit() else 0
                break
        if swap_kb <= 0:
            continue
        name = read_text(entry / "comm", "?") or "?"
        bucket = totals.setdefault(name.strip()[:40], [0.0, 0.0])
        bucket[0] += 1
        bucket[1] += swap_kb / 1024.0

    grouped = sorted(
        (SwapConsumer(name=name, pids=int(values[0]), swap_mb=values[1]) for name, values in totals.items()),
        key=lambda consumer: consumer.swap_mb,
        reverse=True,
    )
    grouped = [consumer for consumer in grouped if consumer.swap_mb >= 1.0]
    _cache.update({"consumers": grouped})
    return grouped[:limit]


def plan_drain(status: SwapStatus | None = None) -> DrainPlan:
    """Vidage possible ? Refus motivé dès que la RAM libre est insuffisante.

    La règle est volontairement stricte : RAM disponible ≥ 1,5 × swap utilisé
    + 1 Gio. En dessous, relire ces pages en mémoire provoque la saturation et
    le gel que l'on cherche à éviter.
    """
    status = status or read_status()
    used = status.used_mb
    available = status.ram_available_mb

    if used < MIN_USEFUL_MB:
        return DrainPlan(False, "le swap est déjà presque vide : rien à libérer", swap_used_mb=used,
                         ram_available_mb=available)
    if status.zram:
        return DrainPlan(
            False,
            "le swap est un zram (mémoire compressée) : le vider ne libère aucune RAM et coûte du CPU",
            swap_used_mb=used,
            ram_available_mb=available,
        )

    needed = used * SAFETY_RATIO + SAFETY_MARGIN_MB
    if available < needed:
        return DrainPlan(
            False,
            (
                f"il faudrait {needed / 1024:.1f} Gio de RAM disponible pour relire "
                f"{used / 1024:.1f} Gio de swap, il n'y en a que {available / 1024:.1f} Gio. "
                "Vider maintenant provoquerait des saccades puis un gel."
            ),
            swap_used_mb=used,
            ram_available_mb=available,
        )

    if not status.devices:
        return DrainPlan(False, "aucun appareil de swap déclaré dans /proc/swaps", swap_used_mb=used,
                         ram_available_mb=available)

    device = max(status.devices, key=lambda item: item.used_mb).filename
    return DrainPlan(
        True,
        (
            f"possible : {used:.0f} Mio à relire, {available / 1024:.1f} Gio de RAM disponible "
            f"(marge exigée {needed / 1024:.1f} Gio)"
        ),
        commands=(("swapoff", device), ("swapon", device)),
        device=device,
        swap_used_mb=used,
        ram_available_mb=available,
    )


def drain(plan: DrainPlan | None = None, confirmed: bool = False, dry_run: bool = True) -> DrainResult:
    """Vide puis réactive le swap, uniquement si le plan l'autorise.

    `dry_run` (défaut) n'exécute rien. Sans `confirmed`, rien n'est exécuté non
    plus. Les deux commandes sont constantes : aucun argument ne vient d'une
    donnée non fiable autre que le nom d'appareil lu dans `/proc/swaps`.
    """
    plan = plan or plan_drain()
    before = read_status().percent
    if not plan.allowed:
        return DrainResult(False, plan.reason, before_percent=before, after_percent=before, dry_run=dry_run)
    if dry_run or not confirmed:
        commands = " ; ".join(" ".join(command) for command in plan.commands)
        return DrainResult(
            True,
            f"simulation : {commands} (aucune modification effectuée)",
            before_percent=before,
            after_percent=before,
            dry_run=True,
        )
    if os.geteuid() != 0:
        return DrainResult(
            False,
            "droits administrateur requis : sudo linux-guardian swap --drain --yes",
            before_percent=before,
            after_percent=before,
        )

    for command in plan.commands:
        result = run(list(command), timeout=300)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[:200]
            # Si swapoff a réussi mais swapon échoue, on le signale sans masquer le problème.
            return DrainResult(
                False,
                f"échec de {command[0]} : {detail or 'code ' + str(result.returncode)}",
                before_percent=before,
                after_percent=read_status().percent,
            )

    after = read_status().percent
    return DrainResult(
        True,
        f"swap vidé puis réactivé ({before:.0f} % → {after:.0f} % ; {plan.device})",
        before_percent=before,
        after_percent=after,
    )


def advice(status: SwapStatus | None = None, top: list[SwapConsumer] | None = None) -> list[str]:
    """Remèdes durables, en commandes affichées mais jamais exécutées."""
    status = status or read_status()
    top = top if top is not None else consumers(limit=3)
    lines: list[str] = []

    if top:
        worst = top[0]
        lines.append(
            f"Le plus gros occupant du swap est « {worst.name} » ({worst.swap_mb:.0f} Mio, "
            f"{worst.pids} processus) : le fermer proprement est la seule façon réellement sûre "
            "de récupérer cette place."
        )

    lines.append(
        "Un swap plein n'est pas une panne : c'est le symptôme d'une RAM insuffisante pour la "
        "charge. Le vider ne fait que déplacer les pages, elles reviendront au prochain manque."
    )

    if not status.zram:
        lines.append(
            "Remède durable n°1 — zram (swap compressé en RAM, 2 à 3× plus de place effective, "
            "aucune écriture sur le SSD) : sudo apt install systemd-zram-generator, puis "
            "/etc/systemd/zram-generator.conf avec zram-size = ram/2. Modification système : "
            "à décider par vous, je ne l'applique pas sans accord."
        )
        lines.append(
            f"swappiness actuel : {status.swappiness}. Sur ce portable, une valeur basse (10) "
            "garde les pages actives en RAM et évite d'écrire sur le SSD : "
            "sudo sysctl vm.swappiness=10 (temporaire) ou fichier /etc/sysctl.d/."
        )
    else:
        lines.append("zram est déjà actif : le swap est compressé, la saturation est moins coûteuse.")

    lines.append(
        "Remède durable n°2 — plafonner le swap d'une application goulue (cgroup v2, "
        "sans root pour votre session) : systemd-run --user --scope -p MemorySwapMax=512M "
        "opera   (l'application reste en RAM, elle ne peut plus inonder le swap)."
    )
    lines.append(
        "À court terme : fermer des onglets inutilisés (Opera/Firefox), quitter Claude Desktop "
        "après usage, et éviter Drift et un navigateur chargé en même temps si la RAM manque."
    )
    return lines
