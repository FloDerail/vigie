"""Dictée vocale locale (parole → texte), moteur enfichable.

Aucun moteur de reconnaissance vocale n'est installé par défaut sur ce système :
ce module **détecte** ce qui est disponible, capture le microphone et transcrit,
puis peut transmettre le texte à un assistant IA (`linux-guardian ai`) et lire la
réponse à voix haute.

Rien n'est enregistré durablement : le fichier audio va dans le répertoire
temporaire de l'application et il est effacé après transcription.
"""

from __future__ import annotations

import re
import shutil
import struct
import subprocess
import sys
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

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


#: Reconnaissance Vosk **en continu** : lit le PCM brut sur l'entrée standard et
#: publie une ligne JSON par hypothèse partielle (affichage en direct).
VOSK_STREAM_SCRIPT = """
import json
import sys

from vosk import KaldiRecognizer, Model, SetLogLevel

SetLogLevel(-1)
model = Model(sys.argv[1])
recognizer = KaldiRecognizer(model, 16000)
while True:
    data = sys.stdin.buffer.read(1600)
    if not data:
        break
    if recognizer.AcceptWaveform(data):
        text = json.loads(recognizer.Result()).get("text", "")
        if text.strip():
            print(json.dumps({"final": text}), flush=True)
    else:
        partial = json.loads(recognizer.PartialResult()).get("partial", "")
        if partial.strip():
            print(json.dumps({"partial": partial}), flush=True)
print(json.dumps({"final": json.loads(recognizer.FinalResult()).get("text", "")}), flush=True)
"""


@dataclass
class LiveTranscriber:
    """Transcrit pendant l'enregistrement pour afficher le texte au fil de l'eau.

    Les trames audio sont déposées dans une file : la capture n'est jamais
    ralentie par la reconnaissance. Aucune donnée ne quitte la machine.
    """

    interpreter: str = ""
    model: str = ""
    on_update: Callable[[str, str], None] | None = None
    process: subprocess.Popen | None = None
    _queue: Any = None
    _thread: Any = None
    finals: list[str] = field(default_factory=list)
    partial: str = ""
    error: str = ""

    def start(self) -> bool:
        import queue
        import threading

        if not self.interpreter or not self.model:
            return False
        try:
            self.process = subprocess.Popen(  # noqa: S603 - commande constante, sans shell
                [self.interpreter, "-c", VOSK_STREAM_SCRIPT, str(self.model)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError as error:
            self.error = f"flux impossible : {error}"
            return False
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()
        threading.Thread(target=self._write, daemon=True).start()
        return True

    def feed(self, frame: bytes) -> None:
        if self._queue is not None:
            self._queue.put(frame)

    def _write(self) -> None:
        assert self.process is not None and self.process.stdin is not None and self._queue is not None
        while True:
            frame = self._queue.get()
            if frame is None or frame == b"":
                break
            try:
                self.process.stdin.write(frame)
            except (BrokenPipeError, OSError):
                break
        try:
            self.process.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    def _read(self) -> None:
        import json

        assert self.process is not None and self.process.stdout is not None
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "partial" in message:
                self.partial = str(message["partial"])
            if "final" in message and str(message["final"]).strip():
                self.finals.append(str(message["final"]).strip())
                self.partial = ""
            if self.on_update is not None:
                self.on_update(self.partial, " ".join(self.finals))

    def finish(self, timeout: float = 20.0) -> str:
        """Ferme le flux et renvoie le texte final reconnu."""
        if self._queue is not None:
            self._queue.put(None)
        if self.process is not None:
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.process.terminate()
        if self._thread is not None:
            self._thread.join(timeout=3)
        return " ".join(part for part in [*self.finals, self.partial] if part).strip()


@dataclass(frozen=True)
class Engine:
    """Moteur de reconnaissance vocale détecté."""

    name: str
    label: str
    kind: str  # "cli" | "python"
    binaries: tuple[str, ...] = ()
    module: str = ""
    note: str = ""

    def available(self, python: str = "") -> bool:
        """Un moteur Python peut vivre dans l'environnement isolé de l'application."""
        if self.kind == "cli":
            return any(shutil.which(binary) for binary in self.binaries)
        interpreter = python or sys.executable
        result = run([interpreter, "-c", f"import {self.module}"], timeout=20)
        return result.returncode == 0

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
    # ALSA est prioritaire : `arecord -d` finalise correctement l'en-tête WAV.
    ("arecord", "ALSA"),
    ("pw-record", "PipeWire"),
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


def detect_engines(python: str = "") -> list[Engine]:
    return [engine for engine in ENGINES if engine.available(python)]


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


def _repair_wav(path: Path) -> bool:
    """Répare l'en-tête RIFF d'un WAV laissé incomplet par une interruption.

    `pw-record`/`parec` écrivent un en-tête provisoire ; s'ils sont arrêtés par un
    délai, les tailles RIFF/data restent fausses et le fichier est illisible.
    """
    try:
        content = bytearray(path.read_bytes())
    except OSError:
        return False
    if len(content) < 44 or content[:4] != b"RIFF" or content[8:12] != b"WAVE":
        return False
    data_index = content.find(b"data", 12, 64)
    if data_index < 0:
        return False
    size = len(content) - data_index - 8
    content[4:8] = (len(content) - 8).to_bytes(4, "little")
    content[data_index + 4 : data_index + 8] = size.to_bytes(4, "little")
    try:
        path.write_bytes(bytes(content))
    except OSError:
        return False
    return True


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
    _repair_wav(target)
    return target, f"enregistré avec {backend} ({duration} s)"


#: Format de capture en continu : 16 kHz, mono, 16 bits signé.
SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2
FRAME_SECONDS = 0.1
FRAME_BYTES = int(SAMPLE_RATE * FRAME_SECONDS) * SAMPLE_WIDTH
#: Plafond absolu : jamais d'écoute sans fin, même avec `max_seconds = 0`.
HARD_MAX_SECONDS = 600.0
#: En dessous, on considère le micro muet (échelle 16 bits).
MIN_SPEECH_THRESHOLD = 220.0


def _rms(frame: bytes) -> float:
    """Niveau efficace d'une trame PCM 16 bits signé petit-boutiste."""
    count = len(frame) // SAMPLE_WIDTH
    if not count:
        return 0.0
    samples = struct.unpack(f"<{count}h", frame[: count * SAMPLE_WIDTH])
    return (sum(sample * sample for sample in samples) / count) ** 0.5


def _capture_command(backend: str, device: str = "") -> list[str]:
    """Capture continue en PCM brut sur la sortie standard (jamais de shell)."""
    if backend == "arecord":
        command = ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(SAMPLE_RATE), "-c", "1"]
        if device:
            command[1:1] = ["-D", device]
        return command
    if backend == "pw-record":
        return ["pw-record", "--rate", str(SAMPLE_RATE), "--channels", "1", "--format", "s16", "--raw", "-"]
    return ["parec", f"--rate={SAMPLE_RATE}", "--channels=1", "--format=s16le", "--raw"]


def _stop_process(process: subprocess.Popen) -> None:
    """Arrête la capture : termine poliment, puis force si nécessaire."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:  # pragma: no cover - noyau bloqué
            pass


def record_until_silence(
    path: Path | None = None,
    silence_seconds: float = 1.2,
    start_timeout: float = 8.0,
    max_seconds: float = 120.0,
    threshold: float = 0.0,
    device: str = "",
    on_tick: Callable[[float, bool], None] | None = None,
    on_frame: Callable[[bytes], None] | None = None,
    stream=None,
) -> tuple[Path | None, str, float]:
    """Enregistre tant qu'on parle et s'arrête au silence.

    Aucune durée n'est imposée à la parole : la capture s'arrête dès que
    `silence_seconds` secondes de silence suivent une prise de parole. Elle
    s'arrête aussi après `start_timeout` si rien n'est dit, et au plus tard après
    `max_seconds` (plafond de sécurité, `0` = plafond absolu `HARD_MAX_SECONDS`).
    Le seuil de parole est calibré sur le bruit ambiant des 5 premières trames
    quand `threshold` vaut 0.

    `stream` permet d'injecter un flux déjà ouvert (tests) au lieu de lancer
    la capture système.
    """
    paths.ensure_dirs()
    target = path or (paths.tmp_dir() / f"dictee-{int(time.time())}.wav")
    process: subprocess.Popen | None = None

    if stream is None:
        backend = detect_capture()
        if backend is None:
            return None, "aucun outil de capture audio (arecord, pw-record, parec)", 0.0
        try:
            process = subprocess.Popen(  # noqa: S603 - commande constante, sans shell
                _capture_command(backend, device),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
        except OSError as error:
            return None, f"capture audio impossible : {error}", 0.0
        stream = process.stdout

    ceiling = float(max_seconds) if max_seconds and max_seconds > 0 else HARD_MAX_SECONDS
    ceiling_frames = max(1, int(min(ceiling, HARD_MAX_SECONDS) / FRAME_SECONDS))
    silence_frames = max(1, int(round(silence_seconds / FRAME_SECONDS)))
    start_frames = max(1, int(round(start_timeout / FRAME_SECONDS)))
    threshold_value = max(MIN_SPEECH_THRESHOLD, float(threshold or 0.0))
    fixed_threshold = bool(threshold and threshold > 0)

    frames: list[bytes] = []
    ambient: list[float] = []
    buffer = bytearray()
    last_speech = -1
    speech_frames = 0
    detail = "silence détecté"

    try:
        while len(frames) < ceiling_frames:
            chunk = stream.read(FRAME_BYTES)
            if not chunk:
                detail = "micro interrompu" if frames else "aucune donnée audio capturée"
                break
            buffer.extend(chunk)
            if len(buffer) < FRAME_BYTES:
                continue
            frame = bytes(buffer[:FRAME_BYTES])
            del buffer[:FRAME_BYTES]
            frames.append(frame)
            if on_frame is not None:
                on_frame(frame)
            level = _rms(frame)

            if len(ambient) < 5:
                ambient.append(level)
                if len(ambient) == 5 and not fixed_threshold:
                    # Plafonné : si l'on parle dès la première seconde, le seuil ne
                    # doit pas devenir inatteignable.
                    threshold_value = max(MIN_SPEECH_THRESHOLD, min(sorted(ambient)[2] * 3.0, 3000.0))

            if level >= threshold_value:
                speech_frames += 1
                last_speech = len(frames) - 1

            if on_tick is not None and len(frames) % 5 == 0:
                on_tick(len(frames) * FRAME_SECONDS, speech_frames > 0)

            if speech_frames >= 3 and len(frames) - 1 - last_speech >= silence_frames:
                detail = "silence détecté"
                break
            if speech_frames == 0 and len(frames) >= start_frames:
                detail = "aucune parole détectée"
                break
        else:  # pragma: no cover - atteint seulement si le plafond est bref
            detail = "plafond d'enregistrement atteint"
    finally:
        if process is not None:
            _stop_process(process)

    if speech_frames == 0:
        detail = "aucune parole détectée"
    elif len(frames) >= ceiling_frames:
        detail = "plafond d'enregistrement atteint"

    keep_until = len(frames)
    if last_speech >= 0:
        # On garde un demi-silence final : utile pour les derniers phonèmes.
        keep_until = min(len(frames), last_speech + max(2, silence_frames // 2))
    pcm = b"".join(frames[:keep_until])
    if not pcm:
        return None, detail, 0.0

    with wave.open(str(target), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(SAMPLE_WIDTH)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(pcm)
    return target, detail, round(keep_until * FRAME_SECONDS, 2)


def transcribe(audio: Path, engine: Engine, model: str = "", python: str = "") -> tuple[str, str]:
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
        interpreter = python or sys.executable
        result = run(
            [interpreter, "-c", VOSK_SCRIPT, str(Path(model).expanduser()), str(audio)], timeout=300
        )
        text = (result.stdout or "").strip()
        return (text, "") if result.returncode == 0 else ("", (result.stderr or "").strip()[:200])

    return "", f"moteur inconnu : {engine.name}"


def note_invocation(message: str) -> None:
    """Trace les déclenchements de dictée : prouve qu'un raccourci a bien agi.

    Écrit dans `~/.local/state/linux-guardian/dictation.log`, tronqué à 200
    lignes. Aucun contenu audio ni texte dicté n'y est enregistré.
    """
    try:
        paths.ensure_dirs()
        log = paths.state_dir() / "dictation.log"
        lines = log.read_text(encoding="utf-8").splitlines()[-199:] if log.exists() else []
        lines.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}")
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


#: Ponctuation **dictée à voix haute**, du plus long au plus court.
SPOKEN_PUNCTUATION: tuple[tuple[str, str], ...] = (
    ("un point d'interrogation", "?"),
    ("un point d’interrogation", "?"),
    ("point d'interrogation", "?"),
    ("point d’interrogation", "?"),
    ("point d interrogation", "?"),
    ("un point d'exclamation", "!"),
    ("un point d’exclamation", "!"),
    ("point d'exclamation", "!"),
    ("point d’exclamation", "!"),
    ("point d exclamation", "!"),
    ("ouvrez la parenthèse", "("),
    ("ouvre la parenthèse", "("),
    ("parenthèse ouvrante", "("),
    ("fermez la parenthèse", ")"),
    ("ferme la parenthèse", ")"),
    ("parenthèse fermante", ")"),
    ("ouvrez les guillemets", "«"),
    ("fermez les guillemets", "»"),
    ("retour à la ligne", "\n"),
    ("nouvelle ligne", "\n"),
    ("à la ligne", "\n"),
    ("un point-virgule", ";"),
    ("point-virgule", ";"),
    ("point virgule", ";"),
    ("deux-points", ":"),
    ("deux points", ":"),
    ("un point final", "."),
    ("point final", "."),
    ("une virgule", ","),
    ("virgule", ","),
    # « point » seul est traité plus bas, avec un garde-fou sur le mot suivant.
)

#: Expressions où « point » n'est pas une ponctuation : on n'y touche pas.
#: Les formes ponctuelles (« point-virgule », « point d'interrogation »…)
#: n'y figurent pas : la liste ci-dessus les traite avant « point ».
POINT_EXCEPTIONS: tuple[str, ...] = (
    "point de vue", "au point", "point fort", "point faible", "point commun",
    "point mort", "point de départ", "point d'eau", "point d’eau",
    "point sensible", "mise au point", "point info",
)

_SENTENCE_START = re.compile(r"(^|[.!?]\s+|\n\s*)([a-zà-öø-ÿ])")

#: « point » isolé : suivi d'un mot qui en fait un nom commun, on n'y touche pas.
_POINT_ONLY_RE = re.compile(
    r"\s*\bpoint\b"
    r"(?!\s+(?:à|a|de|du|des|dans|sur|sous|avec|sans|pour|par|que|qui|où|ou|si|en"
    r"|le|la|les|l|un|une|mon|ton|son|notre|votre|ce|cette|ces|est|sera|reste"
    r"|important|clé|clef|faible|fort|commun|mort|sensible|cardinal)\b)\s*",
    re.IGNORECASE,
)
#: Espace insécable avant la ponctuation double, comme le veut le français.
_DOUBLE_SPACED = ";:!?"


def _normalize_spacing(text: str) -> str:
    """Espaces français : rien avant . et ,, insécable avant ; : ! ?, un après."""
    result = re.sub(r"[ \t]+([.,])", r"\1", text)
    # Espace insécable avant la ponctuation double, qu'elle soit déjà espacée ou non.
    result = re.sub(r"[ \t]+([;:!?»])", "\u00a0\\1", result)
    result = re.sub(r"(?<=[^\s\n])([;:!?»])", "\u00a0\\1", result)
    result = re.sub(r"«[ \t]*", "«\u00a0", result)
    result = re.sub(r"([,;:!?”])(?=[^\s\d])", r"\1 ", result)
    result = re.sub(r"\.(?=[A-Za-zÀ-ÖØ-öø-ÿ])", ". ", result)
    result = re.sub(r"[ \t]{2,}", " ", result)
    result = re.sub(r" *\n *", "\n", result)
    return result.strip()


def spoken_punctuation_to_symbols(text: str) -> str:
    """Transforme la ponctuation dictée (« virgule », « point »…) en signes."""
    result = str(text or "")
    # 1. Mettre de côté les expressions figées, pour ne pas casser leur sens.
    for index, protected in enumerate(POINT_EXCEPTIONS):
        result = re.sub(
            r"\b" + re.escape(protected) + r"\b",
            f"\x00{index}\x00",
            result,
            flags=re.IGNORECASE,
        )
    # 2. Les formes les plus longues d'abord : « point final » avant « point ».
    for spoken, symbol in SPOKEN_PUNCTUATION:
        result = re.sub(
            r"\s*\b" + re.escape(spoken) + r"\b\s*",
            lambda _match, sign=symbol: sign,
            result,
            flags=re.IGNORECASE,
        )
    # 3. « point » seul, mais pas dans « un point à voir », « un point de plus »…
    result = _POINT_ONLY_RE.sub(". ", result)
    # 3. Restituer les expressions protégées.
    for index, protected in enumerate(POINT_EXCEPTIONS):
        result = result.replace(f"\x00{index}\x00", protected)
    return _normalize_spacing(result)


def _capitalize_sentences(text: str) -> str:
    """Majuscule en début de phrase, y compris après un point dicté."""
    return _SENTENCE_START.sub(
        lambda match: match.group(1) + match.group(2).upper(), text
    )


def clean_transcript(
    text: str, punctuate: bool = True, spoken_punctuation: bool = True
) -> str:
    """Nettoie la transcription : ponctuation dictée, majuscules, point final.

    Rien n'est inventé : seuls les mots de ponctuation réellement prononcés
    deviennent des signes, et un point final n'est ajouté qu'en l'absence de
    ponctuation terminale.
    """
    cleaned = " ".join(str(text or "").split()).strip()
    if not cleaned:
        return ""
    if spoken_punctuation:
        cleaned = spoken_punctuation_to_symbols(cleaned)
    if punctuate:
        cleaned = _capitalize_sentences(cleaned)
        if cleaned[-1] not in ".!?…":
            cleaned += "."
    return cleaned


def dictate(
    seconds: float | None = None,
    config=None,
    engine_name: str = "",
    model: str = "",
    keep_audio: bool = False,
) -> DictationResult:
    """Écoute jusqu'au silence, transcrit, puis efface l'audio.

    `seconds` n'impose plus une durée de parole : c'est le plafond de sécurité
    (`0` = illimité, l'écoute s'arrête uniquement au silence).
    """
    interpreter = str(config.get("dictation.python", "")) if config is not None else ""
    if not interpreter:
        interpreter = venv_python() or sys.executable
    engines = detect_engines(interpreter)
    if not engines:
        return DictationResult(False, detail=install_hint())

    engine = next((item for item in engines if item.name == engine_name), engines[0]) if engine_name else engines[0]
    if engine_name and engine.name != engine_name:
        return DictationResult(False, engine=engine_name, detail=f"moteur indisponible : {engine_name}")

    if not model and config is not None:
        keys = {
            "vosk": "dictation.vosk_model",
            "openai-whisper": "dictation.openai_whisper_model",
            "whisper.cpp": "dictation.whisper_model",
        }
        model = str(config.get(keys.get(engine.name, ""), ""))
    if model:
        model = str(Path(str(model)).expanduser())

    def setting(key: str, default):
        """Réglage `dictation.<clé>`, avec repli si la configuration est muette."""
        if config is None:
            return default
        value = config.get(f"dictation.{key}", default)
        return default if value is None else value

    limit = float(seconds) if seconds is not None else float(setting("max_seconds", 0) or 0)
    silence = float(setting("silence_seconds", 1.2) or 1.2)
    start_timeout = float(setting("start_timeout_seconds", 8) or 8)
    threshold = float(setting("silence_threshold", 0) or 0)

    from .hud import build_hud

    hud = build_hud(config)
    bubble = hud.show(
        "Dictée en cours",
        "Parlez — je m'arrête quand vous vous taisez",
        timeout_ms=12000,
    )

    progress: dict[str, object] = {"elapsed": 0.0, "speech": False, "done": False}

    def tick(elapsed: float, speech: bool) -> None:
        progress["elapsed"] = elapsed
        progress["speech"] = speech

    def ticker() -> None:
        """Rafraîchit la bulle pendant l'écoute (même bulle, jamais de doublon)."""
        last = -1
        while not progress["done"]:
            time.sleep(0.4)
            if progress["done"]:
                return
            whole = int(float(progress["elapsed"]))
            if whole == last:
                continue
            last = whole
            if progress["speech"]:
                bubble.update(f"J'écoute… {whole} s — silence = fin")
            else:
                bubble.update(f"Parlez maintenant… {whole} s")

    import threading

    watcher = threading.Thread(target=ticker, daemon=True)
    watcher.start()

    live: LiveTranscriber | None = None
    if engine.name == "vosk" and model and Path(model).expanduser().exists():
        def on_live(partial: str, finals: str) -> None:
            """Affiche la transcription au fil de l'eau dans la bulle."""
            shown = " ".join(part for part in (finals, partial) if part).strip()
            if shown:
                bubble.update(f"« {shown[-140:]} »", timeout_ms=15000)

        candidate = LiveTranscriber(interpreter=interpreter, model=str(Path(model).expanduser()), on_update=on_live)
        live = candidate if candidate.start() else None

    note_invocation(f"dictée démarrée (moteur {engine.name}, plafond {limit:g} s)")
    started = time.monotonic()
    audio, detail, audio_seconds = record_until_silence(
        silence_seconds=silence,
        start_timeout=start_timeout,
        max_seconds=limit,
        threshold=threshold,
        on_tick=tick,
        on_frame=live.feed if live is not None else None,
    )
    progress["done"] = True
    note_invocation(f"capture terminée : {detail} ({audio_seconds:.1f} s)")
    if audio is None:
        bubble.update("Micro indisponible", timeout_ms=5000)
        return DictationResult(False, engine=engine.name, detail=detail)
    if audio_seconds < 0.3:
        bubble.update("Aucune parole reconnue", timeout_ms=5000)
        if not keep_audio:
            audio.unlink(missing_ok=True)
        return DictationResult(False, engine=engine.name, detail=detail, audio_seconds=audio_seconds)

    text, error = "", ""
    if live is not None:
        # Le texte est déjà reconnu : on récupère la fin du flux, sans relire le fichier.
        note_invocation("finalisation du flux de reconnaissance")
        text = live.finish()
        if not keep_audio:
            audio.unlink(missing_ok=True)
    else:
        bubble.update("Transcription en cours…", timeout_ms=15000)
        try:
            text, error = transcribe(audio, engine, model, python=interpreter)
        finally:
            if not keep_audio:
                audio.unlink(missing_ok=True)
    duration = time.monotonic() - started
    if error:
        bubble.update("La transcription a échoué", timeout_ms=6000)
        return DictationResult(False, engine=engine.name, detail=error, seconds=duration, audio_seconds=audio_seconds)
    if not text:
        bubble.update("Aucune parole reconnue", timeout_ms=5000)
        return DictationResult(
            False,
            engine=engine.name,
            detail="aucune parole reconnue",
            seconds=duration,
            audio_seconds=audio_seconds,
        )
    punctuate = bool(setting("punctuate", True))
    spoken_punctuation = bool(setting("spoken_punctuation", True))
    cleaned = clean_transcript(text, punctuate, spoken_punctuation)
    note_invocation(f"transcription ok ({len(cleaned)} caractères)")
    bubble.update(cleaned[:160], title="Dictée terminée", timeout_ms=6000)
    return DictationResult(
        True,
        text=cleaned,
        engine=engine.name,
        seconds=duration,
        audio_seconds=audio_seconds,
        detail="transcription terminée",
    )


def venv_python() -> str | None:
    """Interpréteur de l'environnement isolé de Linux Guardian, s'il existe."""
    candidate = paths.data_dir() / "venv" / "bin" / "python"
    return str(candidate) if candidate.exists() else None


def describe_state(config=None) -> dict[str, object]:
    """État de la dictée : capture, moteurs, modèles configurés."""
    capture = detect_capture()
    interpreter = str(config.get("dictation.python", "")) if config is not None else ""
    if not interpreter:
        interpreter = venv_python() or sys.executable
    engines = detect_engines(interpreter)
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
        "python": interpreter,
        "ready": bool(capture and engines),
        "hint": "" if (capture and engines) else install_hint(),
    }
