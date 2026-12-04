"""Analyse assistée par un assistant IA en ligne de commande (Vibe/Mistral, Claude, Gemini…).

Principes :

* **jamais d'appel automatique** : seule une demande explicite de l'utilisateur
  déclenche l'envoi ;
* **aucune clé d'API stockée** : on réutilise l'authentification déjà en place
  dans les CLI de l'utilisateur ;
* **aucun shell** : commandes construites en listes d'arguments ;
* **données anonymisées** : seuls des agrégats et messages nettoyés sont envoyés,
  jamais le contenu d'un document ni un chemin personnel ;
* **prompt écrit dans un fichier temporaire** appartenant à l'application, effacé
  après l'appel ;
* **coût et durée bornés** (options dédiées + délai maximal).
"""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import __version__, paths
from .util import anonymize, run

_ANSI_RE = re.compile(r"\x1B\[[0-9;?]*[A-Za-z]")

#: Messages renvoyés par les CLI qui signifient « pas d'analyse disponible ».
CLI_ERROR_PATTERNS: tuple[tuple[str, str], ...] = (
    ("hit your weekly limit", "quota hebdomadaire atteint (Claude)"),
    ("hit your usage limit", "quota d'utilisation atteint"),
    ("rate limit", "limite de débit atteinte"),
    ("resets ", "quota épuisé, réinitialisation à venir"),
    ("not signed in", "assistant non connecté"),
    ("please log in", "assistant non connecté"),
    ("auth login", "session expirée : reconnectez l'assistant"),
    ("invalid api key", "clé d'API invalide"),
    ("api key", "clé d'API manquante ou invalide"),
    ("quota", "quota atteint"),
    ("network error", "erreur réseau"),
    ("connection refused", "connexion refusée"),
)


def detect_cli_error(text: str) -> str | None:
    """Repère une réponse qui est en réalité un message d'erreur du CLI.

    Seul le début de la sortie est examiné : les CLI placent leurs messages
    d'erreur en tête, ce qui évite de confondre une analyse légitime qui
    mentionnerait par exemple un « quota ».
    """
    lowered = text[:400].lower()
    for pattern, label in CLI_ERROR_PATTERNS:
        if pattern in lowered:
            return label
    return None


@dataclass(frozen=True)
class Provider:
    """Un assistant accessible en ligne de commande."""

    name: str
    label: str
    binary: str
    args: tuple[str, ...] = ()
    stdin_prompt: bool = False
    note: str = ""

    def available(self) -> bool:
        return shutil.which(self.binary) is not None


#: Fournisseurs connus, testés dans cet ordre lorsque `provider = "auto"`.
PROVIDERS: tuple[Provider, ...] = (
    Provider(
        name="vibe",
        label="Mistral Vibe",
        binary="vibe",
        args=("--output", "text", "--max-turns", "2", "--max-price", "0.15"),
        stdin_prompt=False,
        note="mode programmatique (prompt transmis par fichier)",
    ),
    Provider(
        name="claude",
        label="Claude Code",
        binary="claude",
        args=("-p", "--output-format", "text"),
        stdin_prompt=True,
        note="mode --print, prompt par entrée standard",
    ),
    Provider(
        name="gemini",
        label="Gemini CLI",
        binary="gemini",
        args=("-p",),
        stdin_prompt=True,
        note="mode non interactif",
    ),
    Provider(
        name="ollama",
        label="Ollama (local, hors ligne)",
        binary="ollama",
        args=("run",),
        stdin_prompt=True,
        note="modèle local : aucune donnée ne quitte la machine",
    ),
)

#: Consignes imposées à l'assistant, cohérentes avec la charte de sécurité.
SYSTEM_INSTRUCTIONS = """Tu analyses un rapport de surveillance d'un poste Linux.
Contexte : il est décrit par le rapport lui-même, dans son bloc « profil »
(distribution, noyau, session, bureau, processeur, mémoire, swap, GPU, pilote,
Mesa, écrans). Ne présuppose aucune machine particulière : appuie-toi uniquement
sur ces valeurs, et dis-le si le profil est incomplet.
Symptôme étudié : gels complets (souris, clavier, affichage figés) après une à deux heures
d'utilisation, avec plusieurs navigateurs, un éditeur de code et un logiciel de montage vidéo.

Règles de réponse :
- réponds en français, 250 mots maximum ;
- structure exactement en trois blocs : "Résumé :", "Causes probables :", "Actions sûres :" ;
- appuie chaque hypothèse sur une donnée chiffrée du rapport ;
- ne propose jamais drop_caches, ni de tuer un processus à cause de sa RAM, ni de fermer Drift,
  ni de redémarrer GNOME/Wayland/le noyau, ni de modifier le noyau ou le BIOS ;
- toute modification système (swap, zram, pilote, paquet) doit être présentée comme
  nécessitant l'accord explicite de l'utilisateur ;
- si les données ne suffisent pas, dis-le clairement et indique quelle mesure ajouter.
"""


@dataclass
class AiResult:
    """Résultat d'une analyse."""

    ok: bool
    provider: str
    text: str
    prompt: str
    duration_seconds: float
    error: str = ""

    def summary(self, limit: int = 240) -> str:
        """Extrait court et prononçable pour une annonce vocale."""
        cleaned = _ANSI_RE.sub("", self.text).strip()
        if not cleaned:
            return ""
        match = re.search(r"Résumé\s*:\s*(.+)", cleaned, re.IGNORECASE | re.DOTALL)
        candidate = match.group(1) if match else cleaned
        # Une seule phrase : la première ligne du bloc « Résumé ».
        candidate = candidate.splitlines()[0] if candidate else ""
        for separator in (". ", "; "):
            index = candidate.find(separator)
            if 0 < index < limit:
                candidate = candidate[: index + 1]
                break
        candidate = re.sub(r"[`*_#>]", "", candidate)
        return re.sub(r"\s+", " ", candidate).strip()[:limit]


def available_providers(config: Any = None) -> list[Provider]:
    return [provider for provider in PROVIDERS if provider.available()]


def resolve_provider(config: Any, requested: str | None = None) -> Provider | None:
    """Choisit le fournisseur demandé, sinon le premier disponible."""
    name = (requested or str(config.get("ai.provider", "auto"))).lower()
    if name and name != "auto":
        for provider in PROVIDERS:
            if provider.name == name and provider.available():
                return provider
        return None
    for provider in PROVIDERS:
        if provider.available():
            return provider
    return None


def build_command(provider: Provider, prompt_path: Path, config: Any, timeout: float) -> list[str]:
    """Construit la ligne de commande (liste, sans shell)."""
    args = list(provider.args)
    if provider.name == "vibe":
        args = args + ["--prompt-file", str(prompt_path)]
        time_limit = str(max(30, int(timeout)))
        args += ["--time-limit", time_limit]
    elif provider.name == "ollama":
        model = str(config.get("ai.local_model", "llama3.2"))
        args = args + [model]
    return [provider.binary, *args]


def build_prompt(context: dict[str, Any], question: str) -> str:
    """Assemble le prompt : consignes, données anonymisées, question."""
    # Défense en profondeur : même un contexte déjà nettoyé est ré-anonymisé ici,
    # de sorte qu'aucun chemin personnel, courriel ou URL ne puisse être transmis.
    payload = anonymize(json.dumps(context, ensure_ascii=False, indent=1, default=str))
    return (
        f"{SYSTEM_INSTRUCTIONS}\n"
        f"--- RAPPORT (Vigie {__version__}, données anonymisées) ---\n"
        f"{payload}\n"
        f"--- FIN DU RAPPORT ---\n\n"
        f"Question de l'utilisateur : {question.strip()}\n"
    )


def build_context(config: Any, hours: float = 6.0, max_events: int = 40) -> dict[str, Any]:
    """Extrait compact et déjà anonymisé du diagnostic (aucun contenu personnel)."""
    from .diagnostics.report import build_report_data

    report = build_report_data(hours=hours, anonymize_output=True)
    profile = report.get("profile", {})

    def slim_event(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "date": event.get("date"),
            "gravite": event.get("severity"),
            "categorie": event.get("category"),
            "ressource": event.get("resource"),
            "processus": event.get("process"),
            "message": str(event.get("message", ""))[:300],
        }

    return {
        "profil": {
            "distribution": profile.get("distribution"),
            "noyau": profile.get("kernel"),
            "session": profile.get("session"),
            "bureau": profile.get("desktop"),
            "processeur": profile.get("cpu"),
            "memoire_gio": profile.get("memory_total_gb"),
            "swap_gio": profile.get("swap_total_gb"),
            "gpu": profile.get("gpu"),
            "pilote": profile.get("driver"),
            "mesa": profile.get("mesa"),
            "ecrans": profile.get("screens"),
        },
        "volumes": report.get("counts", {}),
        "periode_heures": hours,
        "evenements_recents": [slim_event(event) for event in report.get("events", [])[:max_events]],
        "anomalies_journal": [
            {
                "date": finding.get("category"),
                "gravite": finding.get("severity"),
                "message": str(finding.get("message", ""))[:240],
                "occurrences": finding.get("occurrences"),
            }
            for finding in report.get("journal_findings", [])[:15]
        ],
        "demarrages": report.get("boots", [])[:5],
        "recommandations_actuelles": report.get("recommendations", []),
    }


def _invoke(provider: Provider, prompt: str, config: Any, timeout: float) -> AiResult:
    """Exécute un assistant : fichier de prompt privé, sortie capturée, nettoyage garanti."""
    started = time.monotonic()
    paths.ensure_dirs()
    prompt_path = paths.tmp_dir() / f"prompt-{int(time.time() * 1000)}-{provider.name}.txt"
    prompt_path.write_text(prompt, encoding="utf-8")
    try:
        prompt_path.chmod(0o600)
    except OSError:
        pass

    command = build_command(provider, prompt_path, config, timeout)
    stdin_handle = None
    try:
        if provider.stdin_prompt:
            stdin_handle = prompt_path.open("r", encoding="utf-8")
        result = run(command, timeout=timeout, stdin=stdin_handle)
    except Exception as exc:  # noqa: BLE001 - une analyse ne doit jamais faire tomber le service
        return AiResult(False, provider.name, "", prompt, time.monotonic() - started, f"erreur : {exc}")
    finally:
        if stdin_handle is not None:
            stdin_handle.close()
        try:
            prompt_path.unlink(missing_ok=True)
        except OSError:
            pass

    duration = time.monotonic() - started
    output = _ANSI_RE.sub("", result.stdout or "").strip()
    output = output[: int(config.get("ai.max_output_chars", 8000))]

    if result.returncode == 124:
        return AiResult(False, provider.name, output, prompt, duration, "délai dépassé")
    if not output:
        detail = _ANSI_RE.sub("", (result.stderr or "").strip())[:300]
        return AiResult(
            False, provider.name, "", prompt, duration, detail or f"aucune réponse (code {result.returncode})"
        )

    error = detect_cli_error(output)
    if error is not None:
        return AiResult(False, provider.name, output, prompt, duration, error)
    if result.returncode != 0:
        return AiResult(False, provider.name, output, prompt, duration, f"code {result.returncode}")
    return AiResult(True, provider.name, output, prompt, duration)


def ask(
    question: str,
    config: Any,
    provider_name: str | None = None,
    hours: float = 6.0,
    timeout: float | None = None,
    print_prompt: bool = False,
    fallback: bool = True,
) -> AiResult:
    """Envoie le diagnostic à un assistant et renvoie son analyse.

    En mode « auto », si le premier assistant échoue (quota, session expirée…),
    les suivants sont essayés automatiquement.
    """
    requested = provider_name or str(config.get("ai.provider", "auto"))
    provider = resolve_provider(config, provider_name)
    if provider is None:
        return AiResult(
            ok=False,
            provider=requested,
            text="",
            prompt="",
            duration_seconds=0.0,
            error=(
                "aucun assistant disponible en ligne de commande "
                "(installés possibles : vibe, claude, gemini, ollama)"
            ),
        )

    limit = float(timeout if timeout is not None else config.get("ai.timeout_seconds", 180))
    context = build_context(config, hours=hours)
    prompt = build_prompt(context, question)
    if print_prompt:
        return AiResult(ok=True, provider=provider.name, text="", prompt=prompt, duration_seconds=0.0)

    explicit = bool(provider_name) or requested.lower() not in {"", "auto"}
    candidates = [provider]
    if fallback and not explicit:
        candidates += [item for item in available_providers(config) if item.name != provider.name]

    failures: list[str] = []
    for candidate in candidates:
        result = _invoke(candidate, prompt, config, limit)
        if result.ok:
            if failures:
                result.error = " ; ".join(failures)
            return result
        failures.append(f"{candidate.name} : {result.error}")

    last = AiResult(
        ok=False,
        provider=candidates[-1].name,
        text="",
        prompt=prompt,
        duration_seconds=0.0,
        error=" ; ".join(failures) or "échec inconnu",
    )
    return last


def describe_providers() -> list[dict[str, Any]]:
    """État des assistants détectés, pour l'affichage CLI et le tableau de bord."""
    return [
        {
            "nom": provider.name,
            "libelle": provider.label,
            "disponible": provider.available(),
            "commande": " ".join([provider.binary, *provider.args]),
            "note": provider.note,
        }
        for provider in PROVIDERS
    ]
