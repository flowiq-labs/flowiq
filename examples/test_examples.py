"""The examples, run against the fake FlowIQ of clients/python/tests/fake.py. No network.

    python -m unittest discover -s examples
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import pathlib
import sys
import unittest
from contextlib import redirect_stderr
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
CLIENT = ROOT / "clients" / "python"
if not CLIENT.exists():  # in the flowiq repo the examples live in marketing/distribution/public
    CLIENT = HERE.parents[3] / "clients" / "python"
sys.path.insert(0, str(CLIENT))
sys.path.insert(0, str(HERE))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


fake = _load("flowiq_fake", CLIENT / "tests" / "fake.py")

import how_many  # noqa: E402
import my_ranges  # noqa: E402
import names_under  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = fake.Fake()
        self.addCleanup(self.fake.close)
        env = mock.patch.dict(os.environ, {"FLOWIQ_API_KEY": fake.KEY, "FLOWIQ_BASE_URL": self.fake.url})
        env.start()
        self.addCleanup(env.stop)

    def run_main(self, module, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stderr(err):
            rc = module.main(argv, out=out)
        return rc, out.getvalue(), err.getvalue()


class MyRanges(Base):
    def test_query(self):
        self.assertEqual(my_ranges.query(["203.0.113.7/24", "198.51.100.1"], 30),
                         "ip:203.0.113.0/24,198.51.100.1/32 last_seen:30d")
        self.assertEqual(my_ranges.query(["203.0.113.0/24"], 0), "ip:203.0.113.0/24")

    def test_lists_as_csv(self):
        self.fake.rows[0]["title"] = "=HYPERLINK(1)"
        rc, out, err = self.run_main(my_ranges, ["203.0.113.0/24"])
        self.assertEqual(rc, 0, err)
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0], my_ranges.FIELDS)
        self.assertEqual(len(rows), 26)
        self.assertEqual(rows[1][6], "'=HYPERLINK(1)")
        self.assertIn("25 services match ip:203.0.113.0/24 last_seen:30d", err)

    def test_dry_run_costs_one_count(self):
        rc, out, _ = self.run_main(my_ranges, ["203.0.113.0/24", "--dry-run"])
        self.assertEqual((rc, out), (0, ""))
        self.assertEqual(self.fake.paths(), ["GET /api/v1/count"])

    def test_stops_above_the_credit_bound(self):
        rc, out, err = self.run_main(my_ranges, ["203.0.113.0/24", "--max-credits", "10"])
        self.assertEqual((rc, out), (3, ""))
        self.assertIn("more than --max-credits", err)
        self.assertEqual(self.fake.paths(), ["GET /api/v1/count"])

    def test_not_a_range(self):
        rc, _, err = self.run_main(my_ranges, ["not-a-range"])
        self.assertEqual(rc, 2)
        self.assertEqual(self.fake.requests, [])


class HowMany(Base):
    def test_count_and_breakdowns(self):
        rc, out, _ = self.run_main(how_many, ["protocol:http", "--by", "asn", "--by-body"])
        self.assertEqual(rc, 0)
        self.assertIn("25 services on 12 hosts match protocol:http", out)
        self.assertIn("by ASN:", out)
        self.assertIn("60.0 %  AS64500 (Example)", out)
        bodies = [r[3] for r in self.fake.requests if r[1].startswith("/api/v1/breakdown")]
        self.assertEqual([b["field"] for b in bodies], ["asn", "html_hash"])


class NamesUnder(Base):
    def test_names_as_csv(self):
        rc, out, err = self.run_main(names_under, ["example.com", "--max-credits", "10"])
        self.assertEqual(rc, 0)
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0], ["name", "first_seen", "sources"])
        self.assertEqual(len(rows), 11)
        self.assertIn("10 names under example.com, 10 credits (more exist", err)


class Config(unittest.TestCase):
    def test_desktop_config_is_json_without_a_key(self):
        c = json.loads((HERE / "claude_desktop_config.json").read_text(encoding="utf-8"))
        self.assertEqual(c["mcpServers"]["flowiq"]["command"], "flowiq-mcp")
        self.assertNotIn("sk_", c["mcpServers"]["flowiq"]["env"]["FLOWIQ_API_KEY"])


if __name__ == "__main__":
    unittest.main()
