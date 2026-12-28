"""tools/stan.py - the state of an AP computer for the alarm (ablelab-plany #105),
against a fake server on localhost: the services and healthchecks.io."""

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import stan  # noqa: E402


class Fake(BaseHTTPRequestHandler):
    """/ok, /down (500), /slow (no answer in time), /notok ({"ok": false}),
    /hc/... (healthchecks.io: every request is kept)."""
    received = []

    def _answer(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/hc/"):
            Fake.received.append(("GET", self.path, b"", dict(self.headers)))
            return self._answer(200, b"OK")
        if self.path == "/slow":
            threading.Event().wait(1.5)
        body = {"/ok": {"ok": True, "osoby": ["Mama"]}, "/notok": {"ok": False}}.get(self.path)
        if body is None:
            return self._answer(500)
        self._answer(200, json.dumps(body).encode())

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        Fake.received.append(("POST", self.path, self.rfile.read(length), dict(self.headers)))
        self._answer(200, b"OK")

    def log_message(self, *args):
        pass


class StanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Fake)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        Fake.received = []

    def config(self, **changes):
        config = {"ping_url": f"{self.base}/hc/abc-123", "api_key": "key", "api_url": f"{self.base}/hc-api",
                  "min_free_gb": 2.0, "boot_grace_min": 10.0, "ap_process": "",
                  "services": {"gry": f"{self.base}/ok"}}
        config.update(changes)
        return config

    def test_services(self):
        self.assertIsNone(stan.check_service(f"{self.base}/ok"))
        self.assertEqual(stan.check_service(f"{self.base}/down"), "HTTP 500")
        self.assertEqual(stan.check_service(f"{self.base}/notok"), "zła odpowiedź")
        self.assertEqual(stan.check_service(f"{self.base}/slow", timeout=0.3), "timeout")
        self.assertEqual(stan.check_service("http://127.0.0.1:1/v1/health"), "brak połączenia")

    def test_kompan_that_answers_but_does_not_work(self):
        now = stan.datetime(2026, 12, 17, 12, 0, tzinfo=stan.timezone.utc)
        mail = {"since": "2026-12-17T11:20:00+00:00", "at": "2026-12-17T11:59:00+00:00", "kind": "OSError"}
        self.assertEqual(stan.health_warning({"ok": True, "mail_error": mail}, now), "poczta nie działa od 40 min")
        mail["since"] = "2026-12-17T11:45:00+00:00"
        self.assertIsNone(stan.health_warning({"ok": True, "mail_error": mail}, now))  # not long yet
        ai = {"at": "2026-12-17T11:00:00+00:00", "kind": "no_credit"}
        self.assertEqual(stan.health_warning({"ok": True, "ai_error": ai, "ai_ok": None}, now), "AI: brak środków")
        self.assertIsNone(stan.health_warning({"ok": True, "ai_error": ai, "ai_ok": "2026-12-17T11:30:00+00:00"}, now))
        self.assertIsNone(stan.health_warning({"ok": True, "ai_error": dict(ai, kind="AIError")}, now))  # one refusal
        self.assertIsNone(stan.health_warning({"ok": True, "mail_error": {"since": "zle"}, "ai_error": "x"}, now))
        self.assertIsNone(stan.health_warning({"ok": True}, now))  # the game server, the creator

    def test_problems_name_only_services_and_reasons(self):
        config = self.config(services={"gry": f"{self.base}/ok", "kompan": f"{self.base}/down"},
                             ap_process="python.*ap\\.py")
        found = stan.problems(config, process=lambda name: "nie działa", disk=lambda gb: "zostało 0.5 GB")
        self.assertEqual(found, ["kompan: HTTP 500", "ap: nie działa", "dysk: zostało 0.5 GB"])
        self.assertEqual(stan.problems(self.config(), disk=lambda gb: None), [])

    def test_ping_when_all_is_well(self):
        self.assertEqual(stan.run(self.config(), uptime=lambda: 60, checks=lambda c: [], battery=lambda: False), 0)
        self.assertEqual([(m, p) for m, p, _, _ in Fake.received], [("GET", "/hc/abc-123")])

    def test_fail_with_the_reasons_only(self):
        config = self.config(services={"kompan": f"{self.base}/ok", "kreator": f"{self.base}/down"})
        self.assertEqual(stan.run(config, uptime=lambda: 60,
                                  checks=lambda c: stan.problems(c, disk=lambda gb: None)), 0)
        method, path, body, _ = Fake.received[0]
        self.assertEqual((method, path, body.decode()), ("POST", "/hc/abc-123/fail", "kreator: HTTP 500"))
        self.assertNotIn(b"Mama", body)  # nothing from the answers of the services

    def test_just_after_the_start_failures_wait(self):
        self.assertEqual(stan.run(self.config(), uptime=lambda: 4, checks=lambda c: ["ap: nie działa"]), 0)
        self.assertEqual(Fake.received, [])
        stan.run(self.config(), uptime=lambda: 4, checks=lambda c: [])  # all well: a ping at once
        self.assertEqual(len(Fake.received), 1)

    def test_dry_run_sends_nothing(self):
        stan.run(self.config(), dry_run=True, uptime=lambda: 60, checks=lambda c: ["dysk: zostało 1.0 GB"])
        self.assertEqual(Fake.received, [])

    def test_pause_on_shutdown(self):
        self.assertTrue(stan.pause(self.config()))
        method, path, _, headers = Fake.received[0]
        self.assertEqual((method, path, headers.get("X-Api-Key")), ("POST", "/hc-api/api/v3/checks/abc-123/pause", "key"))
        self.assertFalse(stan.pause(self.config(api_key="")))

    def test_on_battery_every_ping_is_followed_by_a_pause(self):
        self.assertEqual(stan.run(self.config(), uptime=lambda: 60, checks=lambda c: [], battery=lambda: True), 0)
        self.assertEqual([(m, p) for m, p, _, _ in Fake.received],
                         [("GET", "/hc/abc-123"), ("POST", "/hc-api/api/v3/checks/abc-123/pause")])

    def test_on_battery_a_failure_is_still_an_alarm(self):
        stan.run(self.config(), uptime=lambda: 60, checks=lambda c: ["kompan: timeout"], battery=lambda: True)
        self.assertEqual([(m, p) for m, p, _, _ in Fake.received], [("POST", "/hc/abc-123/fail")])

    def test_on_battery_from_the_power_supplies(self):
        with tempfile.TemporaryDirectory() as d:
            power = Path(d)
            self.assertFalse(stan.on_battery(power))  # a desktop: no battery
            for name, kind in (("AC", "Mains"), ("BAT0", "Battery"), ("ucsi", "USB")):
                (power / name).mkdir()
                (power / name / "type").write_text(kind + "\n")
            (power / "BAT0" / "status").write_text("Discharging\n")
            self.assertTrue(stan.on_battery(power))
            (power / "BAT1").mkdir()  # a second battery resting while the first one works
            (power / "BAT1" / "type").write_text("Battery\n")
            (power / "BAT1" / "status").write_text("Full\n")
            self.assertTrue(stan.on_battery(power))
            (power / "BAT1" / "status").write_text("Charging\n")
            self.assertFalse(stan.on_battery(power))
            for f in ("type", "status"):
                (power / "BAT1" / f).unlink()
            (power / "BAT1").rmdir()
            for status in ("Charging", "Full", "Not charging", "Unknown"):  # a charger in (AC or USB-C)
                (power / "BAT0" / "status").write_text(status + "\n")
                self.assertFalse(stan.on_battery(power), status)
            (power / "BAT0" / "status").write_text("Discharging\n")
            (power / "ucsi" / "online").write_text("1\n")  # a weak USB-C charger: still discharging
            self.assertFalse(stan.on_battery(power))
            (power / "ucsi" / "online").write_text("0\n")
            (power / "AC" / "online").write_text("0\n")
            self.assertTrue(stan.on_battery(power))
            (power / "BAT0" / "status").unlink()
            self.assertFalse(stan.on_battery(power))  # cannot be read
            self.assertFalse(stan.on_battery(power / "nie-ma"))
        with tempfile.TemporaryDirectory() as d:  # a desktop with a wireless mouse
            mouse = Path(d) / "hidpp_battery_0"
            mouse.mkdir()
            (mouse / "type").write_text("Battery\n")
            (mouse / "scope").write_text("Device\n")
            (mouse / "status").write_text("Discharging\n")
            self.assertFalse(stan.on_battery(Path(d)))
            usb = Path(d) / "ucsi-source-psy-USBC000"  # a USB-C charger port marked as a device's
            usb.mkdir()
            for f, v in (("type", "USB"), ("scope", "Device"), ("online", "2")):
                (usb / f).write_text(v + "\n")
            laptop = Path(d) / "BAT0"
            laptop.mkdir()
            (laptop / "type").write_text("Battery\n")
            (laptop / "status").write_text("Discharging\n")
            self.assertFalse(stan.on_battery(Path(d)))

    def test_no_answer_from_healthchecks(self):
        config = self.config(ping_url="http://127.0.0.1:1/x")
        with mock.patch.object(stan.time, "sleep"):
            self.assertEqual(stan.run(config, uptime=lambda: 60, checks=lambda c: []), 1)

    def test_config(self):
        folder = Path(tempfile.mkdtemp())
        path = folder / "stan.conf"
        path.write_text("[healthchecks]\nping_url = https://hc-ping.com/abc/\napi_key = k\n\n"
                        "[checks]\nmin_free_gb = 5\nap_process =\n", encoding="utf-8")
        config = stan.load(path)
        self.assertEqual((config["ping_url"], config["api_url"], config["min_free_gb"], config["ap_process"]),
                         ("https://hc-ping.com/abc", "https://healthchecks.io", 5.0, ""))
        self.assertEqual(config["services"], stan.SERVICES)
        path.write_text("[healthchecks]\nping_url = https://hc-ping.com/abc\n[services]\n"
                        "iot = http://127.0.0.1:8765/\n", encoding="utf-8")
        self.assertEqual(stan.load(path)["services"], {"iot": "http://127.0.0.1:8765/"})
        for text in ("[healthchecks]\nping_url = http://x\n", "nie ini", "[checks]\nmin_free_gb = x\n"):
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(stan.ConfigError):
                stan.load(path)
        with self.assertRaises(stan.ConfigError):
            stan.load(folder / "brak.conf")

    def test_main_without_config(self):
        self.assertEqual(stan.main(["--config", "/nonexistent/stan.conf"]), 2)


if __name__ == "__main__":
    unittest.main()
