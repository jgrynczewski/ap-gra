"""Kompan's correspondence (docs/kompan.md -> Poczta przychodząca).

Every message to and from the people on the list, by person and topic: what
came by mail (read from Kompan's own Gmail by IMAP) and what Radek sent (stage
4). A topic is a mail thread - replies are found by the In-Reply-To and
References headers (also two answers to a mail Kompan never got: a shared
reference), without them by a reply subject ("Re: wyjazd") with someone in
common; else a new mail starts a new topic. The earlier messages quoted in a
mail are kept apart as "historia" (who, when, what), for a thread the user
was added to halfway (ablelab-plany #89). A thread with at least two
writers besides the user (also from the quotes) is a conversation of many
people: one entry in the list, one announcement, read in order. Nothing is
ever deleted: "Nie odpowiadam" only takes a message off the waiting list.

Kompan is the user's mailbox, not a gate (decision 2026-11-15): every mail
in the inbox is taken, from anyone - also auto-replies ("I am on holiday" says
why there is no answer yet). Spam is kept out by Gmail itself: only INBOX is
read, never the Spam folder. A person from the list (osoby.json) is named by
the list only when Gmail confirmed the sender (DMARC, or DKIM / SPF of the
sender's own domain); anyone else by the name in the mail, and with the
address when that name is taken by someone on the list ("Mama
(obcy@example.com)"), so nobody can pass for a close person. No AI here:
reading works without it.

dane-kompan/poczta/<id>.json - one file per message.

Any mailbox can be connected, also one used for years (decision 2026-11-22):
Kompan takes only the mails that came after it was connected (Inbox) and
never changes anything in Gmail - "read" is Kompan's own state.
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses, make_msgid, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from secrets import token_hex
from typing import Callable
from zoneinfo import ZoneInfo

from engine.log import Log
from engine.screen import LINE_CHARS, MAX_LINES, text_lines

from . import zalaczniki

logger = logging.getLogger("kompan.poczta")

IMAP_HOST, IMAP_PORT, IMAP_TIMEOUT = "imap.gmail.com", 993, 30
CHECK = 60  # [s] how often the mailbox is checked
MAX_PER_CHECK = 20  # mails taken in one check; the rest in the next ones
UID_STATUS = re.compile(r"(UIDNEXT|UIDVALIDITY) (\d+)")
# A message is read on the Kompan board (AP modules/kompan.py): the same text
# area and font as in a game, but without the scene on the right (1/3 of the
# screen), so a line holds about 3/2 of LINE_CHARS; a little less, to be safe.
# Change together with the board in AP.
MAIL_LINE_CHARS = LINE_CHARS * 3 // 2 - 2
PART_LINES = MAX_LINES  # screen lines of one part of a message (the first: with the header)
TITLE_WORDS = 6  # a topic without a subject is named by the first words
TITLE_CHARS = 40

FROM, TO = "od", "do"  # direction: from a person to Radek, from Radek to a person
NEW, WAITING, CLOSED = "nowa", "czeka", "zamknieta"  # state of a received message
# A sender without a name: "Pisze Ktoś spoza listy (wp.pl)" instead of the whole address
UNNAMED, UNNAMED_BARE = "Ktoś spoza listy ({})", "Ktoś spoza listy"

LINK = re.compile(r"https?://\S+|www\.\S+")
QUOTE_START = [
    re.compile(r"^W dniu .*(napisał|napisała|napisał\(a\)|pisze)\b.*:\s*$", re.I),
    re.compile(r"^On .* wrote:\s*$", re.I),
    re.compile(r"^-{2,}\s*(Original Message|Wiadomość oryginalna|Oryginalna wiadomość|Forwarded message|"
               r"Wiadomość przekazana dalej)\s*-{2,}\s*$", re.I),
    re.compile(r"^_{10,}\s*$"),  # Outlook puts a line before "Od: ..."
]
# Gmail without "W dniu": "czw., 26 lis 2026, 23:37 użytkownik X <x@gmail.com>" and
# "napisał:" / "napisał(a):" at its end or on the next line
QUOTE_DATE = re.compile(r"^(pon|wt|śr|czw|pt|sob|niedz|nd|mon|tue|wed|thu|fri|sat|sun)\.?,?\s+\d{1,2}\s+\S+\s+\d{4}\b",
                        re.I)
QUOTE_EMAIL = re.compile(r"<[^<>\s]+@[^<>\s]+>")
QUOTE_WROTE = re.compile(r"(napisał\S*|napisała|pisze|wrote)\s*:\s*$", re.I)
HEADER_BLOCK = re.compile(r"^(Od|From):\s")
HEADER_NEXT = re.compile(r"^(Wysłano|Wysłane|Sent|Data|Date|Do|To|Temat|Subject):\s", re.I)
SENT_FROM = re.compile(r"^(Wysłane z|Wysłano z|Sent from)\b.*$", re.I)
SUBJECT_PREFIX = re.compile(r"^\s*((re|odp|fw|fwd|pd|przekaż|aw|wg)\s*:\s*)+", re.I)
# The header of a quote: who wrote it and when
QUOTE_FROM = re.compile(r"^(Od|From):\s*(.*)$", re.I)
QUOTE_SENT = re.compile(r"^(Wysłano|Wysłane|Sent|Data|Date):\s*(.*)$", re.I)
QUOTE_SEPARATOR = QUOTE_START[2:]  # "--- Original Message ---", "_____": the "Od:" block follows
QUOTE_TIME = re.compile(r"\b(\d{1,2}):(\d{2})(?::\d{2})?\s*([AP]M)?", re.I)
QUOTE_NAME_BEFORE = re.compile(r"^(,|o|at|użytkownik|user)\s+|^,", re.I)
MONTHS = {"sty": 1, "jan": 1, "lut": 2, "feb": 2, "mar": 3, "kwi": 4, "apr": 4, "maj": 5, "may": 5, "cze": 6,
          "jun": 6, "lip": 7, "jul": 7, "sie": 8, "aug": 8, "wrz": 9, "sep": 9, "paź": 10, "paz": 10, "oct": 10,
          "lis": 11, "nov": 11, "gru": 12, "dec": 12}
HISTORY_DEPTH = 30  # quotes in quotes, at most
HISTORY_CHARS = 20000  # of one earlier message
# Joining a mail without In-Reply-To / References by its subject ("Re: wyjazd"
# from another program): only a reply subject, not a general one, a shared
# participant and a topic alive in the last days
SUBJECT_DAYS = 14
GENERAL_SUBJECTS = {"", "hej", "cześć", "czesc", "witam", "witaj", "pytanie", "info", "informacja", "wiadomość",
                    "wiadomosc", "zdjęcia", "zdjęcie", "list", "sprawa", "ważne", "pilne", "no subject",
                    "bez tematu", "(bez tematu)", "(no subject)"}


# The history of a thread is shown only when Kompan has not got those mails: a
# quoted message with the author and the time (± HISTORY_MATCH) of a saved
# one, or the same beginning, is one the user has read already
HISTORY_MATCH = timedelta(minutes=10)
HISTORY_SAME_START = 40  # characters
ZONE = ZoneInfo("Europe/Warsaw")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, data: dict) -> None:
    partial = path.with_name(path.name + ".part")
    partial.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    partial.replace(path)


# --- reading a mail -------------------------------------------------------

class _Text(HTMLParser):
    """HTML to plain text: paragraphs and line breaks kept, scripts and styles dropped."""

    BREAKS = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "blockquote"}

    def __init__(self, quotes: bool = False):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.quote = 0
        self.quotes = quotes  # keep the quoted messages, each line with ">" per level
        self.depth = 0  # blockquote levels

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        if tag == "blockquote" or (tag == "div" and "gmail_quote" in (dict(attrs).get("class") or "").split()):
            self.quote += 1  # quoted earlier messages
        if tag == "blockquote":
            self.depth += 1
        if tag in self.BREAKS:
            self.parts.append("\n" + "> " * self.depth * self.quotes)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        if tag == "blockquote":
            self.quote = max(0, self.quote - 1)
            self.depth = max(0, self.depth - 1)
        if tag in self.BREAKS:
            self.parts.append("\n" + "> " * self.depth * self.quotes)

    def handle_data(self, data):
        if self.skip or (self.quote and not self.quotes):
            return
        # In a quote a line break of the HTML source is only a space (each line has its ">")
        self.parts.append(data.replace("\n", " ") if self.quotes and self.depth else data)


def html_text(html: str, quotes: bool = False) -> str:
    """quotes: also the quoted earlier messages, as in a plain text mail ("> " per level)."""
    parser = _Text(quotes)
    parser.feed(html)
    text = "".join(parser.parts)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line.strip() for line in text.splitlines()))


def _lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\xa0", " ").split("\n")


def _quote_header(lines: list[str], i: int) -> int:
    """How many lines from lines[i] make the header of a quoted earlier
    message ("W dniu ... napisał(a):", "Od: ... Wysłano: ...", a separator);
    0 - no quote starts here."""
    stripped = lines[i].strip()
    joined = " ".join(l.strip() for l in lines[i:i + 3])  # "W dniu ..." may wrap
    if any(p.match(stripped) for p in QUOTE_START):
        return 1
    if stripped.startswith(("W dniu ", "On ")) and re.search(r"(napisał\S*|wrote)\s*:", joined):
        return next((j - i + 1 for j in range(i, min(i + 3, len(lines)))
                     if re.search(r"(napisał\S*|wrote)\s*:", lines[j])), min(3, len(lines) - i))
    if QUOTE_DATE.match(stripped):
        wrote = [j for j in range(i, min(i + 3, len(lines))) if QUOTE_WROTE.search(lines[j].strip())]
        address = [j for j in range(i, min(i + 2, len(lines))) if QUOTE_EMAIL.search(lines[j])]
        if wrote or address:
            return (wrote or address)[0] - i + 1
    if HEADER_BLOCK.match(stripped) and any(HEADER_NEXT.match(l.strip()) for l in lines[i + 1:i + 4]):
        size = 1
        while i + size < len(lines) and HEADER_NEXT.match(lines[i + size].strip()):
            size += 1
        return size
    return 0


def strip_quotes(text: str) -> str:
    """Only what the person wrote now: without the quoted earlier messages,
    the signature and "Sent from my phone". The answer may also be below the
    quote or between its lines, when the quoted lines have ">"; without ">"
    nobody can tell where the quote ends, so everything below is dropped."""
    lines = _lines(text)
    kept = []
    skip_to = 0
    for i, line in enumerate(lines):
        if i < skip_to:
            continue
        stripped = line.strip()
        if size := _quote_header(lines, i):
            below = next((l.strip() for l in lines[i + size:] if l.strip()), "")
            if not below.startswith(">"):
                break
            skip_to = i + size
            continue
        if stripped in ("--", "-- "):
            break
        if stripped.startswith(">") or SENT_FROM.match(stripped):
            continue
        kept.append(line.rstrip())
    text = "\n".join(kept)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def unmarked_below(text: str) -> str:
    """The text under the first quote header ("W dniu ... napisał:") when
    nothing was written above it and nothing under it is marked as a quote
    (">", blockquote): maybe the answer itself, written under the header with
    no quote at all (Onet, ablelab-plany#154). "" - not such a mail."""
    lines = _lines(text)
    start = next((i for i in range(len(lines)) if _quote_header(lines, i)), None)
    if start is None or strip_quotes("\n".join(lines[:start])):
        return ""
    rest = lines[start + _quote_header(lines, start):]
    if next((l.strip() for l in rest if l.strip()), "").startswith(">"):
        return ""
    return "\n".join(rest)


def _sent_to(letter: dict, address: str) -> bool:
    """The user's letter went to this address (also as one of many)."""
    address = (address or "").lower()
    return bool(address) and address in [(letter.get("email") or "").lower()] + [
        (other.get("email") or "").lower() for other in letter.get("inni") or [] if isinstance(other, dict)]


def _quote_time(text: str) -> str | None:
    """ "czw., 26 lis 2026 o 23:37" / "Thu, Nov 26, 2026 at 11:37 PM" / "26.11.2026 23:37"
    -> "2026-11-26T23:37" (the sender's own time, no zone); "2026-11-26" without
    the hour; None - not found."""
    found = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text)
    if found:
        year, month, day = (int(g) for g in found.groups())
    else:
        found = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b", text)
        if found:
            day, month, year = (int(g) for g in found.groups())
        else:
            year = re.search(r"\b(\d{4})\b", text)
            month = next((MONTHS[w[:3]] for w in re.findall(r"[^\W\d_]+", text.lower()) if w[:3] in MONTHS
                          and len(w) >= 3), None)
            day = re.search(r"(?<![\d:])(\d{1,2})(?![\d:])", text)
            if not (year and month and day):
                return None
            year, day = int(year.group(1)), int(day.group(1))
    try:
        when = datetime(year, month, day)
    except ValueError:
        return None
    clock = QUOTE_TIME.search(text)
    if not clock:
        return when.strftime("%Y-%m-%d")
    hour, minute, half = int(clock.group(1)), int(clock.group(2)), (clock.group(3) or "").upper()
    hour = hour % 12 + (12 if half == "PM" else 0) if half else hour
    if hour > 23 or minute > 59:
        return when.strftime("%Y-%m-%d")
    return when.replace(hour=hour, minute=minute).strftime("%Y-%m-%dT%H:%M")


def _quote_author(header: list[str]) -> dict:
    """{"kto", "adres", "kiedy"} from the header of a quote; None - not found.
    The name as written in the quote (anyone can write anything there)."""
    lines = [l.strip() for l in header if l.strip()]
    sender = next((QUOTE_FROM.match(l).group(2) for l in lines if QUOTE_FROM.match(l)), None)
    if sender is not None:  # "Od: Jan <jan@x.pl>" / "Wysłano: ..."
        name, address = parseaddr(sender)
        if "@" not in address:
            name, address = sender, ""
        sent = next((QUOTE_SENT.match(l).group(2) for l in lines if QUOTE_SENT.match(l)), "")
        return {"kto": name.strip().strip('"').strip() or None, "adres": address.lower() or None,
                "kiedy": _quote_time(sent)}
    # "W dniu <date> <name> <address> napisał(a):" and the like
    text = re.sub(r"\s+", " ", " ".join(lines))
    text = re.sub(r"^(W dniu|On)\s+", "", text, flags=re.I)
    text = re.sub(r"\s*(napisał\S*|napisała|pisze|wrote)\s*:\s*$", "", text, flags=re.I)
    address = QUOTE_EMAIL.search(text)
    if address:
        text = text[:address.start()]
    clocks = list(QUOTE_TIME.finditer(text))
    years = list(re.finditer(r"\b\d{4}\b", text))
    end = clocks[-1].end() if clocks else years[-1].end() if years else None
    name = None
    if end is not None:
        name = QUOTE_NAME_BEFORE.sub("", text[end:].strip()).strip().strip('"').strip() or None
    return {"kto": name, "adres": address.group(0)[1:-1].lower() if address else None,
            "kiedy": _quote_time(text[:end] if end is not None else text)}


def quote_history(text: str, depth: int = 0) -> list[dict]:
    """The earlier messages quoted in a mail, the oldest first:
    [{"kto", "adres", "kiedy", "tresc"}] - "kto" None when the header gives no
    name. Without AI, the same patterns as strip_quotes: quotes in quotes by
    the levels of ">" (Gmail) or by the next "Od: ... Wysłano:" block (Outlook)."""
    lines = _lines(text)
    start = next((i for i in range(len(lines)) if _quote_header(lines, i)), None)
    if start is None or depth >= HISTORY_DEPTH:
        return []
    size = _quote_header(lines, start)
    header = lines[start:start + size]
    rest = lines[start + size:]
    if any(p.match(lines[start].strip()) for p in QUOTE_SEPARATOR):  # the "Od:" block after the line
        following = next((i for i, l in enumerate(rest) if l.strip()), None)
        if following is not None and HEADER_BLOCK.match(rest[following].strip()):
            block = _quote_header(rest, following)
            header, rest = header + rest[following:following + block], rest[following + block:]
    first = next((l.strip() for l in rest if l.strip()), "")
    if first.startswith(">"):  # Gmail: the quote is the lines with ">", one level less
        body = []
        for line in rest:
            if line.strip() and not line.lstrip().startswith(">"):
                break
            body.append(re.sub(r"^\s*>\s?", "", line))
    else:  # Outlook, Gmail without ">": everything below the header
        body = rest
    body = "\n".join(body)
    history = quote_history(body, depth + 1)
    own = strip_quotes(body)[:HISTORY_CHARS]
    if own:
        history.append(dict(_quote_author(header), tresc=own))
    return history


def readable(text: str) -> str:
    """What the narrator reads: links as "link"."""
    return LINK.sub("(link)", text)


def mail_lines(text: str) -> float:
    """Screen lines of a text on the Kompan board."""
    return text_lines(text, MAIL_LINE_CHARS)


def parts(text: str, lines: float = PART_LINES, first: float | None = None, verses: bool = False) -> list[str]:
    """The text in parts that fit the screen (Kompan board), cut at
    paragraphs, then sentences, then words. first - the lines left for the
    first part (under a header); the next parts get all the lines.
    verses - a poem: a long stanza is cut between its lines, never inside
    one, so the verses stay as they are."""
    def pieces(paragraph: str, lines: float) -> list[str]:
        if mail_lines(paragraph) <= lines:
            return [paragraph]
        if verses and "\n" in paragraph:
            out, current = [], ""
            for line in paragraph.split("\n"):
                candidate = f"{current}\n{line}" if current else line
                if current and mail_lines(candidate) > lines:
                    out.append(current)
                    current = line
                else:
                    current = candidate
            return out + ([current] if current else [])
        sentences = re.split(r"(?<=[.!?])\s+", paragraph)
        if len(sentences) == 1:
            words, out, current = paragraph.split(), [], ""
            for word in words:
                candidate = f"{current} {word}".strip()
                if current and mail_lines(candidate) > lines:
                    out.append(current)
                    current = word
                else:
                    current = candidate
            return out + ([current] if current else [])
        out = []
        for sentence in sentences:
            out.extend(pieces(sentence, lines))
        return out

    start = lines if first is None else min(first, lines)
    result, current = [], ""
    for paragraph in [p.strip() for p in text.split("\n\n") if p.strip()]:
        for piece in pieces(paragraph, lines if result else start):
            candidate = f"{current}\n\n{piece}" if current else piece
            if current and mail_lines(candidate) > (lines if result else start):
                result.append(current)
                current = piece
            else:
                current = candidate
    return result + ([current] if current else []) or [""]


def title_of(subject: str, text: str) -> str:
    """The topic's name: the subject without Re:/Fw:, or the first words."""
    subject = SUBJECT_PREFIX.sub("", subject or "").strip()
    if subject:
        return subject[:TITLE_CHARS].rstrip()
    words = readable(text).split()[:TITLE_WORDS]
    return " ".join(words)[:TITLE_CHARS].rstrip(" ,.;:") + ("..." if words else "")


def sender_confirmed(mail: email.message.Message, address: str) -> bool:
    """Whether Gmail confirmed the sender. Only Gmail's own header counts (the
    first Authentication-Results from mx.google.com - a sender can add fake
    ones below it): DMARC pass, or DKIM / SPF pass for the sender's domain."""
    domain = address.rpartition("@")[2].lower()
    for header in mail.get_all("Authentication-Results", []):
        header = str(header)
        if not header.strip().lower().startswith("mx.google.com"):
            continue
        lower = header.lower()
        if re.search(r"\bdmarc=pass\b", lower):
            return True
        for match in re.finditer(r"\bdkim=pass\b[^;]*?header\.(?:i|d)=@?([\w.-]+)", lower):
            if match.group(1).endswith(domain):
                return True
        for match in re.finditer(r"\bspf=pass\b[^;]*?smtp\.mailfrom=(?:[^@\s;]*@)?([\w.-]+)", lower):
            if match.group(1).endswith(domain):
                return True
        return False
    return False


# Replies to an ad on the AbleLab site (ablelab-plany watki/ogloszenia.md): the
# server mails them from the AbleLab mailbox with the person who replied in
# Reply-To and the ad's id in AD_HEADER. Such a mail is shown as written by that
# person - only when Gmail confirmed the AbleLab mailbox as the sender.
AD_SENDER_DEFAULT = "ablelab.contact@gmail.com"
AD_HEADER = "X-AbleLab-Ad"
AD_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
AD_TOPIC = "Odpowiedź na Twoje ogłoszenie"
AD_NEWS = ", odpowiedź na Twoje ogłoszenie"


def ad_sender() -> str:
    """The AbleLab mailbox the replies come from (AP_KOMPAN_OGLOSZENIA)."""
    return os.environ.get("AP_KOMPAN_OGLOSZENIA", AD_SENDER_DEFAULT).strip().lower()


def ad_reply(mail: email.message.Message, address: str) -> dict | None:
    """{"ogloszenie", "nazwa", "adres"} of a reply to an ad, else None: from the
    AbleLab mailbox, confirmed by Gmail, with the ad header and exactly one
    other address in Reply-To. Any other mail - None, read as before."""
    if not address or address.lower() != ad_sender() or not sender_confirmed(mail, address):
        return None
    ad_id = str(mail.get(AD_HEADER, "")).strip()
    if not AD_ID.match(ad_id):
        return None
    found = [(n, a.strip()) for n, a in getaddresses([str(v) for v in mail.get_all("Reply-To", [])]) if a.strip()]
    if len(found) != 1:
        return None
    name, reply_to = found[0]
    if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", reply_to) or reply_to.lower() == address.lower():
        return None
    return {"ogloszenie": ad_id, "nazwa": name, "adres": reply_to.lower()}


def automatic(mail) -> bool:
    """Sent by a machine, not by the person: auto-replies (RFC 3834), bulk
    mail and newsletters. Taken like any mail; the header says it."""
    submitted = str(mail.get("Auto-Submitted", "")).strip().lower()
    precedence = str(mail.get("Precedence", "")).strip().lower()
    return ((bool(submitted) and submitted != "no")
            or precedence in ("bulk", "junk", "list", "auto_reply")
            or any(mail.get(h) is not None for h in ("X-Autoreply", "X-Autorespond", "List-Unsubscribe")))


# The part before @ of addresses nobody reads (squashed: no "-", "_", ".", "+")
NO_REPLY_NAMES = ("noreply", "donotreply", "mailerdaemon", "postmaster")


def no_reply(address: str) -> bool:
    """An address nobody reads (no-reply@..., googlealerts-noreply@...,
    mailer-daemon@...): a reply would reach nobody, so none is offered."""
    local = re.sub(r"[-_.+]", "", address.rpartition("@")[0].lower())
    return any(name in local for name in NO_REPLY_NAMES)


# A mail that did not reach someone (a bounce): who sends it, the reasons by
# the status code (RFC 3463) - fixed texts, no AI
BOUNCE_NAMES = ("mailerdaemon", "postmaster")
BOUNCE_SENDER = "Poczta"  # who "writes" a bounce (announcements, Pisze ...)
BOUNCE_REASONS = (("5.7.", "Serwer odbiorcy uznał ją za spam albo ją zablokował."),
                  ("5.1.", "Nie ma takiego adresu."),
                  ("5.2.2", "Skrzynka odbiorcy jest pełna."))
BOUNCE_OTHER = "Serwer odbiorcy ją odrzucił."
BOUNCE_DELAY = "Poczta spróbuje wysłać ją jeszcze raz, zwykle nie trzeba nic robić."


def bounce_reason(status: str, delayed: bool) -> str:
    if delayed:
        return BOUNCE_DELAY
    return next((text for code, text in BOUNCE_REASONS if status.startswith(code)), BOUNCE_OTHER)


def _field(block, name: str) -> str:
    """ "rfc822; a@b.pl" -> "a@b.pl" """
    return str(block.get(name, "")).rpartition(";")[2].strip()


def bounce(mail, address: str, references: list[str]) -> dict | None:
    """{"message_id", "adres", "status", "opoznienie", "powod"} of a delivery
    report (multipart/report with message/delivery-status, as Gmail sends
    it; or a mail from mailer-daemon / postmaster); None - not a bounce
    (also a report that the mail was delivered).
    message_id - of the mail that did not reach: from the attached headers
    of the original, else the last of In-Reply-To / References."""
    local = re.sub(r"[-_.+]", "", address.rpartition("@")[0].lower())
    report = (mail.get_content_type() == "multipart/report"
              and str(mail.get_param("report-type", "")).lower() == "delivery-status")
    recipient, action, status, original = "", "", "", ""
    for part in mail.walk():
        kind = part.get_content_type()
        if kind == "message/delivery-status":
            report = True
            for block in part.get_payload() or []:  # the first block: the whole report; then per recipient
                recipient = recipient or _field(block, "Final-Recipient").lower()
                action = action or str(block.get("Action", "")).strip().lower()
                status = status or _field(block, "Status")
        elif kind == "text/rfc822-headers" and not original:
            original = str(email.message_from_string(part.get_content()).get("Message-ID", "")).strip()
        elif kind == "message/rfc822" and not original:
            inner = part.get_payload()
            inner = inner[0] if isinstance(inner, list) and inner else inner
            original = str(inner.get("Message-ID", "") if hasattr(inner, "get") else "").strip()
    if not report and not any(name in local for name in BOUNCE_NAMES):
        return None
    if action in ("delivered", "relayed", "expanded") or status.startswith("2."):
        return None  # a delivery confirmation, not a bounce: an ordinary automatic mail
    if not original and references:
        original = references[-1]
    delayed = action == "delayed" or (not action and status.startswith("4."))
    return {"message_id": original, "adres": recipient, "status": status, "opoznienie": delayed,
            "powod": bounce_reason(status, delayed)}


def parse(raw: bytes) -> dict:
    """The parts of a mail that matter here."""
    mail = email.message_from_bytes(raw, policy=email.policy.default)
    name, address = parseaddr(str(mail.get("From", "")))
    ad = ad_reply(mail, address)
    if ad:
        # The person who replied is the sender; their address is not confirmed by
        # anyone, so they are never named as somebody from the list
        name, address = ad["nazwa"], ad["adres"]
    body, html, attachments, recordings = None, None, [], []
    for part in mail.walk():
        if part.is_multipart() or part.get_content_type() in ("message/delivery-status", "text/rfc822-headers"):
            continue
        disposition = part.get_content_disposition()
        if disposition == "attachment" or (disposition == "inline" and part.get_filename()):
            attachments.append({"nazwa": part.get_filename() or "", "typ": part.get_content_type()})
            if zalaczniki.is_recording(part.get_filename() or "", part.get_content_type()):
                recordings.append({"nazwa": part.get_filename() or "nagranie", "dane": part.get_payload(decode=True)})
            continue
        kind = part.get_content_type()
        if kind == "text/plain" and body is None:
            body = part.get_content()
        elif kind == "text/html" and html is None:
            html = part.get_content()
    if body is not None:
        text = strip_quotes(body)
    else:  # nothing above the quote: the answer may be below it
        text = strip_quotes(html_text(html or "")) or strip_quotes(html_text(html or "", quotes=True))
    history = quote_history(body if body is not None else html_text(html or "", quotes=True))
    below = "" if text else unmarked_below(body if body is not None else html_text(html or "", quotes=True))
    raw_chars = len((body if body is not None else html_text(html or "", quotes=True)).strip())
    references = " ".join(str(mail.get(h, "")) for h in ("In-Reply-To", "References"))
    # Who else got it (To, Cc) - without the sender; Kompan's own address goes in receive()
    others, seen = [], {address.lower()}
    for other_name, other in getaddresses([str(v) for h in ("To", "Cc") for v in mail.get_all(h, [])]):
        if "@" in other and other.lower() not in seen:
            seen.add(other.lower())
            others.append({"nazwa": other_name, "adres": other.lower()})
    try:
        when = parsedate_to_datetime(str(mail["Date"])).astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        when = _now()
    return {"adres": address.lower(), "nazwa": name, "temat_maila": str(mail.get("Subject", "")),
            "message_id": str(mail.get("Message-ID", "")).strip(),
            "odnosniki": re.findall(r"<[^>]+>", references), "czas": when, "tresc": text,
            "zalaczniki": attachments, "nagrania": recordings,
            "potwierdzony": False if ad else sender_confirmed(mail, address), "inni": others,
            "ogloszenie": ad["ogloszenie"] if ad else None,
            "historia": history,
            "automat": automatic(mail) or no_reply(address), "bez_odpowiedzi": no_reply(address),
            "zwrot": bounce(mail, address, re.findall(r"<[^>]+>", references)),
            "below": below,  # decided in receive(): the answer or a quote with nothing else
            "raw_chars": raw_chars}  # only for the technical log, not stored


def bounced_names(sent: dict, address: str) -> list[str]:
    """Who of the recipients of a sent message the bounce is about: by the
    address in the report; unknown - all of them."""
    everybody = [{"imie": sent["osoba"], "email": sent["email"]}, *sent.get("inni", [])]
    found = [p["imie"] for p in everybody if address and p["email"].lower() == address]
    return found or [p["imie"] for p in everybody]


def writer(message: dict) -> str:
    """Who to name as writing a received message: Poczta for a bounce (it
    is kept under the person the mail was for)."""
    return BOUNCE_SENDER if message.get("zwrot") else message["osoba"]


def ad_news(message: dict) -> str:
    """ ", odpowiedź na Twoje ogłoszenie" after the name of who writes, or nothing."""
    return AD_NEWS if message.get("ogloszenie") else ""


def bounce_news(message: dict) -> str:
    """ "Twoja wiadomość do: Tomek nie doszła." (or: jeszcze nie doszła)"""
    bounced = message["zwrot"]
    return f"Twoja wiadomość do: {', '.join(bounced['do'])} {'jeszcze ' if bounced['opoznienie'] else ''}nie doszła."


def _same_name(one, other) -> bool:
    """The same first word (case aside): "Tomek Nowak" and "Tomek"; not quite sure - for quotes only."""
    one, other = (str(n or "").split()[:1] for n in (one, other))
    return bool(one and other and one[0].lower() == other[0].lower())


def names_and(names: list[str], shown: int = 3) -> str:
    """ "Mama", "Mama i Tomek", "Mama, Tomek i Ania", "Mama, Tomek i 3 inne osoby"."""
    if len(names) > shown:
        rest = len(names) - shown + 1
        other = ("1 inna osoba" if rest == 1 else f"{rest} inne osoby"
                 if rest % 10 in (2, 3, 4) and rest % 100 not in (12, 13, 14) else f"{rest} innych osób")
        names = names[:shown - 1] + [other]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} i {names[-1]}"


def group_news(topic: str, names: list[str], count: int) -> str:
    """ "Rozmowa: Wyjazd w sobotę. Piszą: Mama, Tomek i Ania. Nowe wiadomości: 5." """
    return f"Rozmowa: {topic}. Piszą: {names_and(names)}. Nowe wiadomości: {count}."


def attachments_text(attachments: list[dict], playable: int = 0) -> str:
    """playable - recordings on the next screens (zalaczniki.py), the rest is not shown."""
    if not attachments:
        return ""
    recordings = "" if not playable else (
        "Jest nagranie, posłuchasz go na następnym ekranie." if playable == 1
        else f"Są nagrania ({playable}), posłuchasz ich na następnych ekranach.")
    playable = min(playable, len(attachments))
    if playable == len(attachments):
        return recordings
    photos = sum(a["typ"].startswith("image/") for a in attachments)
    others = len(attachments) - photos - playable
    said = []
    if photos:
        said.append("1 zdjęcie" if photos == 1 else f"{photos} zdjęcia" if photos < 5 else f"{photos} zdjęć")
    if others:
        said.append("1 plik" if others == 1 else f"{others} pliki" if others < 5 else f"{others} plików")
    if recordings:
        return f"{recordings} Są też załączniki: {' i '.join(said)}, których nie pokażę."
    return f"Są załączniki: {' i '.join(said)}, których nie pokażę."


# --- the store -------------------------------------------------------------

class Correspondence:
    def __init__(self, data: Path, people, log: Log, own: str = ""):
        self.own = own.lower()  # Kompan's address - not among the others who got a mail
        self.dir = data / "poczta"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.people = people  # wiadomosci.People
        self.log = log  # dane-kompan/poczta.jsonl
        self._lock = threading.RLock()

    def _all(self) -> list[dict]:
        with self._lock:
            return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.dir.glob("*.json"))]

    def get(self, mid: str) -> dict | None:
        path = self.dir / f"{mid}.json"
        with self._lock:
            return json.loads(path.read_text(encoding="utf-8")) if re.fullmatch(r"[0-9a-z-]+", mid) \
                and path.is_file() else None

    def _store(self, message: dict) -> None:
        with self._lock:
            _write_json(self.dir / f"{message['id']}.json", message)

    def update(self, mid: str, **fields) -> dict:
        with self._lock:
            message = self.get(mid)
            message.update(fields)
            self._store(message)
            return message

    def _topic_of(self, mail: dict) -> dict | None:
        """The message a new mail continues (its topic), or None - a new topic:
        1. a reference = a known message;
        2. a reference shared with a known message - two people answering a
           mail Kompan never got (from before the user was added);
        3. no references at all (another program): the same reply subject
           ("Re: wyjazd", not a general one), a shared participant and the
           topic's last message at most SUBJECT_DAYS old."""
        everything = self._all()
        references = mail["odnosniki"]
        known = {m["message_id"]: m for m in everything if m.get("message_id")}
        for reference in reversed(references):  # the closest first
            if reference in known:
                return known[reference]
        if references:
            shared = [m for m in everything if set(m.get("odnosniki", [])) & set(references)]
            return max(shared, key=lambda m: m["id"]) if shared else None
        subject = mail["temat_maila"]
        base = SUBJECT_PREFIX.sub("", subject).strip().lower()
        if not SUBJECT_PREFIX.match(subject) or base in GENERAL_SUBJECTS or len(base) < 3:
            return None
        people = {mail["adres"], *(o["adres"] for o in mail["inni"])} - {self.own, ""}
        since = (datetime.now(timezone.utc) - timedelta(days=SUBJECT_DAYS)).isoformat(timespec="seconds")
        topics: dict[str, list[dict]] = {}
        for message in everything:
            topics.setdefault(message["temat_id"], []).append(message)
        found = []
        for messages in topics.values():
            last = max(messages, key=lambda m: m["id"])
            if last["czas"] < since or not any(
                    SUBJECT_PREFIX.sub("", m.get("temat_maila") or "").strip().lower() == base for m in messages):
                continue
            taking = {m.get("email", "").lower() for m in messages} | {
                o["email"].lower() for m in messages for o in m.get("inni", [])}
            if people & taking:
                found.append(last)
        return max(found, key=lambda m: m["id"]) if found else None

    # --- adding --------------------------------------------------------------

    def sender(self, mail: dict) -> tuple[str, bool]:
        """(the name to show, whether it is a person from the list)."""
        person = self.people.by_address(mail["adres"])
        if person and mail["potwierdzony"]:
            return person["imie"], True
        return self._outside_name(mail["nazwa"], mail["adres"]), False

    def _outside_name(self, name: str, address: str) -> str:
        """The name of someone not (surely) from the list: from the mail header."""
        name = name.strip().strip('"').strip()
        if not name or "@" in name:
            # No name (or the address as the name): the narrator would spell the
            # whole address - only the domain, so it is still known where from
            domain = address.rpartition("@")[2].lower()
            return UNNAMED.format(domain) if domain else UNNAMED_BARE
        if name.lower() in {n.lower() for n in self.people.all_names()}:
            name = f"{name} ({address})"
        return name

    def others(self, mail: dict) -> list[dict]:
        """[{"imie", "email"}] - who else got the mail: the name from the list,
        else from the header. Only for this mail; the list stays as it is."""
        found = []
        for other in mail.get("inni", []):
            if other["adres"] == self.own:
                continue
            person = self.people.by_address(other["adres"])
            found.append({"imie": person["imie"] if person else self._outside_name(other["nazwa"], other["adres"]),
                          "email": other["adres"]})
        return found

    def receive(self, raw: bytes) -> dict | None:
        """A mail from the inbox - every one is taken; None only when it is
        already here."""
        mail = parse(raw)
        name, known = self.sender(mail)
        with self._lock:
            if mail["message_id"] and any(m.get("message_id") == mail["message_id"] for m in self._all()):
                logger.debug("mail already here")
                return None  # already here
            quoted = self._known_quote(mail["below"], mail["adres"])
            if mail["below"] and not quoted:
                # Text under "W dniu ... napisał:" that is neither marked as a quote nor
                # anything already here: the answer itself (better too much than an empty mail)
                mail["tresc"], mail["historia"] = strip_quotes(mail["below"]), quote_history(mail["below"])
            parent = self._topic_of(mail)
            original = self._sent_one(mail["zwrot"]["message_id"]) if mail["zwrot"] else None
            message = {"id": f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}-{token_hex(2)}", "kierunek": FROM,
                       "osoba": name, "email": mail["adres"], "message_id": mail["message_id"],
                       "z_listy": known, "potwierdzony": mail["potwierdzony"], "automat": mail["automat"],
                       "bez_odpowiedzi": mail["bez_odpowiedzi"], "inni": self.others(mail),
                       "temat_id": parent["temat_id"] if parent else mail["message_id"] or token_hex(8),
                       "temat": parent["temat"] if parent else title_of(mail["temat_maila"], mail["tresc"]),
                       "temat_maila": mail["temat_maila"], "tresc": mail["tresc"], "czas": _now(),
                       "zalaczniki": mail["zalaczniki"], "stan": NEW, "ogloszona": False, "w_rozmowie": False,
                       "czas_nadania": mail["czas"],
                       # For the thread of many people (ablelab-plany #89): every reference, and the
                       # earlier messages from the quote (also those that never came to Kompan)
                       "odnosniki": list(dict.fromkeys(mail["odnosniki"])), "historia": mail["historia"],
                       # The name from the From header: a quote without an address names the
                       # writer this way ("Anna Kowalska"), not as on the list ("Mama")
                       "from_name": mail["nazwa"]}
            if mail["ogloszenie"]:
                # A reply to the user's ad: from someone new, not added to the list
                message.update(ogloszenie=mail["ogloszenie"],
                               nowa_osoba=not self.people.by_address(mail["adres"]))
                if not parent:
                    message["temat"] = AD_TOPIC
            if mail["nagrania"]:
                # Recordings to listen to (zalaczniki.py); made playable with the screens
                message["nagrania"] = zalaczniki.save(self.dir.parent / "zalaczniki" / message["id"],
                                                      mail["nagrania"])
            if parent and parent["kierunek"] == TO:
                # What the user wrote, to remind it before the reply (the screens are recorded now)
                message["odpowiedz_na"] = {"czas": parent["czas"], "tresc": parent["tresc"]}
            if original:
                # A bounce of the user's mail: in the thread of the person it was for, told
                # in simple words; the sent one is marked (not when only delayed)
                bounced = mail["zwrot"]
                message.update(osoba=original["osoba"], temat_id=original["temat_id"], temat=original["temat"],
                               automat=True, bez_odpowiedzi=True,
                               zwrot={"status": bounced["status"], "opoznienie": bounced["opoznienie"],
                                      "powod": bounced["powod"], "wiadomosc": original["id"],
                                      "do": bounced_names(original, bounced["adres"]),
                                      "czas": original["czas"], "tresc": original["tresc"]})
                message.pop("odpowiedz_na", None)
                if not bounced["opoznienie"]:
                    self.update(original["id"], nie_doszla={"powod": bounced["powod"], "status": bounced["status"],
                                                            "czas": _now()})
            self._store(message)
        self.log.write("mail_przyjety", id=message["id"], osoba=name, adres=mail["adres"], z_listy=known,
                       potwierdzony=mail["potwierdzony"], automat=mail["automat"], ogloszenie=mail["ogloszenie"],
                       bez_odpowiedzi=mail["bez_odpowiedzi"], temat=message["temat"])
        logger.info("new mail id=%s chars=%s raw_chars=%s attachments=%s history=%s from_list=%s automatic=%s "
                    "bounce=%s thread=%s", message["id"], len(message["tresc"]), mail["raw_chars"],
                    len(message["zalaczniki"]), len(message["historia"]), known, mail["automat"],
                    bool(mail["zwrot"]), "joined" if parent else "new")
        if mail["raw_chars"] and not message["tresc"].strip():
            # A week of "empty" messages went unnoticed once (the answer below the quote)
            logger.warning("mail text empty after strip_quotes id=%s raw_chars=%s reason=%s", message["id"],
                           mail["raw_chars"], "known_quote" if quoted else "nothing_but_quotes")
        if mail["zwrot"]:
            self.log.write("zwrot", id=message["id"], wiadomosc=original["id"] if original else "",
                           message_id=mail["zwrot"]["message_id"], status=mail["zwrot"]["status"],
                           opoznienie=mail["zwrot"]["opoznienie"])
        return message

    def _known_quote(self, text: str, address: str) -> bool:
        """The text (from under a quote header) is the user's own letter to this
        sender: a quote, not an answer. A long letter - its first characters in
        the text; a short one ("Tak") - the whole text, maybe after a greeting,
        so a short letter is not found in every answer."""
        lines = [" ".join(line.split()).lower() for line in strip_quotes(text).splitlines() if line.strip()]
        found = " ".join(lines)
        without_greeting = " ".join(lines[1:]) if lines and lines[0].endswith((",", "!")) else found
        if not found:
            return False
        for letter in self._all():
            if letter["kierunek"] != TO or not _sent_to(letter, address):
                continue
            words = " ".join((letter.get("tresc") or "").split()).lower()
            if len(words) >= HISTORY_SAME_START and words[:HISTORY_SAME_START] in found:
                return True
            if words and words in (found, without_greeting):
                return True
        return False

    def _sent_one(self, message_id: str) -> dict | None:
        """The user's sent message with this Message-ID."""
        if not message_id:
            return None
        return next((m for m in self._all() if m["kierunek"] == TO and m.get("message_id") == message_id), None)

    def sent(self, person: dict, title: str, text: str, message_id: str, subject: str,
             topic: dict | None = None, others: list[dict] = ()) -> dict:
        """What the user sent (stage 4), so the topic shows it ("Twoja wiadomość do: ...");
        others: who got it too (a reply to everybody)."""
        message = {"id": f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}-{token_hex(2)}", "kierunek": TO,
                   "osoba": person["imie"], "email": person["email"], "message_id": message_id,
                   "temat_id": topic["temat_id"] if topic else message_id, "temat_maila": subject,
                   "temat": topic["temat"] if topic else title, "tresc": text, "czas": _now(),
                   "zalaczniki": [], "stan": CLOSED, "ogloszona": True, "w_rozmowie": True}
        if others:
            message["inni"] = list(others)
        self._store(message)
        return message

    # --- reading -------------------------------------------------------------

    def waiting(self) -> list[dict]:
        """Received, not answered and not closed - oldest first."""
        return [m for m in self._all() if m["kierunek"] == FROM and m["stan"] in (NEW, WAITING)]

    def received(self) -> list[dict]:
        """Every message from someone, also answered and closed - oldest first."""
        return [m for m in self._all() if m["kierunek"] == FROM]

    def new(self) -> list[dict]:
        return [m for m in self._all() if m["kierunek"] == FROM and m["stan"] == NEW]

    def postponed(self) -> list[dict]:
        """Seen already and put off for later (not new, not answered) - oldest first."""
        return [m for m in self._all() if m["kierunek"] == FROM and m["stan"] == WAITING]

    def people_list(self) -> list[dict]:
        """[{"osoba", "nowe", "ostatnia"}]: with new messages first, then by the last message.
        A conversation of many people is one entry of its own, named by its people
        ("Mama, Tomek i Ania"), with "temat_id" - not repeated at each of them."""
        everything = self._all()
        groups = self._groups(everything)
        by_person: dict[str, dict] = {}
        for message in everything:
            topic_id = message["temat_id"]
            if topic_id in groups:
                key = f"\0{topic_id}"
                entry = by_person.setdefault(key, {"osoba": names_and(groups[topic_id]), "temat_id": topic_id,
                                                   "nowe": 0, "ostatnia": ""})
            else:
                entry = by_person.setdefault(message["osoba"], {"osoba": message["osoba"], "nowe": 0,
                                                                "ostatnia": ""})
            entry["nowe"] += message["kierunek"] == FROM and message["stan"] in (NEW, WAITING)
            entry["ostatnia"] = max(entry["ostatnia"], message["czas"])
        return sorted(by_person.values(), key=lambda e: (e["nowe"] > 0, e["ostatnia"]), reverse=True)

    def topics(self, person: str) -> list[dict]:
        """[{"temat_id", "temat", "nowe", "ostatnia"}] of a person, the freshest first
        (without the conversations of many people - they have their own entry)."""
        everything = self._all()
        groups = self._groups(everything)
        by_topic: dict[str, dict] = {}
        for message in everything:
            if message["osoba"] != person or message["temat_id"] in groups:
                continue
            entry = by_topic.setdefault(message["temat_id"], {"temat_id": message["temat_id"],
                                                              "temat": message["temat"], "nowe": 0, "ostatnia": ""})
            entry["nowe"] += message["kierunek"] == FROM and message["stan"] in (NEW, WAITING)
            entry["ostatnia"] = max(entry["ostatnia"], message["czas"])
        return sorted(by_topic.values(), key=lambda e: e["ostatnia"], reverse=True)

    def topic(self, topic_id: str) -> list[dict]:
        """The messages of a topic, the newest first."""
        return sorted((m for m in self._all() if m["temat_id"] == topic_id), key=lambda m: m["id"], reverse=True)

    def last_from(self, topic_id: str) -> dict | None:
        """The newest message from the person in a topic (what a reply answers)."""
        return next((m for m in self.topic(topic_id) if m["kierunek"] == FROM), None)

    # --- a conversation of many people (ablelab-plany #89) -----------------------

    def _authors(self, messages: list[dict]) -> list[tuple[str, str]]:
        """[(key, name)] of who wrote in a thread besides the user, in order:
        the received messages, then the authors from the quotes (named as in
        the quote - never confirmed, like someone outside the list)."""
        found: dict[str, str] = {}
        writers = []
        for message in messages:
            if message["kierunek"] == FROM and not message.get("zwrot"):
                found.setdefault(message["email"].lower(), message["osoba"])
                writers += [message["osoba"], message.get("from_name")]
        # One writer and nobody else in To / Cc: an ordinary exchange. Its quotes may name the
        # user in another way ("Radosław"), the writer's second address or the author of a
        # forwarded mail - none of them takes part in it
        if len(found) < 2 and not any(m.get("inni") for m in messages):
            return list(found.items())
        for message in messages:
            for entry in message.get("historia") or []:
                key = (entry.get("adres") or entry.get("kto") or "").lower()
                if not key or key == self.own or key in found or self._is_user(entry):
                    continue
                # Without an address only a name that is not one of the writers ("Tomek Nowak"
                # in an Outlook quote is "Tomek" from the list, or the name from their From)
                if not entry.get("adres") and any(_same_name(entry.get("kto"), w) for w in writers):
                    continue
                found[key] = self._outside_name(entry.get("kto") or "", entry.get("adres") or "")
        return list(found.items())

    def _is_user(self, entry: dict) -> bool:
        """A quoted message of the user (by the address, or the user's name)."""
        try:
            name = self.people.user() or ""
        except (KeyError, TypeError):
            name = ""
        return bool(entry.get("adres") and entry["adres"] == self.own) or _same_name(entry.get("kto"), name)

    def _groups(self, everything: list[dict]) -> dict[str, list[str]]:
        """{temat_id: names} of the threads with at least two writers besides the user."""
        topics: dict[str, list[dict]] = {}
        for message in everything:
            topics.setdefault(message["temat_id"], []).append(message)
        groups = {}
        for topic_id, messages in topics.items():
            authors = self._authors(sorted(messages, key=lambda m: m["id"]))
            if len(authors) >= 2:
                groups[topic_id] = [name for _, name in authors]
        return groups

    def group(self, topic_id: str) -> list[str]:
        """The names in a conversation of many people; [] - an ordinary topic."""
        return self._groups([m for m in self._all() if m["temat_id"] == topic_id]).get(topic_id, [])

    def thread(self, topic_id: str) -> list[dict]:
        """The messages of a topic, the oldest first."""
        return list(reversed(self.topic(topic_id)))

    def _matches(self, entry: dict, message: dict) -> bool:
        """A quoted message is this saved one: the same author and time, or the same beginning."""
        if message["kierunek"] == TO:
            same_author = entry.get("adres") == self.own or self._is_user(entry)
        else:
            same_author = (entry.get("adres") or "") == message["email"].lower() or any(
                _same_name(entry.get("kto"), name) for name in (message["osoba"], message.get("from_name")))
        if not same_author:
            return False
        start = " ".join((entry.get("tresc") or "").split())[:HISTORY_SAME_START].lower()
        if start and start == " ".join(message["tresc"].split())[:HISTORY_SAME_START].lower():
            return True
        when = entry.get("kiedy") or ""
        if "T" not in when:
            return False
        try:
            quoted = datetime.fromisoformat(when)
            saved = datetime.fromisoformat(message.get("czas_nadania") or message["czas"]).astimezone(ZONE)
        except ValueError:
            return False
        return abs(saved.replace(tzinfo=None) - quoted) <= HISTORY_MATCH

    def missing_history(self, topic_id: str) -> list[dict]:
        """The earlier messages of a thread the user never got (added halfway),
        from the quotes, the oldest first: [{"kto", "kiedy", "tresc"}] - "kto"
        the name to read. Shown when a reference points at a mail Kompan has not
        got; without references at all - only the quotes of the first message."""
        messages = self.thread(topic_id)
        if not messages:
            return []
        known = {m["message_id"] for m in self._all() if m.get("message_id")}
        references = [r for m in messages for r in m.get("odnosniki") or []]
        if references:
            if all(r in known for r in references):
                return []
            sources = messages
        else:
            sources = messages[:1]
        found, seen = [], set()
        for message in sources:
            for entry in message.get("historia") or []:
                key = ((entry.get("adres") or entry.get("kto") or "").lower(), entry.get("kiedy"),
                       " ".join((entry.get("tresc") or "").split())[:HISTORY_SAME_START])
                if key in seen or any(self._matches(entry, m) for m in messages):
                    continue
                seen.add(key)
                name = ("Ty" if self._is_user(entry) else
                        self._outside_name(entry.get("kto") or "", entry.get("adres") or ""))
                found.append({"kto": name, "kiedy": entry.get("kiedy"), "tresc": entry.get("tresc") or ""})
        return found

    def close_waiting(self, topic_id: str) -> None:
        """A reply to a conversation of many people (or NIE ODPOWIADAM): everything in it is dealt with."""
        for message in self.thread(topic_id):
            if message["kierunek"] == FROM and message["stan"] in (NEW, WAITING):
                self.update(message["id"], stan=CLOSED)

    def everybody(self, topic_id: str, besides: str = "") -> list[dict]:
        """[{"imie", "email"}] - everybody in a conversation of many people
        (the received messages and who got them), without the user and `besides`."""
        found: dict[str, dict] = {}
        for message in self.thread(topic_id):
            if message.get("zwrot"):
                continue
            if message["kierunek"] == FROM:
                found.setdefault(message["email"].lower(), {"imie": message["osoba"], "email": message["email"]})
            for other in message.get("inni") or []:
                found.setdefault(other["email"].lower(), dict(other))
        skip = {self.own, besides.lower(), ""}
        return [p for key, p in found.items() if key not in skip]

    # --- announcements (AP's Notifier) ----------------------------------------

    def announcements(self, startup: bool) -> list[str]:
        """What AP should say outside Kompan: each new message once - a
        conversation of many people once for all its new messages, and not
        again while they are not read; at the start of AP also what still waits."""
        said = []
        new = self.new()
        groups = self._groups(self._all()) if new else {}
        for topic_id, names in groups.items():
            fresh = [m for m in new if m["temat_id"] == topic_id]
            if not fresh or all(m["ogloszona"] for m in fresh):
                continue
            if not any(m["ogloszona"] for m in fresh):  # an unread announced one: no second announcement
                said.append(f"{group_news(fresh[0]['temat'], names, len(fresh))} Przeczytasz ją w Kompanie.")
            for message in fresh:
                if not message["ogloszona"]:
                    self.update(message["id"], ogloszona=True)
        for message in new:
            if message["temat_id"] in groups:
                continue
            if not message["ogloszona"]:
                if message.get("zwrot"):
                    said.append(f"{bounce_news(message)} Więcej w Kompanie.")
                else:
                    said.append(f"Masz nową wiadomość. Pisze {message['osoba']}{ad_news(message)}. "
                                "Przeczytasz ją w Kompanie.")
                self.update(message["id"], ogloszona=True)
        if startup and not said:
            names = sorted({writer(m) for m in self.waiting()})
            if names:
                said.append(f"W Kompanie czekają wiadomości od: {', '.join(names)}.")
        return said


# --- the mailbox ------------------------------------------------------------

class Inbox:
    """Mails that came to the inbox after Kompan was connected, by IMAP (the
    same app password as for sending).

    The first check only remembers where the inbox is (the next UID) - old
    mail, read or not, is never taken. Later checks take the mails with a
    higher UID, at most MAX_PER_CHECK at a time, in order; the point moves
    on after each handled mail, so a failure leaves the rest for the next
    check. The inbox is opened read-only and fetched with PEEK: Gmail flags
    (read / unread) stay as they were. A new UIDVALIDITY (another mailbox
    or Gmail renumbered it) - the point is set again, nothing old taken.

    state - dane-kompan/poczta_stan.json: {"uidvalidity", "ostatni_uid", "od"}."""

    def __init__(self, user: str, password: str, state: Path):
        self.user, self.password = user, password
        self.state = state

    def _load(self) -> dict | None:
        try:
            return json.loads(self.state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self, validity: int, last: int, since: str) -> None:
        partial = self.state.with_name(self.state.name + ".part")
        partial.write_text(json.dumps({"uidvalidity": validity, "ostatni_uid": last, "od": since}),
                           encoding="utf-8")
        partial.replace(self.state)

    def __call__(self, handle: Callable[[bytes], None]) -> None:
        """handle(raw) for every mail that came since the last check."""
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=IMAP_TIMEOUT) as imap:
            imap.login(self.user, self.password)
            _, status = imap.status("INBOX", "(UIDNEXT UIDVALIDITY)")
            found = dict(UID_STATUS.findall(status[0].decode() if isinstance(status[0], bytes) else status[0]))
            following, validity = int(found["UIDNEXT"]), int(found["UIDVALIDITY"])
            saved = self._load()
            if not saved or saved.get("uidvalidity") != validity:
                # Connected now: from here on, nothing old
                self._save(validity, following - 1, _now())
                return
            last, since = saved["ostatni_uid"], saved["od"]
            if following - 1 <= last:
                return  # nothing new - no need to open the inbox
            imap.select("INBOX", readonly=True)
            _, result = imap.uid("SEARCH", None, f"UID {last + 1}:*")
            # "N:*" gives the highest UID even when it is below N
            uids = sorted(int(u) for u in (result[0] or b"").split() if int(u) > last)
            for uid in uids[:MAX_PER_CHECK]:
                _, data = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
                raw = next((item[1] for item in data if isinstance(item, tuple)), None)
                if raw:  # None - deleted in the meantime
                    handle(raw)
                self._save(validity, uid, since)


class Checker:
    """The service's background loop: every CHECK seconds the mailbox."""

    def __init__(self, fetch: Callable[[Callable[[bytes], None]], None], correspondence: Correspondence,
                 on_new: Callable[[dict], None] | None = None):
        self.fetch = fetch
        self.correspondence = correspondence
        self.on_new = on_new  # e.g. recordings of the new message
        # For the health of the service (the alarm): the last check that worked,
        # and the failures since then - {"since", "at", "kind"}, without the message
        self.checked_at: str | None = None
        self.error: dict | None = None

    def check(self) -> None:
        new = []

        def handle(raw: bytes) -> None:
            message = self.correspondence.receive(raw)
            if message:
                new.append(message["id"])
            if message and self.on_new:
                self.on_new(message)

        start = time.monotonic()
        try:
            self.fetch(handle)
        except Exception as error:  # noqa: BLE001 - no internet, wrong password, ...
            self.correspondence.log.write("poczta_blad", blad=f"{type(error).__name__}: {error}")
            # The message may hold an address - only its kind here
            logger.warning("mailbox check failed kind=%s new=%s", type(error).__name__, len(new))
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.error = {"since": self.error["since"] if self.error else now, "at": now,
                          "kind": type(error).__name__}
            return
        self.checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.error = None
        logger.debug("mailbox checked new=%s ms=%s", len(new), round((time.monotonic() - start) * 1000))

    def forever(self) -> None:
        stop = threading.Event()
        while True:
            self.check()
            stop.wait(CHECK)


def new_message_id(sender: str) -> str:
    return make_msgid(domain=sender.rpartition("@")[2] or "kompan.local")
