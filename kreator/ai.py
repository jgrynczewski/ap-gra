"""The only place that talks to the AI (Claude API).

Every call is logged before it is sent (the full request) and after the
answer comes (the full answer, tokens, request id) - or the error. Nothing
else in the code may call the API, so nothing reaches the AI unlogged.

The answer is JSON in a fixed shape (output_config.format with a JSON
schema), so the code gets data, not free text. The key comes from
ANTHROPIC_API_KEY (the .env file of the ap-gra-kreator service).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from collections.abc import Callable

from engine.log import Log

# docker logs: one line per answer or error, without any text (engine/logs.py).
# Retries of the SDK are logged by its own logger (anthropic._base_client).
logger = logging.getLogger("ai")

MODEL = os.environ.get("AP_GRA_MODEL", "claude-opus-5-5")
# Questions are short - medium is enough and keeps the wait short
EFFORT = os.environ.get("AP_GRA_EFFORT", "medium")
# Writing the game (outline, scenario, story check) - nobody waits for it
# live, the quality matters more
GAME_EFFORT = os.environ.get("AP_GRA_EFFORT_GRA", "high")
MAX_TOKENS = 16000
GAME_MAX_TOKENS = 64000  # a whole scenario with thinking
# On a refusal by the safety classifiers the API itself retries on a model
# chosen by the refusal category (server-side fallback)
BETAS = ["server-side-fallback-2026-07-01"]


class AIError(Exception):
    """The AI did not give a usable answer (no key, network, refusal,
    answer cut off, not JSON). The message is for the log, not the user;
    offline - no connection (no internet), so the user can be told that."""

    def __init__(self, message: str, offline: bool = False):
        super().__init__(message)
        self.offline = offline


class AICancelled(AIError):
    """The answer is not needed any more (the user went back): the stream was
    closed, so the API stopped generating and the rest is not paid for."""


# Without the final usage (a stream closed early) the output is estimated from
# the text received - about this many characters per token
CHARS_PER_TOKEN = 3


def offline(error: Exception) -> bool:
    """No connection to the API (no internet, no DNS, timeout) - not an API error."""
    try:
        import anthropic
    except ImportError:
        anthropic = None
    if anthropic and isinstance(error, anthropic.APIConnectionError):  # with APITimeoutError
        return True
    return isinstance(error, OSError)


def error_kind(error: AIError) -> str:
    """What went wrong, without any text of the conversation or of the API
    answer (the health of a service, the alarm): "offline", "no_credit", or
    the name of the error ("AuthenticationError", "AIError" - a refusal,
    an answer cut off, not JSON)."""
    if error.offline:
        return "offline"
    cause = error.__cause__
    if cause is not None and "credit balance" in str(cause).lower():
        return "no_credit"
    return type(cause or error).__name__


def _usage_line(purpose: str, start: float, response) -> None:
    usage = response.usage
    logger.info("answer purpose=%s model=%s ms=%s in=%s out=%s cache_read=%s stop=%s", purpose, response.model,
             round((time.monotonic() - start) * 1000), usage.input_tokens, usage.output_tokens,
             getattr(usage, "cache_read_input_tokens", None), response.stop_reason)


def _error_line(purpose: str, start: float, error: AIError) -> None:
    logger.error("failed purpose=%s ms=%s error_kind=%s", purpose, round((time.monotonic() - start) * 1000),
              error_kind(error))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Out of credit does not pass by itself: for this long after such an error the
# AI is not asked again (no answer, no ten tries in a row - ablelab-plany #133)
NO_CREDIT_PAUSE = 600  # [s]


def no_credit(error: AIError) -> bool:
    return error_kind(error) == "no_credit"


def out_of_credit(ai: "AI", now: datetime | None = None) -> bool:
    """The last error of this AI was no credit, less than NO_CREDIT_PAUSE ago,
    and no answer has come since then (an answer in the same second came
    before it: the times are to a second, credit is not topped up that fast)."""
    error = ai.last_error
    if not error or error["kind"] != "no_credit" or (ai.last_ok and ai.last_ok > error["at"]):
        return False
    now = now or datetime.now(timezone.utc)
    return (now - datetime.fromisoformat(error["at"])).total_seconds() < NO_CREDIT_PAUSE


def _tracked(method):
    """The time of the last answer and of the last error (AI.last_ok, AI.last_error)."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            result = method(self, *args, **kwargs)
        except AICancelled:
            raise
        except AIError as error:
            self.last_error = {"at": _now(), "kind": error_kind(error)}
            raise
        self.last_ok = _now()
        return result
    return wrapper


def default_client():
    import anthropic

    # Retries of 429/5xx/network errors are done by the SDK (3 tries)
    return anthropic.Anthropic(max_retries=3, timeout=120.0)


def configured() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


class AI:
    def __init__(self, client=None, model: str = MODEL, effort: str = EFFORT, on_usage=None):
        self._client = client
        self.model = model
        self.effort = effort
        self.on_usage = on_usage  # on_usage(model, usage) after every answer (kompan/koszty.py)
        self.last_ok: str | None = None  # since the start of the service
        self.last_error: dict | None = None  # {"at", "kind"} - error_kind()

    @property
    def client(self):
        if self._client is None:
            self._client = default_client()
        return self._client

    @_tracked
    def ask(self, log: Log, purpose: str, system: str | list[dict], messages: list[dict], schema: dict,
            effort: str | None = None, max_tokens: int = MAX_TOKENS,
            cancelled: Callable[[], bool] | None = None) -> dict:
        """Send the conversation, return the answer as a dict matching schema.

        Streamed (the SDK collects the whole message): a long answer, like a
        scenario, would not fit the time limit of a single request.

        cancelled() - checked between the stream events; True closes the
        stream and raises AICancelled (what was generated so far is counted)."""
        if cancelled and cancelled():
            raise AICancelled("odpowiedź niepotrzebna (przed wysłaniem)")
        request = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
            "output_config": {"effort": effort or self.effort,
                              "format": {"type": "json_schema", "schema": schema}},
            "betas": BETAS,
            "fallbacks": "default",
        }
        log.write("ai_zapytanie", cel=purpose, zapytanie=request)
        start = time.monotonic()
        try:
            with self.client.beta.messages.stream(**request) as stream:
                if cancelled:
                    for _ in stream:
                        if cancelled():
                            # Leaving the with closes the connection - the API stops generating
                            self._cancelled(log, purpose, stream)
                            logger.info("cancelled purpose=%s ms=%s", purpose,
                                        round((time.monotonic() - start) * 1000))
                            raise AICancelled("odpowiedź niepotrzebna (przerwana)")
                response = stream.get_final_message()
        except AICancelled:
            raise
        except Exception as error:  # noqa: BLE001 - every failure is logged, then reported
            log.write("ai_blad", cel=purpose, blad=f"{type(error).__name__}: {error}")
            failure = AIError(f"{type(error).__name__}: {error}", offline=offline(error))
            failure.__cause__ = error
            _error_line(purpose, start, failure)
            raise failure from error

        # After a fallback mid-answer the text before the switch is a partial
        # answer of the first model - only the text after the last switch counts
        text = ""
        for block in response.content:
            if block.type == "fallback":
                text = ""
            elif block.type == "text":
                text += block.text
        usage = response.usage
        log.write("ai_odpowiedz", cel=purpose, odpowiedz=text,
                  model=response.model, powod_konca=response.stop_reason,
                  id_zapytania=getattr(response, "_request_id", None),
                  tokeny={"wejscie": usage.input_tokens, "wyjscie": usage.output_tokens,
                          "z_pamieci": getattr(usage, "cache_read_input_tokens", None),
                          "do_pamieci": getattr(usage, "cache_creation_input_tokens", None)})
        _usage_line(purpose, start, response)
        if self.on_usage:
            self.on_usage(response.model, usage)
        if response.stop_reason == "refusal":
            raise AIError("AI odmówiło odpowiedzi")
        if response.stop_reason == "max_tokens":
            raise AIError("odpowiedź AI ucięta (max_tokens)")
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            logger.warning("answer not JSON purpose=%s chars=%s", purpose, len(text))
            raise AIError(f"odpowiedź AI to nie JSON: {error}") from error

    def _cancelled(self, log: Log, purpose: str, stream) -> None:
        """A stream closed early: the usage so far goes to the log and the
        costs. The input is known from the start of the message; the output
        only at its end - until then it is estimated from the text received."""
        try:
            snapshot = stream.current_message_snapshot
        except AssertionError:  # the SDK: no message started yet
            snapshot = None
        if snapshot is None:
            log.write("ai_przerwane", cel=purpose, tokeny=None)
            return
        usage = snapshot.usage
        received = sum(len(getattr(block, "thinking", "") or getattr(block, "text", "") or "")
                       for block in snapshot.content)
        output = max(usage.output_tokens or 0, received // CHARS_PER_TOKEN)
        partial = SimpleNamespace(input_tokens=usage.input_tokens, output_tokens=output,
                                  cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", None),
                                  cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", None))
        log.write("ai_przerwane", cel=purpose, model=snapshot.model,
                  tokeny={"wejscie": partial.input_tokens, "wyjscie": output, "wyjscie_szacowane": True,
                          "z_pamieci": partial.cache_read_input_tokens,
                          "do_pamieci": partial.cache_creation_input_tokens})
        if self.on_usage:
            self.on_usage(snapshot.model, partial)

    @_tracked
    def search(self, log: Log, purpose: str, system: str, messages: list[dict], tools: list[dict],
               effort: str | None = None, max_tokens: int = MAX_TOKENS) -> tuple[str, list[str]]:
        """Like ask(), but with server tools (web search) and a plain text answer:
        the API does not allow citations - always on with web search - together
        with a JSON schema. Returns the text of the final answer and the
        addresses of the pages it cites (in order, without repeats)."""
        request = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
            "tools": tools,
            "output_config": {"effort": effort or self.effort},
            "betas": BETAS,
            "fallbacks": "default",
        }
        log.write("ai_zapytanie", cel=purpose, zapytanie=request)
        start = time.monotonic()
        try:
            with self.client.beta.messages.stream(**request) as stream:
                response = stream.get_final_message()
        except Exception as error:  # noqa: BLE001 - every failure is logged, then reported
            log.write("ai_blad", cel=purpose, blad=f"{type(error).__name__}: {error}")
            failure = AIError(f"{type(error).__name__}: {error}", offline=offline(error))
            failure.__cause__ = error
            _error_line(purpose, start, failure)
            raise failure from error

        # Only the text after the last search (or fallback) is the answer; the
        # text before it is "I will look it up"
        text, urls = "", []
        for block in response.content:
            if block.type == "text":
                text += block.text
                for citation in getattr(block, "citations", None) or []:
                    url = getattr(citation, "url", None)
                    if url and url not in urls:
                        urls.append(url)
            elif block.type != "thinking":
                text, urls = "", []
        usage = response.usage
        tools_used = getattr(usage, "server_tool_use", None)
        log.write("ai_odpowiedz", cel=purpose, odpowiedz=text, zrodla=urls,
                  model=response.model, powod_konca=response.stop_reason,
                  id_zapytania=getattr(response, "_request_id", None),
                  tokeny={"wejscie": usage.input_tokens, "wyjscie": usage.output_tokens,
                          "z_pamieci": getattr(usage, "cache_read_input_tokens", None),
                          "do_pamieci": getattr(usage, "cache_creation_input_tokens", None)},
                  wyszukiwania=getattr(tools_used, "web_search_requests", None))
        _usage_line(purpose, start, response)
        if self.on_usage:
            self.on_usage(response.model, usage)
        if response.stop_reason == "refusal":
            raise AIError("AI odmówiło odpowiedzi")
        if response.stop_reason in ("max_tokens", "pause_turn"):
            raise AIError(f"odpowiedź AI niedokończona ({response.stop_reason})")
        if not text.strip():
            logger.warning("empty answer purpose=%s", purpose)
            raise AIError("pusta odpowiedź AI")
        return text.strip(), urls
