"""Technical logs of the services (games, creator, Kompan, drawer) - for
`docker logs`, one line per event:

    2026-12-17 10:20:41 ERROR kompan.poczta: send failed kind=OSError req=a1b2c3d4

Shared rules (ablelab-plany watki/logi.md): local time and the level first
(ablelab/analityk.py reads it like that), DEBUG only with ABLELAB_LOG=DEBUG,
no content of conversations, mails or poems, no names or addresses - only
ids, kinds of events, numbers and names of exceptions. The content stays in
the JSON logs (engine/log.py), as before. Command line tools (tools/,
play.py) keep their print.
"""

from __future__ import annotations

import contextvars
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s%(req)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
HEADER = "X-Request-ID"
REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")  # from AP; anything else - our own id
ROOT = Path(__file__).resolve().parent.parent

# The id of the request being handled (X-Request-ID from AP or our own);
# every line written while it is handled ends with req=<id>
request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)


def fields(**values) -> str:
    """key=value pairs for the end of a line; None is left out."""
    return " ".join(f"{key}={value}" for key, value in values.items() if value is not None)


class _RequestId(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        found = request_id.get()
        record.req = f" req={found}" if found else ""
        return True


class _Handler(logging.StreamHandler):
    def handleError(self, record) -> None:  # noqa: N802 - logging API
        """A failed write never stops the service (watki/logi.md, rule 8)."""


def _thread_excepthook(args) -> None:
    """An exception in a background thread goes to the log with the trace."""
    if args.exc_type is SystemExit:
        return
    logging.getLogger("thread").error("background thread failed thread=%s kind=%s",
                                      getattr(args.thread, "name", None), args.exc_type.__name__,
                                      exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def version() -> str:
    """Short commit: AP_GRA_COMMIT (set at build) or git, else "?"."""
    found = os.environ.get("AP_GRA_COMMIT", "").strip()
    if found:
        return found[:8]
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() or "?"
    except (OSError, subprocess.SubprocessError):
        return "?"


def setup(service: str, **settings) -> logging.Logger:
    """Configure the logs of a service once and write the start line
    (name, version, settings without secrets). Returns the service logger."""
    root = logging.getLogger()
    if not any(isinstance(h, _Handler) for h in root.handlers):
        handler = _Handler(sys.stderr)
        handler.setFormatter(logging.Formatter(FORMAT, DATE_FORMAT))
        handler.addFilter(_RequestId())
        root.addHandler(handler)
    level = os.environ.get("ABLELAB_LOG", "INFO").upper()
    root.setLevel(level if level in logging.getLevelNamesMapping() else "INFO")
    # uvicorn: its lines in our format, access lines replaced by ours (log_requests)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    # The HTTP client of the SDK logs every request at INFO; its retries stay
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    threading.excepthook = _thread_excepthook
    log = logging.getLogger(service)
    log.info("start %s", fields(version=version(), **settings))
    return log


def new_request_id() -> str:
    return secrets.token_hex(4)


def log_requests(app, service: str) -> None:
    """One line per HTTP request (method, path, code, ms, req=); /health only
    at DEBUG; an unhandled exception - ERROR with the trace and 500."""
    from starlette.responses import PlainTextResponse

    log = logging.getLogger(f"{service}.http")

    @app.middleware("http")
    async def _log_request(request, call_next):
        given = (request.headers.get(HEADER) or "").strip()
        rid = given if REQUEST_ID.fullmatch(given) else new_request_id()
        token = request_id.set(rid)
        start = time.monotonic()
        try:
            try:
                response = await call_next(request)
            except Exception as error:  # noqa: BLE001 - logged with the trace, then 500
                log.error("unhandled %s %s kind=%s", request.method, request.url.path,
                          type(error).__name__, exc_info=True)
                response = PlainTextResponse("Internal Server Error", status_code=500)
            ms = round((time.monotonic() - start) * 1000)
            level = logging.DEBUG if request.url.path.endswith("/health") else logging.INFO
            log.log(level, "%s %s %s ms=%s", request.method, request.url.path, response.status_code, ms)
            response.headers[HEADER] = rid
            return response
        finally:
            request_id.reset(token)
