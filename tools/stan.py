r"""The state of an AP computer for the alarm (ablelab-plany #105, stage 1).

Every 5 minutes (a systemd timer, tools/systemd/) checks that the services
answer - the game server, the creator, Kompan (their /health) - that AP
runs and that there is room on the disk, and tells healthchecks.io: a ping
when all is well, /fail with a short reason ("kompan: timeout") when not.
On a normal shutdown the check is paused (--pause), so a computer switched
off sends no alarm; the first ping after the start resumes it. Silence
without a pause (a hang, no internet) is an alarm after the grace time set
in healthchecks.io - but not on battery: a laptop on battery goes to sleep
by itself after a while of no use (or runs flat), so there every ping is
followed by a pause and only failures are alarms. Kompan answering, but its mailbox failing for 30 min or
its AI without credit, is a failure too (stage 2).

Only technical data go out: service names, "ok" / a reason / an HTTP code.
Never the answers of the services (Kompan's health has names of people).

Runs on the AP computer with the system Python (3.8, Ubuntu 20.04), only
the standard library. Configuration outside the repository, one file per
computer (chmod 600), default ~/.ablelab/stan.conf:

    [healthchecks]
    ping_url = https://hc-ping.com/<uuid of the check of this computer>
    api_key = <API key of the project, for --pause>
    # api_url = https://healthchecks.io   (another instance - Healthchecks is open source)

    [checks]
    # min_free_gb = 2
    # ap_process = python.*ap\.py    (pgrep -f; empty - AP is not checked)
    # boot_grace_min = 10   (just after the start: failures are not reported yet)

    [services]
    # name = health address; without this section: the three below
    # gry = http://127.0.0.1:8766/v1/health
    # iot = http://127.0.0.1:8765/...

    python3 tools/stan.py              # check and report
    python3 tools/stan.py --dry-run    # check and print, send nothing
    python3 tools/stan.py --pause      # the computer is being switched off
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CONFIG = Path.home() / ".ablelab" / "stan.conf"
SERVICES = {"gry": "http://127.0.0.1:8766/v1/health",
            "kreator": "http://127.0.0.1:8767/v1/kreator/health",
            "kompan": "http://127.0.0.1:8768/v1/kompan/health"}
API_URL = "https://healthchecks.io"
TIMEOUT = 10  # [s] one service
SEND_TIMEOUT = 10  # [s] healthchecks.io
SEND_TRIES = 2
MIN_FREE_GB = 2.0
AP_PROCESS = r"python.*ap\.py"  # pgrep -f: AP is "python ap.py" (Python 2.7)
BOOT_GRACE_MIN = 10.0
MAIL_SILENT_MIN = 30  # Kompan's mailbox failing this long - an alarm (one failure is no news)
POWER = Path("/sys/class/power_supply")
AI_FATAL = {"no_credit": "brak środków", "AuthenticationError": "zły klucz"}  # until an answer comes


class ConfigError(Exception):
    pass


def load(path: Path) -> dict:
    """The settings of this computer; ConfigError - missing or wrong."""
    parser = configparser.ConfigParser()
    try:
        with open(str(path), encoding="utf-8") as f:
            parser.read_file(f)
    except OSError as e:
        raise ConfigError(f"{path}: {e.strerror}")
    except configparser.Error as e:
        raise ConfigError(f"{path}: {e}")
    ping_url = parser.get("healthchecks", "ping_url", fallback="").strip().rstrip("/")
    if not ping_url.startswith("https://"):
        raise ConfigError(f"{path}: [healthchecks] ping_url must start with https://")
    try:
        min_free = parser.getfloat("checks", "min_free_gb", fallback=MIN_FREE_GB)
        grace = parser.getfloat("checks", "boot_grace_min", fallback=BOOT_GRACE_MIN)
    except ValueError as e:
        raise ConfigError(f"{path}: [checks] {e}")
    services = dict(parser.items("services")) if parser.has_section("services") else dict(SERVICES)
    return {"ping_url": ping_url,
            "api_key": parser.get("healthchecks", "api_key", fallback="").strip(),
            "api_url": parser.get("healthchecks", "api_url", fallback=API_URL).strip().rstrip("/"),
            "min_free_gb": min_free, "boot_grace_min": grace,
            "ap_process": parser.get("checks", "ap_process", fallback=AP_PROCESS).strip(),
            "services": {name: url.strip() for name, url in services.items() if url.strip()}}


# --- the checks: each returns None (all right) or a short reason -------------

def check_service(url: str, timeout: float = TIMEOUT) -> str | None:
    """A /health answering 200 with {"ok": true}; its content is not kept."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except socket.timeout:  # no answer while reading (Python 3.8: not TimeoutError)
        return "timeout"
    except (urllib.error.URLError, ConnectionError) as e:
        reason = getattr(e, "reason", e)
        return "timeout" if "timed out" in str(reason) else "brak połączenia"
    except (OSError, ValueError):  # a timeout while reading, not JSON
        return "zła odpowiedź"
    if not (isinstance(data, dict) and data.get("ok") is True):
        return "zła odpowiedź"
    return health_warning(data)


def _time(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def health_warning(data: dict, now: datetime | None = None) -> str | None:
    """A service that answers, but does not work (Kompan, #105 stage 2): the
    mailbox failing for MAIL_SILENT_MIN, or the AI refusing every answer (no
    credit, a wrong key) - until an answer comes after the error."""
    now = now or datetime.now(timezone.utc)
    mail = data.get("mail_error")
    since = _time(mail.get("since")) if isinstance(mail, dict) else None
    if since and since.tzinfo and (now - since).total_seconds() >= MAIL_SILENT_MIN * 60:
        return f"poczta nie działa od {int((now - since).total_seconds() // 60)} min"
    ai = data.get("ai_error")
    if isinstance(ai, dict) and ai.get("kind") in AI_FATAL:
        at, ok = _time(ai.get("at")), _time(data.get("ai_ok"))
        if at and (ok is None or ok < at):
            return f"AI: {AI_FATAL[ai['kind']]}"
    return None


def check_process(name: str) -> str | None:
    """A process with this in its command line (AP: python ap.py)."""
    try:
        found = subprocess.run(["pgrep", "-f", name], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return "nie da się sprawdzić"
    return None if found else "nie działa"


def check_disk(min_free_gb: float, path: str = "/") -> str | None:
    free = shutil.disk_usage(path).free / 1e9
    return None if free >= min_free_gb else f"zostało {free:.1f} GB"


def uptime_min() -> float | None:
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0]) / 60
    except (OSError, ValueError, IndexError):
        return None


def problems(config: dict, service=check_service, process=check_process, disk=check_disk) -> list:
    """["kompan: timeout", "ap: nie działa", ...] - empty when all is well."""
    found = []
    for name, url in config["services"].items():
        reason = service(url)
        if reason:
            found.append(f"{name}: {reason}")
    if config["ap_process"]:
        reason = process(config["ap_process"])
        if reason:
            found.append(f"ap: {reason}")
    reason = disk(config["min_free_gb"])
    if reason:
        found.append(f"dysk: {reason}")
    return found


# --- telling healthchecks.io ---------------------------------------------------

def send(url: str, data: bytes | None = None, headers: dict | None = None,
         tries: int = SEND_TRIES, wait: float = 5.0) -> bool:
    """A POST (or GET without data); a second try after a moment."""
    for attempt in range(tries):
        request = urllib.request.Request(url, data=data, headers=headers or {},
                                         method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(request, timeout=SEND_TIMEOUT) as response:
                if 200 <= response.status < 300:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        if attempt < tries - 1:
            time.sleep(wait)
    return False


def report(config: dict, found: list, sender=send) -> bool:
    if not found:
        return sender(config["ping_url"])
    text = "\n".join(found).encode("utf-8")
    return sender(config["ping_url"] + "/fail", data=text, headers={"Content-Type": "text/plain; charset=utf-8"})


def pause(config: dict, sender=send) -> bool:
    """The computer is being switched off: no alarm until the next ping."""
    if not config["api_key"]:
        return False
    uuid = config["ping_url"].rsplit("/", 1)[-1]
    return sender(f"{config['api_url']}/api/v3/checks/{uuid}/pause", data=b"",
                  headers={"X-Api-Key": config["api_key"]}, tries=1)


def on_battery(power: Path = POWER) -> bool:
    """A laptop running on its own battery: it discharges and no charger is in
    (AC or USB-C, a weak charger can still let it discharge). Batteries of a
    mouse or a keyboard (scope Device) do not count. A desktop or a state that
    cannot be read: not on battery."""
    discharging = False
    for supply in sorted(power.glob("*")) if power.is_dir() else []:
        try:
            if (supply / "type").read_text().strip() == "Battery":
                scope = supply / "scope"
                if scope.exists() and scope.read_text().strip() == "Device":
                    continue  # a mouse's or a keyboard's battery
                status = (supply / "status").read_text().strip()
                if status == "Charging":
                    return False  # a charger is in
                discharging = discharging or status == "Discharging"  # a second battery may rest (Full)
            elif (supply / "online").exists() and (supply / "online").read_text().strip() != "0":
                # a cable is in (1, or 2 - USB-C programmable); every such supply counts,
                # also one marked as a device's (USB-C ports can be): a false alarm is
                # better than a missed one
                return False
        except OSError:
            return False
    return discharging


def run(config: dict, dry_run: bool = False, uptime=uptime_min, checks=problems, sender=send,
        battery=on_battery) -> int:
    found = checks(config)
    started = uptime()
    if found and started is not None and started < config["boot_grace_min"]:
        # Just after the start the services and AP are still starting: not an alarm
        print(f"Start systemu ({started:.0f} min): {'; '.join(found)} - nie zgłaszam.")
        return 0
    print("; ".join(found) if found else "Wszystko działa.")
    if dry_run:
        return 0
    if report(config, found, sender):
        if not found and battery():
            # Sleep or a flat battery is not a failure: no alarm for silence until the next ping
            print("Na baterii: alarm o ciszy wstrzymany do następnego sygnału."
                  if pause(config, sender) else "Na baterii: nie udało się wstrzymać alarmu (api_key?).")
        return 0
    print("Nie udało się wysłać stanu do healthchecks.io.", file=sys.stderr)
    return 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("ABLELAB_STAN_CONF", str(CONFIG))))
    parser.add_argument("--pause", action="store_true", help="wyłączanie komputera: pauza alarmu")
    parser.add_argument("--dry-run", action="store_true", help="tylko sprawdź i wypisz")
    args = parser.parse_args(argv)
    try:
        config = load(args.config)
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 2
    if args.pause:
        if pause(config):
            print("Alarm wstrzymany do następnego startu.")
            return 0
        print("Nie udało się wstrzymać alarmu (api_key?).", file=sys.stderr)
        return 1
    return run(config, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
