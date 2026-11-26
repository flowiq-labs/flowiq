from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from flowiq import cli, text

from .fake import KEY, Fake


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class CLI(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = Fake()
        self.addCleanup(self.fake.close)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name

    def run_cli(self, *argv, tty=False, key=KEY):
        out, err = (Terminal() if tty else io.StringIO()), io.StringIO()
        env = {"FLOWIQ_API_KEY": key} if key else {}
        with mock.patch.dict(os.environ, env, clear=not key), mock.patch("sys.stdout", out), mock.patch(
            "sys.stderr", err
        ), mock.patch("time.sleep"):
            try:
                code = cli.main(["--base-url", self.fake.url, *argv])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv, **kw):
        code, out, err = self.run_cli(*argv, **kw)
        self.assertEqual(code, 0, err)
        return out, err

    # -- the key -------------------------------------------------------------------------

    def test_there_is_no_way_to_pass_a_key(self):
        for argv in (["--api-key", "x", "account"], ["account", "--key", "x"], ["account", "--token=x"]):
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 2, argv)

    def test_no_key(self):
        code, _, err = self.run_cli("account", key="")
        self.assertEqual(code, 1)
        self.assertIn("FLOWIQ_API_KEY", err)

    def test_an_error_is_the_servers_sentence(self):
        self.fake.script = [(403, {}, {"error": "Access expired."})]
        code, out, err = self.run_cli("account")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("Access expired.", err)
        self.assertNotIn(KEY, err)

    # -- output --------------------------------------------------------------------------

    def test_json_is_one_array(self):
        out, _ = self.ok("search", "*", "--limit", "12")
        rows = json.loads(out)
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]["server"], "nginx")

    def test_json_of_nothing(self):
        self.fake.rows = []
        self.assertEqual(json.loads(self.ok("search", "x")[0]), [])
        self.assertEqual(self.ok("search", "x", "-o", "csv")[0], "")
        self.assertEqual(self.ok("search", "x", "-o", "table")[0], "")

    def test_ndjson(self):
        out, _ = self.ok("search", "*", "-o", "ndjson")
        self.assertEqual([json.loads(x)["port"] for x in out.splitlines()], [1000 + i for i in range(25)])

    def test_csv(self):
        self.fake.rows[0]["title"] = '=HYPERLINK("x"),"y"\nz'
        self.fake.rows[0]["tags"] = ["honeypot", "ics"]
        out, _ = self.ok("search", "*", "--limit", "2", "-o", "csv", "--fields", "ip,title,tags")
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0], ["ip", "title", "tags"])
        self.assertEqual(rows[1], ["203.0.113.0", '\'=HYPERLINK("x"),"y"\nz', "honeypot ics"])

    def test_table_is_the_default_on_a_terminal_and_asks_for_its_columns_only(self):
        out, err = self.ok("search", "*", tty=True)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("IP "), lines[0])
        self.assertEqual(len(lines), 26)
        self.assertEqual(self.fake.requests[0][3]["fields"], list(cli.SEARCH_COLUMNS))
        self.assertIn("25 of 25", err)

    def test_a_title_cannot_drive_the_terminal(self):
        evil = "\x1b]0;pwned\x07\x1b[2Ja\u202eb\x9b31m\r\nnext"
        self.fake.rows[0]["title"] = evil
        for output in ("table", "json", "ndjson", "csv"):
            out, _ = self.ok("search", "*", "--limit", "1", "-o", output, tty=True)
            for bad in "\x1b\x07\x9b\u202e\r":
                self.assertNotIn(bad, out, output)
        # And JSON still says exactly what the service said.
        out, _ = self.ok("search", "*", "--limit", "1", "-o", "json", tty=True)
        self.assertEqual(json.loads(out)[0]["title"], evil)

    def test_a_server_message_cannot_either(self):
        self.fake.script = [(400, {}, {"error": "bad \x1b[31mquery"})]
        _, _, err = self.run_cli("count", "x")
        self.assertNotIn("\x1b", err)

    def test_dumps(self):
        for v in ("\u00e9", "\x9b", "\u202e", "\ud800", "\U000e0041", "\U0001f600", "a\u2028b", "\x7f"):
            shown = text.dumps(v)
            self.assertEqual(json.loads(shown), v)
            shown.encode("utf-8")
        self.assertEqual(text.dumps("\u00e9"), '"\u00e9"')

    def test_notes_go_to_the_error_stream(self):
        self.fake.notes = [{"term": "contry:BR", "message": "Not a field.", "try": "country:BR"}]
        out, err = self.ok("search", "contry:BR")
        self.assertIn("Try: country:BR", err)
        json.loads(out)

    def test_a_refused_search_writes_nothing(self):
        self.fake.script = [(400, {}, {"error": "no"})]
        code, out, _ = self.run_cli("search", "x")
        self.assertEqual((code, out), (1, ""))
        self.fake.script = [(400, {}, {"error": "no"})]
        code, out, _ = self.run_cli("domain", "example.com")
        self.assertEqual((code, out), (1, ""))

    def test_a_search_that_stops_half_way_is_not_a_whole_answer(self):
        real = self.fake.answer

        def answer(method, path, q, body):
            return real(method, path, q, body) if not body.get("after") else (400, {"error": "gone"})

        with mock.patch.object(self.fake, "answer", answer):
            code, out, _ = self.run_cli("search", "*", "--page-size", "10")
        self.assertEqual(code, 1)
        with self.assertRaises(ValueError):
            json.loads(out)

    # -- the other commands --------------------------------------------------------------

    def test_count(self):
        self.assertEqual(json.loads(self.ok("count", "*")[0])["hosts"], 12)
        self.assertIn("total_found  25", self.ok("count", "*", tty=True)[0])

    def test_host(self):
        self.assertEqual(json.loads(self.ok("host", "203.0.113.5")[0])["service_count"], 1)
        out, err = self.ok("host", "203.0.113.5", "203.0.113.250", "-o", "table")
        self.assertIn("AS64500", out)
        self.assertIn("names: www.example.com", out)
        self.assertNotIn("\x1b", out)
        self.assertIn("203.0.113.250: nothing held", err)
        out, _ = self.ok("host", "203.0.113.5", "-o", "csv", "--no-content")
        self.assertIn("203.0.113.5,443,tcp,https", out)
        self.assertIn("content=0", self.fake.requests[-1][1])
        code, _, err = self.run_cli("host", "example.com")
        self.assertEqual(code, 1)

    def test_domain(self):
        self.assertEqual(len(json.loads(self.ok("domain", "example.com", "--limit", "5")[0])), 5)
        out, err = self.ok("domain", "example.com", "-o", "table", "--resolved")
        self.assertIn("n000.example.com", out)
        self.assertIn("25 of 25", err)

    def test_breakdown(self):
        self.assertEqual(json.loads(self.ok("breakdown", "asn")[0])["count"], 2)
        out, err = self.ok("breakdown", "asn", "port:22", "-o", "table")
        self.assertIn("60.0%", out)
        self.assertIn("of 25 services", err)
        self.assertEqual(self.fake.requests[-1][3], {"q": "port:22", "field": "asn", "limit": 20})
        self.assertEqual(self.ok("breakdown", "asn", "-o", "csv")[0].splitlines()[1], "AS64500,15,Example")

    def test_account_and_fields(self):
        self.assertIn("482,113", self.ok("account", tty=True)[0])
        self.assertEqual(json.loads(self.ok("fields")[0])[0]["field"], "asn")

    # -- what it costs -------------------------------------------------------------------

    def test_a_large_pull_is_described_and_not_run(self):
        code, out, err = self.run_cli("search", "*", "--limit", "5000")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("up to 5,000 services", err)
        self.assertIn("482,113 left", err)
        self.assertIn("--yes", err)
        self.assertEqual(self.fake.paths(), ["GET /api/v1/account"])  # which is free

    def test_yes_runs_it_and_still_says(self):
        out, err = self.ok("search", "*", "--limit", "5000", "--yes")
        self.assertEqual(len(json.loads(out)), 25)
        self.assertIn("up to 5,000 services", err)

    def test_the_threshold(self):
        with mock.patch.object(cli, "CONFIRM_ABOVE", 10):
            self.assertEqual(self.run_cli("search", "*", "--limit", "11")[0], 2)
            self.assertEqual(self.run_cli("search", "*", "--limit", "10")[0], 0)

    def test_all_is_counted_first(self):
        self.ok("search", "*", "--all")
        self.assertEqual(self.fake.paths()[0], "GET /api/v1/count")
        with mock.patch.object(cli, "CONFIRM_ABOVE", 10):
            self.fake.requests.clear()
            code, _, err = self.run_cli("search", "*", "--all")
        self.assertEqual(code, 2)
        self.assertIn("about 25 services", err)
        self.assertEqual(self.fake.paths(), ["GET /api/v1/count", "GET /api/v1/account"])

    def test_domain_all_and_export(self):
        with mock.patch.object(cli, "CONFIRM_ABOVE", 10):
            code, _, err = self.run_cli("domain", "example.com", "--all")
            self.assertEqual(code, 2)
            self.assertIn("up to 25 names", err)
            self.assertIn("limit=1", self.fake.requests[0][1])
            self.fake.requests.clear()
            code, _, err = self.run_cli("export", "*", "--limit", "50", "-O", os.path.join(self.dir, "x"))
            self.assertEqual(code, 2)
            self.assertEqual(self.fake.paths(), ["GET /api/v1/account"])

    def test_a_staff_key(self):
        real = self.fake.answer

        def answer(method, path, q, body):
            code, a = real(method, path, q, body)
            return code, dict(a, unlimited=True) if path.endswith("/account") else a

        with mock.patch.object(self.fake, "answer", answer):
            _, _, err = self.run_cli("search", "*", "--limit", "5000")
        self.assertIn("not charged", err)

    # -- export --------------------------------------------------------------------------

    def test_export(self):
        path = os.path.join(self.dir, "out.ndjson")
        self.fake.polls = 1
        _, err = self.ok("export", "port:22", "--limit", "500", "--fields", "ip", "-O", path)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), self.fake.file)
        self.assertIn("export 7: processing", err)  # the id, before anything can go wrong
        code, _, _ = self.run_cli("export", "port:22", "-O", path)
        self.assertEqual(code, 1)
        self.ok("export", "port:22", "-O", path, "--force")

    def test_export_resume(self):
        path = os.path.join(self.dir, "out.ndjson")
        self.ok("export", "--resume", "7", "-O", path)
        self.assertNotIn("POST /api/v1/export", self.fake.paths())
        self.assertEqual(self.run_cli("export", "-O", path)[0], 2)
        self.assertEqual(self.run_cli("export", "x", "--resume", "7", "-O", path)[0], 2)

    # -- as a program --------------------------------------------------------------------

    def test_as_a_program(self):
        env = dict(os.environ, FLOWIQ_API_KEY=KEY, FLOWIQ_BASE_URL=self.fake.url)
        root = os.path.dirname(os.path.dirname(os.path.abspath(cli.__file__)))
        self.fake.rows[0]["title"] = "\u65e5\u672c\u8a9e"
        r = subprocess.run([sys.executable, "-m", "flowiq", "search", "*", "--limit", "1"], env=env, cwd=root, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(b"\r", r.stdout)
        self.assertEqual(json.loads(r.stdout.decode("utf-8"))[0]["title"], "\u65e5\u672c\u8a9e")


if __name__ == "__main__":
    unittest.main()
