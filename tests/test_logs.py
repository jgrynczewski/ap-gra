"""Technical logs of the services (engine/logs.py, ablelab-plany watki/logi.md)."""

import io
import logging
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import logs  # noqa: E402
from test_kompan import said  # noqa: E402
from test_kompan_poczta import mail, setup  # noqa: E402

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

LINE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d (DEBUG|INFO|WARNING|ERROR) [\w.-]+: .+")
SECRET = "Zanzibarek"  # a word that may be only in the content, never in the logs


class Captured:
    """What the service handler writes, at DEBUG."""

    def __enter__(self):
        logs.setup("test")
        self.handler = next(h for h in logging.getLogger().handlers if isinstance(h, logs._Handler))
        self.old_stream = self.handler.setStream(io.StringIO())
        self.old_level = logging.getLogger().level
        logging.getLogger().setLevel(logging.DEBUG)
        return self

    def __exit__(self, *exc):
        self.text = self.handler.stream.getvalue()
        self.handler.setStream(self.old_stream)
        logging.getLogger().setLevel(self.old_level)

    def lines(self) -> list[str]:
        return [line for line in self.text.splitlines() if line and not line.startswith((" ", "Traceback"))]


class FormatTest(unittest.TestCase):
    def test_one_line_with_time_level_and_module(self):
        with Captured() as out:
            logging.getLogger("kompan.poczta").warning("mail text empty %s", logs.fields(id="m1", raw_chars=12))
        self.assertTrue(LINE.fullmatch(out.lines()[-1]), out.lines())
        self.assertTrue(out.lines()[-1].endswith("WARNING kompan.poczta: mail text empty id=m1 raw_chars=12"))

    def test_start_line(self):
        with Captured() as out:
            logs.setup("kompan", model="claude-x", limit_usd=5.0)
        self.assertRegex(out.lines()[-1], r"INFO kompan: start version=\S+ model=claude-x limit_usd=5.0$")

    def test_a_failed_write_does_not_stop_the_program(self):
        handler = next(h for h in logging.getLogger().handlers if isinstance(h, logs._Handler))
        old = handler.setStream(None)  # writing raises
        try:
            logging.getLogger("x").warning("still going")
        finally:
            handler.setStream(old)


@unittest.skipIf(TestClient is None, "fastapi not installed")
class RequestTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        logs.log_requests(app, "svc")

        @app.get("/v1/svc/health")
        def health():
            return {"ok": True}

        @app.get("/v1/svc/work")
        def work():
            logging.getLogger("svc.work").info("working")
            return {"ok": True}

        @app.get("/v1/svc/broken")
        def broken():
            raise RuntimeError("boom")

        self.client = TestClient(app)

    def test_request_id_from_ap(self):
        with Captured() as out:
            response = self.client.get("/v1/svc/work", headers={"X-Request-ID": "ab12cd34"})
        self.assertEqual(response.headers["X-Request-ID"], "ab12cd34")
        self.assertTrue(any(line.endswith("INFO svc.work: working req=ab12cd34") for line in out.lines()), out.text)
        self.assertTrue(any(re.search(r"INFO svc.http: GET /v1/svc/work 200 ms=\d+ req=ab12cd34$", line)
                            for line in out.lines()), out.text)

    def test_own_request_id_without_the_header(self):
        with Captured() as out:
            response = self.client.get("/v1/svc/work")
        rid = response.headers["X-Request-ID"]
        self.assertRegex(rid, r"^[0-9a-f]{8}$")
        self.assertTrue(any(line.endswith(f"GET /v1/svc/work 200 ms={line.split('ms=')[1].split()[0]} req={rid}")
                            for line in out.lines() if "svc.http" in line), out.text)

    def test_a_strange_header_is_not_copied(self):
        response = self.client.get("/v1/svc/work", headers={"X-Request-ID": "a b%c\x01"})
        self.assertRegex(response.headers["X-Request-ID"], r"^[0-9a-f]{8}$")

    def test_health_only_at_debug(self):
        with Captured() as out:
            self.client.get("/v1/svc/health")
        self.assertTrue(any("DEBUG svc.http: GET /v1/svc/health 200" in line for line in out.lines()), out.text)

    def test_unhandled_exception_with_the_trace(self):
        with Captured() as out:
            response = self.client.get("/v1/svc/broken")
        self.assertEqual(response.status_code, 500)
        self.assertIn("ERROR svc.http: unhandled GET /v1/svc/broken kind=RuntimeError", out.text)
        self.assertIn("Traceback", out.text)
        self.assertIn("GET /v1/svc/broken 500", out.text)


class MailTest(unittest.TestCase):
    def test_empty_after_strip_quotes_warns(self):
        kompan, _, _ = setup()
        quoted = "W dniu 15.11.2026 o 17:40 Mama <mama@example.com> napisała:\n> Przyjdziesz w niedzielę?\n"
        with Captured() as out:
            message = kompan.correspondence.receive(mail(body=quoted))
        self.assertEqual(message["tresc"], "")
        warning = [line for line in out.lines() if "WARNING kompan.poczta" in line]
        self.assertEqual(len(warning), 1, out.text)
        self.assertIn(f"mail text empty after strip_quotes id={message['id']} raw_chars=", warning[0])

    def test_a_normal_mail_is_info_without_warning(self):
        kompan, _, _ = setup()
        with Captured() as out:
            kompan.correspondence.receive(mail())
        self.assertTrue(any("INFO kompan.poczta: new mail id=" in line for line in out.lines()), out.text)
        self.assertNotIn("WARNING", out.text)

    def test_no_content_names_or_addresses_in_the_logs(self):
        kompan, _, mailbox = setup(said(f"Co odpowiesz {SECRET}?", f"Przyjdę, {SECRET}", "Nie"),
                                   said("Dobrze.", "OK", "Dalej",
                                        message=("Odpisać?", f"Przyjdę na {SECRET}.", [], "Dzień dobry,")))
        with Captured() as out:
            kompan.correspondence.receive(mail(sender="jan@example.com", name=f"Jan {SECRET}",
                                               subject=f"Koncert {SECRET}", body=f"Gramy {SECRET} w sobotę."))
            kompan.mailbox.start("nowe")
            kompan.mailbox.answer(1)  # Odpowiedz
            conversation = kompan.get(kompan.mailbox.view()["rozmowa"])
            conversation.answer(1)
            conversation.answer(1)  # Wyślij
        self.assertEqual(len(mailbox.mails), 1)  # the whole path went through
        self.assertIn("kompan.wysylka: sent id=", out.text)
        self.assertIn("ai: answer purpose=rozmowa", out.text)
        self.assertNotIn(SECRET.lower(), out.text.lower())
        self.assertNotIn("jan@example.com", out.text)
        self.assertNotIn("Jan", out.text)


if __name__ == "__main__":
    unittest.main()
