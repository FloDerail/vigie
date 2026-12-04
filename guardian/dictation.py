"""Dictée vocale locale (parole → texte), moteur enfichable.

Aucun moteur de reconnaissance vocale n'est installé par défaut sur ce système :
ce module **détecte** ce qui est disponible, capture le microphone et transcrit,
puis peut transmettre le texte à un assistant IA (`linux-guardian ai`) et lire la
réponse à voix haute.

Rien n'est enregistré durablement : le fichier audio va dans le répertoire
temporaire de l'application et il est effacé après transcription.
"""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .util import run

#: Script Vosk constant (le chemin audio est passé en argument, jamais interpolé).
VOSK_SCRIPT = """
import json
import sys
import wave

from vosk import KaldiRecognizer, Model, SetLogLevel

SetLogLevel(-1)
model = Model(sys.argv[1])
with wave.open(sys.argv[2], "rb") as source:
    recognizer = KaldiRecognizer(model, source.getframerate())
    chunks = []
    while True:
        data = source.readframes(4000)
        if not data:
            break
        if recognizer.AcceptWaveform(data):
            chunks.append(json.loads(recognizer.Result()).get("text", ""))
    chunks.append(json.loads(recognizer.FinalResult()).get("text", ""))
print(" ".join(part for part in chunks if part).strip())
"""


@dataclass(frozen=True)
class Engine:
    """Moteur de reconnaissance vocale détecté."""

    name: str
    label: str
    kind: str  # "cli" | "python"
    binaries: tuple[str, ...] = ()
    module: str = ""
    note: str = ""

    def available(self) -> bool:
        if self.kind == "cli":
            return any(shutil.which(binary) for binary in self.binaries)
        try:
            __import__(self.module)
            return True
        except (ImportError, ValueError):
            return False

    def binary(self) -> str | None:
        for candidate in self.binaries:
            path = shutil.which(candidate)
            if path:
                return path
        return None


#: Moteurs connus, du plus léger au plus lourd.
ENGINES: tuple[Engine, ...] = (
    Engine(
        name="whisper.cpp",
        label="whisper.cpp (local, rapide, français correct)",
        kind="cli",
        binaries=("whisper-cli", "whisper-cpp", "main"),
        note="modèle GGML ~75 Mio à télécharger une fois",
    ),
    Engine(
        name="openai-whisper",
        label="Whisper (Python, local)",
        kind="python",
        module="whisper",
        note="pip install openai-whisper ; plus lourd, très bonne qualité",
    ),
    Engine(
        name="vosk",
        label="Vosk (local, léger, hors ligne)",
        kind="python",
        module="vosk",
        note="pip install vosk + modèle français ~50 Mio",
    ),
)

#: Outils de capture audio présents sur Zorin OS.
CAPTURE_BACKENDS: tuple[tuple[str, str], ...] = (
    ("pw-record", "PipeWire"),
    ("arecord", "ALSA"),
    ("parec", "PulseAudio"),
)


@dataclass
class DictationResult:
    ok: bool
    text: str = ""
    engine: str = ""
    seconds: float = 0.0
    detail: str = ""
    audio_seconds: float = 0.0


def detect_capture() -> str | None:
    for binary, _label in CAPTURE_BACKENDS:
        if shutil.which(binary):
            return binary
    return None


def detect_engines() -> list[Engine]:
    return [engine for engine in ENGINES if engine.available()]


def install_hint() -> str:
    """Piste d'installation, à valider explicitement par l'utilisateur."""
    return (
        "Aucun moteur de reconnaissance vocale n'est installé.\n"
        "Trois options, toutes locales (aucun audio envoyé sur Internet) :\n"
        "  1. whisper.cpp  : plus rapide sur CPU (paquet ou compilation), modèle fr ~75 Mio\n"
        "  2. vosk (pip)   : le plus léger, modèle fr ~50 Mio, hors ligne\n"
        "  3. openai-whisper (pip) : très précis, plus lourd (~1 Gio avec PyTorch)\n"
        "Dites-moi laquelle vous préférez : je prépare l'installation (elle nécessite votre accord)."
    )


def record(seconds: float = 8.0, path: Path | None = None, device: str = "") -> tuple[Path | None, str]:
    """Enregistre le microphone (16 kHz mono, 16 bits).

    `arecord` s'arrête seul après la durée demandée ; `pw-record` et `parec`
    sont interrompus par le délai du sous-processus, ce qui est normal ici.
    """
    backend = detect_capture()
    if backend is None:
        return None, "aucun outil de capture audio (pw-record, arecord, parec)"
    paths.ensure_dirs()
    target = path or (paths.tmp_dir() / f"dictee-{int(time.time())}.wav")
    duration = max(1, int(seconds))

    if backend == "arecord":
        command = ["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-d", str(duration)]
        if device:
            command[1:1] = ["-D", device]
        command.append(str(target))
        result = run(command, timeout=duration + 10)
        if result.returncode != 0:
            return None, (result.stderr or "enregistrement ALSA impossible").strip()[:200]
        return target, f"enregistré avec ALSA ({duration} s)"

    if backend == "pw-record":
        command = ["pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", str(target)]
    else:  # parec
        command = ["parec", "--rate=16000", "--channels=1", "--format=s16le", "--file-format=wav", str(target)]

    result = run(command, timeout=duration + 2)
    # Code 124 = interrompu par le délai, comportement attendu pour ces outils.
    if result.returncode not in (0, 124) or not target.exists():
        return None, (result.stderr or "capture audio impossible").strip()[:200]
    return target, f"enregistré avec {backend} ({duration} s)"


def transcribe(audio: Path, engine: Engine, model: str = "") -> tuple[str, str]:
    """Transcrit un fichier audio avec le moteur choisi."""
    if not audio.exists():
        return "", "fichier audio introuvable"

    if engine.name == "whisper.cpp":
        binary = engine.binary()
        if binary is None:
            return "", "binaire whisper.cpp introuvable"
        if not model or not Path(model).expanduser().exists():
            return "", "modèle whisper.cpp absent (configuration : dictation.whisper_model)"
        result = run(
            [binary, "-m", str(Path(model).expanduser()), "-f", str(audio), "-l", "fr", "-nt"],
            timeout=300,
        )
        text = (result.stdout or "").strip()
        return (text, "") if result.returncode == 0 else ("", (result.stderr or "").strip()[:200])

    if engine.name == "openai-whisper":
        result = run(
            [
                "whisper",
                str(audio),
                "--language",
                "fr",
                "--model",
                model or "base",
                "--output_format",
                "txt",
                "--output_dir",
                str(audio.parent),
            ],
            timeout=600,
        )
        if result.returncode != 0:
            return "", (result.stderr or "").strip()[:200]
        text_file = audio.with_suffix(".txt")
        if text_file.exists():
            text = text_file.read_text(encoding="utf-8").strip()
            text_file.unlink(missing_ok=True)
            return text, ""
        return (result.stdout or "").strip(), ""

    if engine.name == "vosk":
        if not model or not Path(model).expanduser().exists():
            return "", "modèle Vosk absent (configuration : dictation.vosk_model)"
        result = run(["python3", "-c", VOSK_SCRIPT, str(Path(model).expanduser()), str(audio)], timeout=300)
        text = (result.stdout or "").strip()
        return (text, "") if result.returncode == 0 else ("", (result.stderr or "").strip()[:200])

    return "", f"moteur inconnu : {engine.name}"


def dictate(
    seconds: float = 8.0,
    config=None,
    engine_name: str = "",
    model: str = "",
    keep_audio: bool = False,
) -> DictationResult:
    """Enregistre puis transcrit ; le fichier audio est effacé ensuite."""
    engines = detect_engines()
    if not engines:
        return DictationResult(False, detail=install_hint())

    engine = next((item for item in engines if item.name == engine_name), engines[0]) if engine_name else engines[0]
    if engine_name and engine.name != engine_name:
        return DictationResult(False, engine=engine_name, detail=f"moteur indisponible : {engine_name}")

    if not model and config is not None:
        model = str(config.get(f"dictation.{engine.name.replace('.', '_').replace('-', '_')}_model", ""))

    started = time.monotonic()
    audio, detail = record(seconds)
    if audio is None:
        return DictationResult(False, engine=engine.name, detail=detail)

    try:
        text, error = transcribe(audio, engine, model)
    finally:
        if not keep_audio:
            audio.unlink(missing_ok=True)
    duration = time.monotonic() - started
    if error:
        return DictationResult(False, engine=engine.name, detail=error, seconds=duration, audio_seconds=seconds)
    if not text:
        return DictationResult(
            False,
            engine=engine.name,
            detail="aucune parole reconnue",
            seconds=duration,
            audio_seconds=seconds,
        )
    return DictationResult(
        True, text=text, engine=engine.name, seconds=duration, audio_seconds=seconds, detail="transcription terminée"
    )


def describe_state(config=None) -> dict[str, object]:
    """État de la dictée : capture, moteurs, modèles configurés."""
    capture = detect_capture()
    engines = detect_engines()
    models: dict[str, str] = {}
    if config is not None:
        models = {
            engine.name: str(
                config.get(f"dictation.{engine.name.replace('.', '_').replace('-', '_')}_model", "")
            )
            for engine in ENGINES
        }
    return {
        "capture": capture,
        "engines": [engine.name for engine in engines],
        "engine_labels": [engine.label for engine in engines],
        "models": models,
        "ready": bool(capture and engines),
        "hint": "" if (capture and engines) else install_hint(),
    }
