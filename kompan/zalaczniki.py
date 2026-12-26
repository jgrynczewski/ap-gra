"""Recordings sent in mails (e.g. voice samples, a voice message): kept when
the mail comes and played on the screens of the message.

AP plays only .wav (an old pygame), and people send .mp3, .ogg, .flac, .wav:
here each one becomes a .wav like Piper's (16-bit mono, the same rate), with
"Nagranie 1 z 4." spoken before it - the user does not read the screen. Other
formats (.m4a from phones) are told as attachments that are not shown.

The .wav goes to the narrator's cache under the key of its screen text, so
the screen gets it like any other recording (audio_of).
"""

import array
import logging
import wave
from pathlib import Path

from engine import voice

logger = logging.getLogger(__name__)

# What is kept from a mail: a recording is a few MB; more is not a recording to listen to
MAX_BYTES = 15 * 1024 * 1024
MAX_RECORDINGS = 8
MAX_SECONDS = 10 * 60
EXTENSIONS = (".mp3", ".wav", ".ogg", ".oga", ".flac", ".m4a", ".aac", ".opus", ".amr", ".wma")
GAP_SECONDS = 0.5  # between "Nagranie 1 z 4." and the recording
LOUDEST = 0.9  # quiet recordings made louder up to this part of the scale
MAX_GAIN = 4.0

LABEL = "Nagranie {} z {}."
SCREEN = "Nagranie {} z {}: {}\nOd: {}, {}."
AGAIN_MARK = "\n(jeszcze raz)"


def is_recording(name: str, kind: str) -> bool:
    return kind.startswith("audio/") or name.lower().endswith(EXTENSIONS)


def save(folder: Path, files: list[dict]) -> list[dict]:
    """The recordings of a new mail on disk: [{"nazwa", "plik"}] ("plik" - the
    name in folder). Too big or too many - not kept (told as attachments)."""
    kept = []
    for n, item in enumerate(files[:MAX_RECORDINGS], start=1):
        data = item["dane"]
        if not data or len(data) > MAX_BYTES:
            logger.info("recording not kept bytes=%s", len(data or b""))
            continue
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{n}{Path(item['nazwa']).suffix.lower()[:6]}"
        (folder / name).write_bytes(data)
        kept.append({"nazwa": item["nazwa"], "plik": name})
    return kept


def screen_text(message: dict, number: int, count: int, name: str, when: str) -> str:
    """The text of the screen with the recording; the sender and the time make it
    one of a kind (the key of the recording, AP keeps recordings by name)."""
    return SCREEN.format(number, count, Path(name).stem or name, message["osoba"], when)


def decode(path: Path, rate: int) -> bytes | None:
    """16-bit mono samples at the rate; None - a format that cannot be played."""
    try:
        import miniaudio

        sound = miniaudio.decode_file(str(path), output_format=miniaudio.SampleFormat.SIGNED16,
                                      nchannels=1, sample_rate=rate)
    except Exception as error:  # noqa: BLE001 - an unknown format, a broken file
        logger.info("recording not decoded kind=%s suffix=%s", type(error).__name__, path.suffix)
        return None
    samples = sound.samples[:MAX_SECONDS * rate]
    loudest = max((abs(s) for s in samples), default=0)
    if loudest:
        gain = min(MAX_GAIN, LOUDEST * 32767 / loudest)
        if gain > 1.05:
            samples = array.array("h", (max(-32768, min(32767, int(s * gain))) for s in samples))
    return samples.tobytes()


def can_play(path: Path) -> bool:
    return decode(path, 8000) is not None


def make(narrator, source: Path, number: int, count: int, text: str) -> bool:
    """The .wav of a screen: "Nagranie 1 z 4." and the recording; False - not
    playable (the narrator is off, a format that cannot be played)."""
    if narrator is None:
        return False
    path = narrator.cache / f"{voice.key(text)}.wav"
    again = narrator.cache / f"{voice.key(text + AGAIN_MARK)}.wav"
    if path.exists() and again.exists():
        return True
    try:
        label = narrator.recording(LABEL.format(number, count))
        with wave.open(str(label), "rb") as wav:
            rate, width, channels = wav.getframerate(), wav.getsampwidth(), wav.getnchannels()
            spoken = wav.readframes(wav.getnframes())
    except Exception as error:  # noqa: BLE001 - Piper failed: AP reads the screen itself
        logger.warning("recording label failed kind=%s", type(error).__name__)
        return False
    if width != 2 or channels != 1:
        return False
    samples = decode(source, rate)
    if samples is None:
        return False
    for target in (path, again):  # "Posłuchaj jeszcze raz" - another screen text, the same sound
        partial = target.with_suffix(".part")
        with wave.open(str(partial), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(spoken + bytes(2 * int(rate * GAP_SECONDS)) + samples)
        partial.replace(target)
    return True
