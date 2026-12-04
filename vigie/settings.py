"""Réglages modifiables : une seule description, partagée par l'interface et la CLI.

Chaque réglage déclare sa clé pointée (`voice.enabled`), son type, sa valeur par
défaut, ses bornes et la page de préférences où il apparaît. L'interface graphique
et `vigie settings` construisent leurs contrôles à partir de cette même
liste : impossible d'avoir un réglage visible mais non appliqué, ou l'inverse.

Aucun réglage n'est écrit sans une action explicite de l'utilisateur.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config, load_config
from .util import run

BOOL = "bool"
INT = "int"
FLOAT = "float"
CHOICE = "choice"

#: Ordre d'affichage des pages.
GROUPS: tuple[tuple[str, str], ...] = (
    ("general", "Général"),
    ("protection", "Protection"),
    ("thresholds", "Seuils d'alerte"),
    ("blackbox", "Boîte noire"),
    ("voice", "Voix et dictée"),
    ("ai", "Assistant IA"),
)


@dataclass(frozen=True)
class Setting:
    """Un réglage : clé de configuration, libellé, bornes, page."""

    key: str
    label: str
    kind: str
    default: Any
    group: str
    help: str = ""
    minimum: float | None = None
    maximum: float | None = None
    step: float = 1.0
    choices: tuple[str, ...] = ()

    @property
    def label_short(self) -> str:
        return self.label


SETTINGS: tuple[Setting, ...] = (
    # --- général ---------------------------------------------------------
    Setting(
        key="general.interval_seconds",
        label="Fréquence de surveillance (secondes)",
        kind=INT,
        default=5,
        group="general",
        minimum=2,
        maximum=60,
        help="Un intervalle court consomme un peu plus de CPU ; 5 s suffit pour prévenir à temps.",
    ),
    Setting(
        key="general.sample_interval_seconds",
        label="Intervalle d'enregistrement des mesures (secondes)",
        kind=INT,
        default=30,
        group="general",
        minimum=10,
        maximum=300,
        step=10,
        help="Alimente les courbes et l'historique.",
    ),
    Setting(
        key="general.retention_days",
        label="Durée de conservation de l'historique (jours)",
        kind=INT,
        default=14,
        group="general",
        minimum=1,
        maximum=365,
        help="Au-delà, les anciennes mesures sont élaguées (votre base reste locale).",
    ),
    Setting(
        key="protection.notification_cooldown_seconds",
        label="Temporisation entre deux alertes identiques (secondes)",
        kind=INT,
        default=600,
        group="protection",
        minimum=60,
        maximum=3600,
        step=60,
    ),
    # --- protection ------------------------------------------------------
    Setting(
        key="protection.auto_corrections",
        label="Corrections automatiques (niveau 2)",
        kind=BOOL,
        default=True,
        group="protection",
        help="Uniquement des actions sûres : ses propres fichiers temporaires, sa propre mémoire.",
    ),
    Setting(
        key="protection.dry_run",
        label="Mode simulation (DRY RUN)",
        kind=BOOL,
        default=False,
        group="protection",
        help="N'exécute aucune correction, affiche seulement ce qui serait fait.",
    ),
    # --- seuils ----------------------------------------------------------
    Setting(
        key="thresholds.memory.warn_percent",
        label="Mémoire : seuil d'avertissement (%)",
        kind=INT,
        default=85,
        group="thresholds",
        minimum=50,
        maximum=98,
    ),
    Setting(
        key="thresholds.memory.critical_percent",
        label="Mémoire : seuil critique (%)",
        kind=INT,
        default=93,
        group="thresholds",
        minimum=60,
        maximum=99,
    ),
    Setting(
        key="thresholds.swap.warn_percent",
        label="Swap : seuil d'avertissement (%)",
        kind=INT,
        default=60,
        group="thresholds",
        minimum=20,
        maximum=95,
    ),
    Setting(
        key="thresholds.swap.critical_percent",
        label="Swap : seuil critique (%)",
        kind=INT,
        default=85,
        group="thresholds",
        minimum=40,
        maximum=99,
    ),
    Setting(
        key="thresholds.cpu.warn_percent",
        label="Processeur : seuil d'avertissement (%)",
        kind=INT,
        default=85,
        group="thresholds",
        minimum=30,
        maximum=99,
    ),
    # --- voix et dictée --------------------------------------------------
    Setting(
        key="voice.enabled",
        label="Annonces vocales des alertes",
        kind=BOOL,
        default=False,
        group="voice",
        help="Utilise speech-dispatcher (déjà présent sur Ubuntu/Zorin). Aucune donnée ne sort de la machine.",
    ),
    Setting(
        key="voice.min_severity",
        label="Gravité minimale annoncée",
        kind=CHOICE,
        default="critical",
        group="voice",
        choices=("critical", "warning", "info"),
    ),
    Setting(
        key="voice.rate",
        label="Débit de la voix",
        kind=INT,
        default=0,
        group="voice",
        minimum=-50,
        maximum=50,
        step=5,
        help="Négatif = plus lent.",
    ),
    Setting(
        key="voice.volume",
        label="Volume de la voix",
        kind=INT,
        default=-10,
        group="voice",
        minimum=-100,
        maximum=0,
        step=5,
    ),
    Setting(
        key="voice.cooldown_seconds",
        label="Temporisation entre deux annonces (secondes)",
        kind=INT,
        default=120,
        group="voice",
        minimum=10,
        maximum=900,
        step=10,
    ),
    Setting(
        key="voice.max_per_hour",
        label="Nombre maximal d'annonces par heure",
        kind=INT,
        default=6,
        group="voice",
        minimum=1,
        maximum=60,
    ),
    Setting(
        key="dictation.bubble",
        label="Bulle d'état pendant la dictée",
        kind=BOOL,
        default=True,
        group="voice",
        help="Fenêtre flottante sans vol de focus ; visible même en « Ne pas déranger ».",
    ),
    Setting(
        key="dictation.bubble_anchor",
        label="Position de la bulle",
        kind=CHOICE,
        default="bas",
        group="voice",
        choices=("bas", "haut"),
        help="« bas » place la bulle au centre, en bas de l'écran principal.",
    ),
    Setting(
        key="dictation.type_into_field",
        label="Écrire dans le champ actif (AT-SPI)",
        kind=BOOL,
        default=True,
        group="voice",
        help="Le texte n'est inséré que si un champ éditable a réellement le focus.",
    ),
    Setting(
        key="dictation.keyboard_injection",
        label="Injection clavier (terminaux, Chromium)",
        kind=BOOL,
        default=True,
        group="voice",
        help="Utilise ydotool pour écrire là où AT-SPI ne voit aucun champ (terminal, Opera/Chrome sans accessibilité).",
    ),
    Setting(
        key="dictation.punctuate",
        label="Majuscule initiale et point final",
        kind=BOOL,
        default=True,
        group="voice",
    ),
    Setting(
        key="dictation.silence_seconds",
        label="Silence qui termine la dictée (secondes)",
        kind=FLOAT,
        default=1.2,
        group="voice",
        minimum=0.4,
        maximum=5.0,
        step=0.2,
    ),
    Setting(
        key="dictation.start_timeout_seconds",
        label="Abandon si aucune parole (secondes)",
        kind=FLOAT,
        default=8.0,
        group="voice",
        minimum=3.0,
        maximum=30.0,
        step=1.0,
    ),
    Setting(
        key="dictation.max_seconds",
        label="Plafond d'enregistrement (0 = aucune limite)",
        kind=INT,
        default=0,
        group="voice",
        minimum=0,
        maximum=600,
        step=30,
    ),
    Setting(
        key="dictation.spoken_punctuation",
        label="Ponctuation dictée (virgule, point, point d'interrogation…)",
        kind=BOOL,
        default=True,
        group="voice",
        help="Les mots de ponctuation prononcés deviennent des signes ; « point de vue » reste intact.",
    ),
    Setting(
        key="dictation.speak_transcript",
        label="Lire la transcription à voix haute",
        kind=BOOL,
        default=True,
        group="voice",
        help="La phrase dictée est prononcée après son écriture, pour l'entendre dans tous les éditeurs.",
    ),
    Setting(
        key="dictation.then_ask",
        label="Envoyer la dictée à l'assistant IA",
        kind=BOOL,
        default=False,
        group="voice",
    ),
    # --- boîte noire anti-gel --------------------------------------------
    Setting(
        key="blackbox.enabled",
        label="Enregistrer l'état du poste en continu (boîte noire)",
        kind=BOOL,
        default=True,
        group="blackbox",
        help="Après un gel complet, le dernier état écrit permet de comprendre ce qui s'est passé.",
    ),
    Setting(
        key="blackbox.interval_seconds",
        label="Intervalle des instantanés (secondes)",
        kind=INT,
        default=5,
        group="blackbox",
        minimum=2,
        maximum=60,
        step=1,
        help="5 s couvre une heure de gel en moins de 3 Mio.",
    ),
    Setting(
        key="blackbox.max_megabytes",
        label="Taille maximale du journal (Mio)",
        kind=INT,
        default=8,
        group="blackbox",
        minimum=1,
        maximum=64,
        step=1,
    ),
    Setting(
        key="blackbox.gap_seconds",
        label="Trou considéré comme un gel (secondes)",
        kind=INT,
        default=90,
        group="blackbox",
        minimum=30,
        maximum=600,
        step=10,
    ),
    # --- assistant IA ----------------------------------------------------
    Setting(
        key="ai.enabled",
        label="Autoriser l'analyse par un assistant",
        kind=BOOL,
        default=True,
        group="ai",
        help="Aucun appel automatique : seule une action explicite envoie des données.",
    ),
    Setting(
        key="ai.provider",
        label="Assistant utilisé",
        kind=CHOICE,
        default="auto",
        group="ai",
        choices=("auto", "vibe", "claude", "gemini", "ollama"),
        help="« auto » choisit le premier CLI déjà authentifié sur la machine.",
    ),
    Setting(
        key="ai.hours",
        label="Fenêtre d'historique transmise (heures)",
        kind=INT,
        default=6,
        group="ai",
        minimum=1,
        maximum=48,
    ),
    Setting(
        key="ai.timeout_seconds",
        label="Délai maximal d'une analyse (secondes)",
        kind=INT,
        default=180,
        group="ai",
        minimum=30,
        maximum=900,
        step=30,
    ),
    Setting(
        key="ai.speak",
        label="Prononcer le résumé de l'analyse",
        kind=BOOL,
        default=False,
        group="ai",
        help="Nécessite les annonces vocales ci-dessus.",
    ),
)

#: Accès rapide par clé.
BY_KEY: dict[str, Setting] = {setting.key: setting for setting in SETTINGS}


def for_group(group: str) -> list[Setting]:
    return [setting for setting in SETTINGS if setting.group == group]


def current(config: Config | None = None) -> dict[str, Any]:
    """Valeurs actuelles, telles que l'interface doit les afficher."""
    config = config or load_config()
    return {setting.key: config.get(setting.key, setting.default) for setting in SETTINGS}


def _coerce(setting: Setting, value: Any) -> tuple[Any, str]:
    """Convertit et borne une valeur ; renvoie (valeur, message d'erreur)."""
    if setting.kind == BOOL:
        if isinstance(value, bool):
            return value, ""
        text = str(value).strip().lower()
        if text in ("true", "1", "oui", "on", "yes"):
            return True, ""
        if text in ("false", "0", "non", "off", "no"):
            return False, ""
        return setting.default, f"{setting.label} : valeur booléenne attendue"
    if setting.kind == CHOICE:
        text = str(value).strip()
        if text in setting.choices:
            return text, ""
        return setting.default, f"{setting.label} : choisir parmi {', '.join(setting.choices)}"
    if setting.kind in (INT, FLOAT):
        try:
            number = int(value) if setting.kind == INT else float(str(value).replace(",", "."))
        except (TypeError, ValueError):
            return setting.default, f"{setting.label} : nombre attendu"
        if setting.minimum is not None and number < setting.minimum:
            return setting.minimum, ""
        if setting.maximum is not None and number > setting.maximum:
            return setting.maximum, ""
        return number, ""
    return value, ""


def normalise(values: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Ne garde que les clés connues, convertit et borne ; renvoie les erreurs."""
    cleaned: dict[str, Any] = {}
    errors: list[str] = []
    for key, value in values.items():
        setting = BY_KEY.get(key)
        if setting is None:
            errors.append(f"réglage inconnu : {key}")
            continue
        converted, message = _coerce(setting, value)
        if message:
            errors.append(message)
        cleaned[key] = converted
    return cleaned, errors


def _cross_checks(values: dict[str, Any], config: Config) -> list[str]:
    """Cohérence entre deux réglages liés (un avertissement avant le critique)."""
    problems: list[str] = []
    for group in ("memory", "swap"):
        warn_key = f"thresholds.{group}.warn_percent"
        critical_key = f"thresholds.{group}.critical_percent"
        warn = values.get(warn_key, config.get(warn_key, 0))
        critical = values.get(critical_key, config.get(critical_key, 100))
        if float(warn) >= float(critical):
            problems.append(
                f"{group} : l'avertissement ({warn} %) doit rester inférieur au seuil critique ({critical} %)"
            )
    return problems


def changes(
    values: dict[str, Any], config: Config | None = None
) -> dict[str, tuple[Any, Any]]:
    """Différences entre les valeurs proposées et la configuration actuelle."""
    config = config or load_config()
    cleaned, _errors = normalise(values)
    modified: dict[str, tuple[Any, Any]] = {}
    for key, value in cleaned.items():
        before = config.get(key, BY_KEY[key].default)
        if before != value:
            modified[key] = (before, value)
    return modified


def apply(values: dict[str, Any], config: Config | None = None, save: bool = True) -> tuple[dict[str, Any], list[str], Path | None]:
    """Applique puis enregistre les réglages ; renvoie (modifiés, erreurs, chemin).

    Rien n'est écrit si une valeur est invalide : la configuration reste intacte.
    """
    config = config or load_config()
    cleaned, errors = normalise(values)
    errors.extend(_cross_checks(cleaned, config))
    if errors:
        return {}, errors, None
    modified = changes(cleaned, config)
    if not modified:
        return {}, [], None
    for key, (_before, after) in modified.items():
        config.set(key, after)
    path = config.save() if save else None
    return modified, [], path


def restart_daemon() -> tuple[bool, str]:
    """Redémarre le service utilisateur pour appliquer les réglages.

    Le service est propre à l'utilisateur : aucun privilège, aucune action sur le
    système hors de `~/.config/systemd/user`.
    """
    status = run(["systemctl", "--user", "is-active", "vigie.service"], timeout=10)
    if status.returncode != 0:
        return False, "service non actif : les réglages s'appliqueront au prochain démarrage"
    result = run(["systemctl", "--user", "restart", "vigie.service"], timeout=30)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:160]
        return False, f"redémarrage impossible : {detail or 'code ' + str(result.returncode)}"
    return True, "service redémarré : réglages actifs"


def describe(config: Config | None = None) -> list[str]:
    """Lignes lisibles pour la CLI (`vigie settings`)."""
    config = config or load_config()
    lines: list[str] = []
    for code, label in GROUPS:
        lines.append(f"[{label}]")
        for setting in for_group(code):
            value = config.get(setting.key, setting.default)
            lines.append(f"  {setting.key:42s} {value}")
        lines.append("")
    return lines


def parse_assignments(pairs: list[str]) -> tuple[dict[str, str], list[str]]:
    """Analyse `clé=valeur` depuis la ligne de commande."""
    values: dict[str, str] = {}
    errors: list[str] = []
    for pair in pairs:
        if "=" not in pair:
            errors.append(f"format attendu clé=valeur : {pair}")
            continue
        key, raw = pair.split("=", 1)
        values[key.strip()] = raw.strip()
    return values, errors
