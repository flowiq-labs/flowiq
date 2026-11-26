from __future__ import annotations

import ast
import os
import pathlib
import socket
import tempfile
import time
import unittest
from email.utils import formatdate
from unittest import mock

import flowiq
from flowiq import FlowIQ, errors
from flowiq.client import _backoff, _retry_after

from .fake import KEY, Fake


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = Fake()
        self.addCleanup(self.fake.close)
        self.slept: list = []
        self.fq = self.client()

    def client(self, **kw):
        kw.setdefault("api_key", KEY)
        return FlowIQ(base_url=self.fake.url, sleep=self.slept.append, **kw)


class Setup(Base):
    def test_key_from_the_environment(self):
        with mock.patch.dict(os.environ, {"FLOWIQ_API_KEY": KEY}):
            fq = FlowIQ(base_url=self.fake.url)
        self.assertEqual(fq.account()["plan"], "basic")

    def test_no_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(errors.ConfigError, "FLOWIQ_API_KEY"):
                FlowIQ()

    def test_a_bad_key_is_not_repeated(self):
        for bad in ("sk_live_se cret", "sk_live_secret\r\nX-Evil: 1", "sk_live_s\u00e9cret"):
            with self.assertRaises(errors.ConfigError) as c:
                FlowIQ(api_key=bad)
            self.assertNotIn("sk_live", str(c.exception))

    def test_the_key_is_not_shown(self):
        self.assertNotIn(KEY, repr(self.fq))
        with self.assertRaises(errors.Unauthorized) as c:
            self.client(api_key="wrong-key-123").account()
        self.assertNotIn("wrong-key-123", str(c.exception) + repr(c.exception))

    def test_the_key_only_goes_to_https_or_this_machine(self):
        for bad in ("http://flowiq-labs.com", "ftp://flowiq-labs.com", "flowiq-labs.com", "https://u:p@flowiq-labs.com",
                    "https://flowiq-labs.com/?x=1"):
            with self.assertRaises(errors.ConfigError, msg=bad):
                FlowIQ(api_key=KEY, base_url=bad)
        self.assertEqual(FlowIQ(api_key=KEY, base_url="https://flowiq-labs.com/").base_url, "https://flowiq-labs.com")

    def test_a_redirect_is_not_followed(self):
        other = Fake()
        self.addCleanup(other.close)
        self.fake.script = [(302, {"Location": other.url + "/api/v1/account"}, "moved")]
        with self.assertRaisesRegex(errors.APIError, "redirected"):
            self.fq.account()
        self.assertEqual(other.requests, [])

    def test_headers(self):
        self.client(user_agent="mytool/1").search_page("port:22", limit=1)
        _, _, h, body = self.fake.requests[0]
        self.assertEqual(h["x-api-key"], KEY)
        self.assertTrue(h["user-agent"].startswith("mytool/1 flowiq-python/" + flowiq.__version__))
        self.assertIn("https://flowiq-labs.com", h["user-agent"])
        self.assertEqual(body, {"q": "port:22", "limit": 1})
        self.assertNotIn(KEY, self.fake.requests[0][1])

    def test_everything_parses_as_python_3_9(self):
        root = pathlib.Path(flowiq.__file__).parent
        files = list(root.glob("*.py"))
        self.assertGreater(len(files), 6)
        for f in files:
            source = f.read_text(encoding="utf-8")
            ast.parse(source, feature_version=(3, 9))
            # An invisible character in a source file is one nobody reviews.
            self.assertTrue(source.isascii(), f.name)


class Search(Base):
    def test_iterates_over_pages(self):
        r = self.fq.search("*", limit=None, page_size=10)
        self.assertEqual([s["port"] for s in r], [1000 + i for i in range(25)])
        self.assertEqual([b["limit"] for _, _, _, b in self.fake.requests], [10, 10, 10])
        self.assertEqual([b.get("after") for _, _, _, b in self.fake.requests], [None, [10], [20]])
        self.assertEqual((r.total_found, r.fetched, r.next_after), (25, 25, None))

    def test_never_asks_for_more_than_the_limit(self):
        r = self.fq.search("*", limit=12, page_size=10)
        self.assertEqual(len(list(r)), 12)
        self.assertEqual([b["limit"] for _, _, _, b in self.fake.requests], [10, 2])
        self.assertEqual(r.next_after, [12])
        rest = self.fq.search("*", limit=None, after=r.next_after)
        self.assertEqual([s["port"] for s in rest], [1000 + i for i in range(12, 25)])

    def test_is_lazy(self):
        self.fq.search("*", limit=None)
        self.assertEqual(self.fake.requests, [])

    def test_limit_zero_asks_nothing(self):
        self.assertEqual(list(self.fq.search("*", limit=0)), [])
        self.assertEqual(self.fake.requests, [])

    def test_fields_and_exclude(self):
        rows = list(self.fq.search("port:22", limit=2, fields=["ip", "port"], exclude="asn:1"))
        self.assertEqual(rows[0], {"ip": "203.0.113.0", "port": 1000})
        body = self.fake.requests[0][3]
        self.assertEqual((body["fields"], body["exclude"]), (["ip", "port"], "asn:1"))

    def test_notes_before_the_first_record(self):
        self.fake.notes = [{"term": "contry:BR", "message": "Not a field.", "try": "country:BR"}]
        r = self.fq.search("contry:BR").first_page()
        self.assertEqual(r.notes[0]["try"], "country:BR")
        self.assertEqual(len(list(r)), 25)
        self.assertEqual(len(self.fake.requests), 1)

    def test_a_cursor_that_does_not_move_stops(self):
        self.fake.stuck_cursor = True
        with self.assertRaisesRegex(errors.FlowIQError, "cursor"):
            list(self.fq.search("*", limit=None, page_size=10, after=[0]))
        self.assertLessEqual(len(self.fake.requests), 2)

    def test_limits_are_refused_here_and_cost_nothing(self):
        for call in (
            lambda: self.fq.search_page("*", limit=0),
            lambda: self.fq.search_page("*", limit=flowiq.MAX_SEARCH_ROWS + 1),
            lambda: self.fq.search("*", page_size=10001),
            lambda: self.fq.search("*", limit=-1),
            lambda: self.fq.breakdown("asn", limit=1001),
            lambda: self.fq.domain_page("example.com", limit=10001),
            lambda: self.fq.domain_page(" "),
            lambda: self.fq.export_start("*", limit=1000001),
            lambda: self.fq.export_start("*", format="xml"),
            lambda: self.fq.host("not an address"),
        ):
            with self.assertRaises(ValueError):
                call()
        with self.assertRaises(TypeError):
            self.fq.search_page("*", fields="ip")
        self.assertEqual(self.fake.requests, [])


class Others(Base):
    def test_count(self):
        self.assertEqual(self.fq.count("a b&c", exclude="x")["hosts"], 12)
        self.assertEqual(self.fake.requests[0][1], "/api/v1/count?q=a+b%26c&exclude=x")

    def test_host(self):
        self.assertEqual(self.fq.host("203.0.113.5")["services"][0]["port"], 443)
        self.assertNotIn("banner", self.fq.host(" 203.0.113.5 ", content=False)["services"][0])
        self.assertFalse(self.fq.host("203.0.113.250")["found"])
        self.fq.host("2001:DB8::1")
        self.assertEqual(self.fake.requests[-1][1], "/api/v1/host/2001:db8::1")

    def test_domain(self):
        d = self.fq.domain("example.com", limit=None, page_size=10, contains="n", resolved=True)
        self.assertEqual(len(list(d)), 25)
        self.assertEqual((d.total or {})["names"], 25)
        self.assertEqual(len(self.fake.requests), 3)
        self.assertIn("resolved=1", self.fake.requests[0][1])
        self.assertIn("after=n009.example.com", self.fake.requests[1][1])
        self.assertEqual(len(list(self.fq.domain("example.com", limit=3))), 3)

    def test_a_pasted_name_stays_one_path_segment(self):
        self.fq.domain_page("https://example.com/a?b")
        self.assertEqual(self.fake.requests[0][1].split("?")[0], "/api/v1/domain/https:%2F%2Fexample.com%2Fa%3Fb")

    def test_breakdown_fields_account(self):
        self.assertEqual(self.fq.breakdown("asn", "port:22", limit=1)["buckets"][0]["key"], "AS64500")
        self.assertEqual(self.fq.fields()[0]["field"], "asn")
        self.assertEqual(self.fq.account()["credits_remaining"], 482113)


class Failures(Base):
    def test_429_waits_as_told(self):
        self.fake.script = [(429, {"Retry-After": "5"}, {"error": "wait"})] * 2
        self.assertEqual(self.fq.count("*")["total_found"], 25)
        self.assertEqual(self.slept, [5.0, 5.0])

    def test_503_without_a_time_backs_off(self):
        self.fake.script = [(503, {}, {"error": "busy"})] * 3
        self.fq.count("*")
        self.assertEqual(len(self.slept), 3)
        self.assertTrue(0.7 <= self.slept[0] <= 1.3 and 1.4 <= self.slept[1] <= 2.6 and 2.9 <= self.slept[2] <= 5.1, self.slept)

    def test_gives_up_with_the_servers_words(self):
        self.fake.script = [(429, {"Retry-After": "1"}, {"error": "Too many queued requests."})] * 9
        with self.assertRaises(errors.RateLimited) as c:
            self.fq.count("*")
        self.assertEqual((c.exception.message, c.exception.status, c.exception.retry_after), ("Too many queued requests.", 429, 1.0))
        self.assertEqual(len(self.fake.requests), 5)
        self.fake.script = [(503, {}, {"error": "busy"})] * 9
        with self.assertRaises(errors.ServiceUnavailable):
            self.client(retries=0).count("*")

    def test_a_wait_of_hours_is_the_callers(self):
        self.fake.script = [(429, {"Retry-After": "7200"}, {"error": "later"})]
        with self.assertRaises(errors.RateLimited):
            self.fq.count("*")
        self.assertEqual(self.slept, [])

    def test_each_status_is_its_own_error(self):
        for status, cls in ((400, errors.BadRequest), (401, errors.Unauthorized), (403, errors.Forbidden),
                            (404, errors.NotFound), (410, errors.Gone), (500, errors.ServerError), (418, errors.APIError)):
            self.fake.script = [(status, {}, {"error": "because"})]
            with self.assertRaises(cls) as c:
                self.fq.count("*")
            self.assertEqual(type(c.exception), cls)
            self.assertIn("because", str(c.exception))
        self.assertEqual(self.slept, [])

    def test_refused(self):
        self.fake.script = [(400, {}, {"error": "narrow it", "refused": "too_broad"})]
        with self.assertRaises(errors.BadRequest) as c:
            self.fq.breakdown("asn")
        self.assertEqual(c.exception.refused, "too_broad")

    def test_an_html_page_from_something_in_between(self):
        self.fake.script = [(524, {}, "<html>timeout</html>")]
        with self.assertRaisesRegex(errors.ServerError, "524"):
            self.fq.count("*")

    def test_half_an_answer_is_not_asked_for_again(self):
        self.fake.cut_json = True
        with self.assertRaisesRegex(errors.IncompleteResponse, "charged"):
            self.fq.search_page("*")
        self.assertEqual(len(self.fake.requests), 1)

    def test_nobody_there(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        fq = FlowIQ(api_key=KEY, base_url="http://127.0.0.1:%d" % port, sleep=self.slept.append, retries=1)
        with self.assertRaises(errors.ConnectionFailed):
            fq.search_page("*")
        self.assertEqual(len(self.slept), 1)  # it never arrived, so it was safe to try again

    def test_a_connection_lost_while_waiting(self):
        # Accepts and hangs up: the server may have run it.
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(8)
        self.addCleanup(s.close)
        import threading

        seen = []

        def serve():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                seen.append(c.recv(65536))
                c.close()

        threading.Thread(target=serve, daemon=True).start()
        fq = FlowIQ(api_key=KEY, base_url="http://127.0.0.1:%d" % s.getsockname()[1], sleep=self.slept.append, retries=2)
        with self.assertRaises(errors.ConnectionFailed):
            fq.search_page("*")
        self.assertEqual((len(seen), self.slept), (1, []))
        with self.assertRaises(errors.ConnectionFailed):
            fq.account()  # free, so it is asked again
        self.assertEqual(len(self.slept), 2)

    def test_retry_after_forms(self):
        self.assertEqual(_retry_after("12"), 12.0)
        self.assertIsNone(_retry_after(None))
        self.assertIsNone(_retry_after("soon"))
        when = _retry_after(formatdate(time.time() + 60, usegmt=True))
        self.assertTrue(55 <= when <= 61, when)
        self.assertLessEqual(_backoff(50), 37.5)


class Export(Base):
    def setUp(self) -> None:
        super().setUp()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "out.ndjson")

    def left(self):
        return sorted(os.listdir(os.path.dirname(self.path)))

    def read(self):
        with open(self.path, "rb") as f:
            return f.read()

    def test_start_wait_download(self):
        self.fake.polls = 3
        seen = []
        got = self.fq.export("port:22", self.path, limit=5000, fields=["ip"], on_status=lambda s: seen.append(s["status"]))
        self.assertEqual(got, self.path)
        self.assertEqual(self.read(), self.fake.file)
        self.assertEqual(self.left(), ["out.ndjson"])
        self.assertEqual(seen, ["processing"] * 4 + ["completed"])
        self.assertEqual(self.fake.requests[0][3], {"q": "port:22", "limit": 5000, "format": "ndjson", "fields": ["ip"]})
        self.assertEqual(self.slept, [2.0, 3.0, 4.5])

    def test_nothing_is_charged_for_a_path_that_cannot_be_written(self):
        with open(self.path, "w") as f:
            f.write("mine")
        with self.assertRaises(FileExistsError):
            self.fq.export("*", self.path)
        with self.assertRaises(FileNotFoundError):
            self.fq.export("*", os.path.join(self.path + "-no-such-dir", "x"))
        self.assertEqual(self.fake.requests, [])
        self.fq.export("*", self.path, overwrite=True)
        self.assertEqual(self.read(), self.fake.file)

    def test_a_cut_download_continues(self):
        self.fake.cut_download = [1000, 2500]
        self.fq.export_download(7, self.path)
        self.assertEqual(self.read(), self.fake.file)
        ranges = [h.get("range") for _, p, h, _ in self.fake.requests]
        self.assertEqual(ranges, [None, "bytes=1000-", "bytes=3500-"])
        self.assertEqual(self.fake.requests[1][2]["if-range"], self.fake.last_modified)

    def test_a_download_that_never_moves_gives_up(self):
        self.fake.cut_download = [0] * 50
        with self.assertRaises(errors.IncompleteResponse):
            self.fq.export_download(7, self.path)
        self.assertEqual(len(self.fake.requests), 5)
        self.assertFalse(os.path.exists(self.path))

    def test_a_partial_file_is_continued_by_a_later_run(self):
        self.fake.cut_download = [4000, 0]
        with self.assertRaises(errors.IncompleteResponse):
            self.client(retries=0).export_download(7, self.path)
        self.assertEqual(self.left(), ["out.ndjson.part", "out.ndjson.part.json"])
        self.client().export_download(7, self.path)
        self.assertEqual(self.read(), self.fake.file)
        self.assertEqual(self.fake.requests[-1][2]["range"], "bytes=4000-")
        self.assertEqual(self.left(), ["out.ndjson"])

    def _leave_part(self):
        self.fake.cut_download = [4000, 0]
        with self.assertRaises(errors.IncompleteResponse):
            self.client(retries=0).export_download(7, self.path)

    def test_a_file_rebuilt_since_is_taken_whole(self):
        self._leave_part()
        self.fake.file = b"other bytes\n" * 3000
        self.fake.last_modified = "Thu, 26 Nov 2026 07:00:00 GMT"
        self.fq.export_download(7, self.path)
        self.assertEqual(self.read(), self.fake.file)

    def test_a_partial_file_of_another_export_is_not_continued(self):
        self._leave_part()
        note = self.path + ".part.json"
        with open(note) as f:
            text = f.read()
        with open(note, "w") as f:
            f.write(text.replace("7", "8", 1))
        self.fq.export_download(7, self.path)
        self.assertNotIn("range", self.fake.requests[-1][2])
        self.assertEqual(self.read(), self.fake.file)

    def test_a_partial_file_longer_than_the_export_starts_over(self):
        self._leave_part()
        with open(self.path + ".part", "ab") as f:
            f.write(b"x" * len(self.fake.file))
        self.fq.export_download(7, self.path)
        self.assertEqual(self.read(), self.fake.file)

    def test_a_server_without_range_starts_over(self):
        self.fake.cut_download = [4000, 0]
        self.fake.ignore_range = True
        self.fq.export_download(7, self.path)
        self.assertEqual(self.read(), self.fake.file)

    def test_not_ready_gone_and_unknown(self):
        self.fake.script = [(409, {"Retry-After": "5"}, {"error": "still being written", "status": "processing"})]
        with self.assertRaises(errors.NotReady):
            self.fq.export_download(7, self.path)
        self.fake.script = [(410, {}, {"error": "expired", "status": "expired"})]
        with self.assertRaises(errors.Gone):
            self.fq.export_download(7, self.path)
        with self.assertRaises(errors.NotFound):
            self.fq.export_status(8)

    def test_the_file_withheld_for_a_moment(self):
        self.fake.script = [(503, {"Retry-After": "30"}, {"error": "cannot be served right now", "status": "completed"})]
        self.fq.export_download(7, self.path)
        self.assertEqual(self.slept, [30.0])

    def test_failed_and_expired_exports(self):
        for end in ("failed", "expired"):
            self.fake.end = end
            with self.assertRaises(errors.ExportFailed) as c:
                self.fq.export_wait(7)
            self.assertEqual(c.exception.status, end)

    def test_wait_gives_up(self):
        self.fake.polls = 100
        with self.assertRaises(errors.NotReady):
            self.fq.export_wait(7, timeout=10)

    def test_progress(self):
        seen = []
        self.fq.export_download(7, self.path, on_bytes=lambda a, b: seen.append((a, b)))
        self.assertEqual(seen[-1], (len(self.fake.file), len(self.fake.file)))


if __name__ == "__main__":
    unittest.main()
