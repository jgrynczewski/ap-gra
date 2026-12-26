"""Recordings sent in mails (e.g. voice samples, a voice message): kept when
the mail comes and played on the screens of the message.

AP plays only .wav (an old pygame), and people send .mp3, .ogg, .flac, .wav:
here each one becomes a .wav like Piper's (16-bit mono, the same rate), with
"Nagranie 1 z 4: glos A." spoken before it - the user does not read the screen. Other
formats (.m4a from phones) are told as attachments that are not shown.

The .wav goes to the narrator's cache under the key of its screen text, so
the screen gets it like any other recording (audio_of). AP keeps recordings
by name, so the screen text of every recording is one of a kind (kept in the
message: "tekst").
"""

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
CONVERTED = ".pcm"  # the decoded samples next to the file from the mail

LABEL = "Nagranie {} z {}: {}."  # with the name: "glos_B" - the sender may ask for a letter
NAME_CHARS = 40
SCREEN = "Nagranie {} z {}: {}\nOd: {}, {}."
AGAIN_MARK = "\n(jeszcze raz)"


def is_recording(name: str, kind: str) -> bool:
    return kind.startswith("audio/") or name.lower().endswith(EXTENSIONS)


def save(folder: Path, files: list[dict]) -> list[dict]:
    """The recordings of a new mail on disk: [{"nazwa", "plik"}] ("plik" - the
    name in folder). Too big, too many or a write error - not kept (told as
    attachments); the mail itself is never lost because of them."""
    kept = []
    for n, item in enumerate(files[:MAX_RECORDINGS], start=1):
        data = item["dane"]
        if not data or len(data) > MAX_BYTES:
            logger.info("recording not kept bytes=%s", len(data or b""))
            continue
        name = f"{n}{Path(item['nazwa']).suffix.lower()[:6]}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
        except OSError as error:
            logger.warning("recording not saved kind=%s", type(error).__name__)
            continue
        kept.append({"nazwa": item["nazwa"], "plik": name})
    return kept


def screen_text(message: dict, number: int, count: int, name: str, when: str) -> str:
    return SCREEN.format(number, count, Path(name).stem or name, message["osoba"], when)


def convert(source: Path, rate: int) -> bool:
    """The file from the mail decoded once to 16-bit mono samples at the rate
    (source + CONVERTED); False - a format that cannot be played."""
    target = source.with_name(source.name + CONVERTED)
    if target.exists():
        return True
    try:
        import miniaudio

        sound = miniaudio.decode_file(str(source), output_format=miniaudio.SampleFormat.SIGNED16,
                                      nchannels=1, sample_rate=rate)
    except Exception as error:  # noqa: BLE001 - an unknown format, a broken file
        logger.info("recording not decoded kind=%s suffix=%s", type(error).__name__, source.suffix)
        return False
    partial = target.with_suffix(".part")
    partial.write_bytes(sound.samples[:MAX_SECONDS * rate].tobytes())
    partial.replace(target)
    return True


def spoken_name(name: str) -> str:
    """The file name as said: "glos_B.mp3" - "glos B"."""
    return " ".join((Path(name).stem or name).replace("_", " ").replace("-", " ").split())[:NAME_CHARS].strip()


def label(number: int, count: int, name: str) -> str:
    said = spoken_name(name)
    return LABEL.format(number, count, said) if said else f"Nagranie {number} z {count}."


def label_sound(narrator, number: int, count: int, name: str = ""):
    """(rate, frames) of "Nagranie 1 z 4: glos A." in the narrator's voice; None - Piper failed."""
    try:
        with wave.open(str(narrator.recording(label(number, count, name))), "rb") as wav:
            if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
                return None
            return wav.getframerate(), wav.readframes(wav.getnframes())
    except Exception as error:  # noqa: BLE001 - AP reads the screen itself then
        logger.warning("recording label failed kind=%s", type(error).__name__)
        return None


def prepare(narrator, folder: Path, message: dict, recordings: list[dict], when: str) -> list[dict]:
    """The recordings of a message made playable: "gotowe" True with "tekst" (the
    screen), False - cannot be played. Piper failed - the same list back, to
    try again later (all of them or none: the numbers are of the playable ones)."""
    first = label_sound(narrator, 1, 1)
    if first is None:
        return recordings
    rate = first[0]
    found = [{**r, "gotowe": None if convert(folder / r["plik"], rate) else False} for r in recordings]
    playable = [r for r in found if r["gotowe"] is None]
    # A name Piper cannot say (emoji): the label without it, the recording still plays
    labels = [label_sound(narrator, n, len(playable), r["nazwa"]) or label_sound(narrator, n, len(playable))
              for n, r in enumerate(playable, start=1)]
    if None in labels:
        return recordings
    for n, (r, label) in enumerate(zip(playable, labels), start=1):
        text = base = screen_text(message, n, len(playable), r["nazwa"], when)
        # One of a kind: another mail from the same person, the same minute and name
        extra = 1
        while (narrator.cache / f"{voice.key(text)}.wav").exists():
            extra += 1
            text = f"{base} ({extra})"
        samples = (folder / (r["plik"] + CONVERTED)).read_bytes()
        for target in (text, text + AGAIN_MARK):  # "Posłuchaj jeszcze raz" - another text, the same sound
            path = narrator.cache / f"{voice.key(target)}.wav"
            partial = path.with_suffix(".part")
            with wave.open(str(partial), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                wav.writeframes(label[1] + bytes(2 * int(rate * GAP_SECONDS)) + samples)
            partial.replace(path)
        r.update(gotowe=True, tekst=text)
    return found
