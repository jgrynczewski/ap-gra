"""Messages from Kompan to people from a list (docs/kompan.md -> Wiadomości).

Only people from dane-kompan/osoby.json, only after the user chose Wyślij; the
AI cannot send anything, it only proposes a text. One file per recipient in
dane-kompan/wiadomosci/, so a failed send waits there and is retried. The
conversation hears about failures (and a late success) once, as a note in the
next message to the AI.

osoby.json (written by hand on the AP computer, never in the repo):

    {"uzytkownik": "Radek",
     "osoby": [{"imie": "Jurek", "kto": "brat", "email": "...",
                "wiadomosci": true,
                "opis": "Kim jest dla Radka i jak do niego pisać (nieobowiązkowe)."}]}

The description goes to the AI with the list of people (cached part of the
system prompt): it sets the tone of a message, never its content.

The technical help (SUPPORT) is always on the list, even without osoby.json -
unless the file has a person with its address or its name (that entry wins).
AP_KOMPAN_POMOC changes its address; empty - no default help.
"""

from __future__ import annotations

import json
import logging
import os
import smtplib
import threading
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Callable

from engine.log import Log

from .poczta import no_reply

logger = logging.getLogger("kompan.wysylka")

RETRY = 300  # [s] how often waiting messages are sent again
SMTP_HOST, SMTP_PORT, SMTP_TIMEOUT = "smtp.gmail.com", 465, 30

WAITING, SENT = "czeka", "wyslana"  # a message's state
# What the conversation was told about a message: nothing, its failure, still sending
TOLD_FAILURE = "blad"
TOLD_SENDING = "wysyla"  # the AI heard it is still being sent

SUPPORT_ADDRESS = "ablelab.contact@gmail.com"
SUPPORT = {"imie": "Pomoc AbleLab", "kto": "pomoc techniczna AbleLab", "wiadomosci": True,
           "opis": "Pomoc techniczna AbleLab. Pisać tu, gdy coś w AP albo w Kompanie nie działa, "
                   "jest niejasne albo przydałaby się nowa funkcja. Rzeczowo: co się stało, kiedy, "
                   "co było na ekranie."}


def support() -> dict | None:
    address = os.environ.get("AP_KOMPAN_POMOC", SUPPORT_ADDRESS).strip()
    return {**SUPPORT, "email": address} if "@" in address else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, data: dict) -> None:
    partial = path.with_name(path.name + ".part")
    partial.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    partial.replace(path)


class People:
    """dane-kompan/osoby.json, read on every use - a change needs no restart."""

    def __init__(self, data: Path):
        self.path = data / "osoby.json"

    def _load(self) -> dict:
        loaded = self._file()
        help_ = support()
        if help_ and not any(str(p["email"]).strip().lower() == help_["email"].lower()
                             or p["imie"] == help_["imie"] for p in loaded["osoby"]):
            loaded["osoby"] = [*loaded["osoby"], help_]
        return loaded

    def _file(self) -> dict:
        if not self.path.is_file():
            return {"uzytkownik": "", "osoby": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            people = [p for p in data.get("osoby", [])
                      if str(p.get("imie", "")).strip() and "@" in str(p.get("email", ""))]
            return {"uzytkownik": str(data.get("uzytkownik", "")).strip(), "osoby": people}
        except (ValueError, AttributeError, TypeError):
            return {"uzytkownik": "", "osoby": [], "blad": "osoby.json to nie poprawny JSON"}

    def problem(self) -> str:
        return self._load().get("blad", "")

    def user(self) -> str:
        return self._load()["uzytkownik"]

    def for_messages(self) -> list[dict]:
        return [p for p in self._load()["osoby"] if p.get("wiadomosci")]

    def names(self) -> list[str]:
        return [p["imie"] for p in self.for_messages()]

    def find(self, name: str) -> dict | None:
        return next((p for p in self.for_messages() if p["imie"] == name), None)

    def all_names(self) -> list[str]:
        return [p["imie"] for p in self._load()["osoby"]]

    def by_address(self, address: str) -> dict | None:
        """The person on the list with this address."""
        address = address.strip().lower()
        return next((p for p in self._load()["osoby"]
                     if str(p["email"]).strip().lower() == address), None)

    def for_ai(self) -> str:
        people = self.for_messages()
        if not people:
            return "Lista jest pusta: nie proponuj przekazania (pole przekaz zostaw puste)."
        lines = []
        for p in people:
            lines.append(f"- {p['imie']}" + (f" ({p['kto']})" if p.get("kto") else ""))
            if str(p.get("opis", "")).strip():
                lines.append(f"  Opis: {str(p['opis']).strip()}")
        return "\n".join(lines)


# Under every message, as ordinary text (no "-- " signature line, which mail
# programs often grey out): the words come from the AI, so they may be off.
# Short, neutral grammatically - the same for every user. Replying is normal,
# so nothing about it.
AI_NOTE = "Ta wiadomość powstała z pomocą Kompana, asystenta AI. W sformułowaniach mogą zdarzyć się nieścisłości."


def mail_text(user: str, text: str, title: str = "", reply_subject: str = "") -> tuple[str, str]:
    """(subject, body). The text (with its greeting) is in the first person,
    as the user's own message, signed with the name; under it - that the AI
    helped write it.
    A reply keeps the subject of the topic ("Re: ..."), so it stays in the
    same thread for the person too."""
    if reply_subject:
        subject = reply_subject if reply_subject.lower().startswith("re:") else f"Re: {reply_subject}"
    else:
        subject = title or f"Wiadomość od: {user}"
    body = (f"{text}\n\n"
            f"{user}\n\n\n"
            f"{AI_NOTE}\n")
    return subject, body


def sender_name(user: str) -> str:
    """The name the person sees as the sender: just the user's name (osoby.json,
    "uzytkownik"); that the AI helped is in the note under the text."""
    return user or "Kompan"


class Gmail:
    """Sends through the separate Gmail account of Kompan (app password in .env.kompan)."""

    def __init__(self, user: str, password: str):
        self.user, self.password = user, password

    def configured(self) -> bool:
        return bool(self.user and self.password)

    def __call__(self, to: str, subject: str, body: str, headers: dict | None = None) -> None:
        headers = dict(headers or {})
        # "Od" - the name shown as the sender; the address is always Kompan's
        name = headers.pop("Od", "")
        mail = EmailMessage()
        mail["From"] = formataddr((name, self.user)) if name else self.user
        mail["To"], mail["Subject"] = to, subject
        for header, value in headers.items():  # Message-ID, In-Reply-To, References
            mail[header] = value
        if "Date" not in mail:
            # Without a date a mail looks more like spam (ablelab-plany#25)
            mail["Date"] = formatdate(localtime=True)
        mail.set_content(body)
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT) as smtp:
            smtp.login(self.user, self.password)
            smtp.send_message(mail)


class Outbox:
    """dane-kompan/wiadomosci/<id>.json, one per recipient."""

    def __init__(self, data: Path, send: Callable[..., None], log: Log,
                 run: Callable[[Callable[[], None]], None] | None = None, sender: str = ""):
        self.sender = sender  # Kompan's address - the domain of the Message-IDs
        self.dir = data / "wiadomosci"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.send = send
        self.log = log  # dane-kompan/wiadomosci.jsonl - every attempt
        self.run = run or (lambda work: threading.Thread(target=work, daemon=True).start())
        self._sending = threading.Lock()  # one sending at a time (may take long without internet)
        self._files = threading.Lock()  # short: reading and changing the files

    def _all(self) -> list[dict]:
        with self._files:
            return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.dir.glob("*.json"))]

    def _update(self, mid: str, **fields) -> None:
        """Change some fields of a message as it is now on the disk (the
        sending and the conversation change different fields)."""
        with self._files:
            path = self.dir / f"{mid}.json"
            message = json.loads(path.read_text(encoding="utf-8"))
            message.update(fields)
            _write_json(path, message)

    def _store(self, message: dict) -> None:
        with self._files:
            _write_json(self.dir / f"{message['id']}.json", message)

    def add(self, user: str, people: list[dict], text: str, conversation: str, title: str = "",
            reply: dict | None = None, proposal: str = "", copy: list[dict] = ()) -> list[dict]:
        """reply: {"temat_maila", "message_id", "odnosniki"} of the message answered;
        proposal: the AI's text without the greeting (sent_proposals);
        copy: [{"imie", "email"}] - in Cc of the mail (a reply to everybody).
        Never to an address nobody reads (mailer-daemon@, no-reply@): such
        people are dropped here, whatever path the message came from."""
        blocked = [p for p in [*people, *copy] if no_reply(str(p["email"]))]
        if blocked:
            self.log.write("wysylka_zablokowana", do=[p["email"] for p in blocked], rozmowa=conversation)
        people = [p for p in people if p not in blocked]
        copy = [p for p in copy if p not in blocked]
        added = []
        for n, person in enumerate(people):
            subject, body = mail_text(user, text, title, (reply or {}).get("temat_maila", ""))
            message_id = make_msgid(domain=self.sender.rpartition("@")[2] or "kompan.local")
            headers = {"Od": sender_name(user), "Message-ID": message_id}
            if reply and reply.get("message_id"):
                headers["In-Reply-To"] = reply["message_id"]
                headers["References"] = " ".join([*reply.get("odnosniki", []), reply["message_id"]])
            if copy:
                headers["Cc"] = ", ".join(other["email"] for other in copy)
            names = [person["imie"], *[other["imie"] for other in copy]]
            message = {"id": f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}-{n}", "do": ", ".join(names),
                       "email": person["email"], "temat": subject, "tresc": body, "naglowki": headers,
                       "message_id": message_id, "stan": WAITING,
                       "proby": 0, "blad": "", "zgloszono": "", "rozmowa": conversation, "propozycja": proposal,
                       "utworzona": _now(), "wyslana": ""}
            self._store(message)
            added.append(message)
        self.run(self.send_waiting)
        return added

    def send_waiting(self) -> None:
        with self._sending:
            for message in self.waiting():
                attempt = message["proby"] + 1
                logger.info("send attempt id=%s try=%s chars=%s", message["id"], attempt, len(message["tresc"]))
                start = time.monotonic()
                try:
                    self.send(message["email"], message["temat"], message["tresc"], message.get("naglowki"))
                except Exception as error:  # noqa: BLE001 - no internet, wrong password, ...
                    error_text = f"{type(error).__name__}: {error}"
                    self._update(message["id"], proby=attempt, blad=error_text)
                    self.log.write("wysylka_blad", id=message["id"], do=message["do"], blad=error_text)
                    # The message of the error may hold an address - only its kind here
                    logger.warning("send failed id=%s try=%s kind=%s ms=%s retry_in_s=%s", message["id"], attempt,
                                   type(error).__name__, round((time.monotonic() - start) * 1000), RETRY)
                else:
                    self._update(message["id"], proby=attempt, stan=SENT, wyslana=_now())
                    self.log.write("wyslana", id=message["id"], do=message["do"])
                    logger.info("sent id=%s try=%s ms=%s", message["id"], attempt,
                                round((time.monotonic() - start) * 1000))

    def retry_forever(self) -> None:
        """The service's background loop."""
        stop = threading.Event()
        while not stop.wait(RETRY):
            self.send_waiting()

    def waiting(self) -> list[dict]:
        return [m for m in self._all() if m["stan"] == WAITING]

    def sent(self) -> list[dict]:
        """The messages that went out, the oldest first."""
        return sorted((m for m in self._all() if m["stan"] == SENT), key=lambda m: m.get("wyslana", ""))

    def sent_proposals(self, conversation: str) -> list[str]:
        """The AI's texts already sent (or queued) from this conversation."""
        return [m["propozycja"] for m in self._all() if m["rozmowa"] == conversation and m.get("propozycja")]

    def get(self, ids: list[str]) -> list[dict]:
        found = {m["id"]: m for m in self._all()}
        return [found[mid] for mid in ids if mid in found]

    def wait_tried(self, ids: list[str], timeout: float, step: float = 0.1) -> None:
        """Until each message was sent or failed once (at most `timeout` seconds)."""
        end = time.monotonic() + timeout
        while any(m["stan"] == WAITING and not m["proby"] for m in self.get(ids)):
            if time.monotonic() >= end:
                return
            time.sleep(step)

    def tell(self, ids: list[str], sending_too: bool = False) -> tuple[list[str], list[str], list[str]]:
        """Who the messages went to, who they are still being sent to (not
        tried yet), who they wait for after a failed try - and mark them told,
        at once with reading them (the sending changes them meanwhile). A failed
        one counts as told: news() says only when it goes. One not tried yet is
        marked only with `sending_too` (the AI heard it): news() then says how
        it went - it may still fail."""
        sent, sending, waiting = [], [], []
        with self._files:
            for mid in ids:
                path = self.dir / f"{mid}.json"
                if not path.exists():
                    continue
                message = json.loads(path.read_text(encoding="utf-8"))
                if message["stan"] == SENT:
                    sent.append(message["do"])
                    if message["zgloszono"] == TOLD_SENDING:  # heard now that it went
                        message["zgloszono"] = SENT
                        _write_json(path, message)
                    continue
                if message["proby"]:
                    waiting.append(message["do"])
                    mark = TOLD_FAILURE if message["zgloszono"] in ("", TOLD_SENDING) else ""
                else:
                    sending.append(message["do"])
                    mark = TOLD_SENDING if sending_too and not message["zgloszono"] else ""
                if mark:
                    message["zgloszono"] = mark
                    _write_json(path, message)
        return sent, sending, waiting

    def news(self) -> str:
        """What the conversation should hear about sending since it last
        heard: failures once, and a later success of a failed one or of one
        the AI heard is still being sent."""
        failed, late, done = [], [], []
        for message in self._all():
            if message["stan"] == WAITING and message["proby"] and message["zgloszono"] in ("", TOLD_SENDING):
                self._update(message["id"], zgloszono=TOLD_FAILURE)
                failed.append(message["do"])
            elif message["stan"] == SENT and message["zgloszono"] in (TOLD_FAILURE, TOLD_SENDING):
                self._update(message["id"], zgloszono=SENT)
                (late if message["zgloszono"] == TOLD_FAILURE else done).append(message["do"])
        parts = []
        if failed:
            parts.append(f"(Nie udało się wysłać wiadomości do: {', '.join(failed)}. "
                         "Czeka i będzie wysłana, gdy się uda.)")
        if late:
            parts.append(f"(Wiadomość do: {', '.join(late)} w końcu została wysłana.)")
        if done:
            parts.append(f"(Wiadomość do: {', '.join(done)} została wysłana.)")
        return (" " + " ".join(parts)) if parts else ""
