"""The client, the types and the fake server against the published API description.

The description is held to the Go code by its own tests, so this is the other half: nothing
here is a third statement of what the API does.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile
import typing
import unittest
from typing import Any, Dict, List

import flowiq
from flowiq import FlowIQ, client, types

from .fake import KEY, Fake, service

# In the flowiq repo the description lives with the handlers; in the public copy of the clients it
# is a file beside them, named by FLOWIQ_OPENAPI (marketing/distribution/export_clients.py).
SPEC = pathlib.Path(
    os.environ.get("FLOWIQ_OPENAPI") or pathlib.Path(__file__).resolve().parents[3] / "internal" / "web" / "search" / "openapi.json"
)


def load() -> Dict[str, Any]:
    # Not a skip when it is missing: a check that skips is a check nobody has.
    with open(SPEC, encoding="utf-8") as f:
        return json.load(f)


_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None), "number": (int, float)}


def problems(spec: Dict[str, Any], schema: Dict[str, Any], value: Any, path: str = "$") -> List[str]:
    """What is wrong with value by schema: enough of JSON Schema for this document."""
    if "$ref" in schema:
        target: Any = spec
        for part in schema["$ref"][2:].split("/"):
            target = target[part]
        return problems(spec, target, value, path)
    if "anyOf" in schema:
        tries = [problems(spec, s, value, path) for s in schema["anyOf"]]
        return [] if any(not t for t in tries) else tries[0]
    out: List[str] = []
    want = schema.get("type")
    if want:
        allowed = [want] if isinstance(want, str) else want
        ok = any(isinstance(value, _TYPES[t]) and not (t == "integer" and isinstance(value, bool)) for t in allowed)
        if not ok:
            return ["%s is %r, want %s" % (path, value, allowed)]
    if "enum" in schema and value not in schema["enum"]:
        out.append("%s is %r, want one of %s" % (path, value, schema["enum"]))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        out += ["%s has no %s" % (path, k) for k in schema.get("required", []) if k not in value]
        more = schema.get("additionalProperties")
        for k, v in value.items():
            if k in props:
                out += problems(spec, props[k], v, path + "." + k)
            elif isinstance(more, dict):
                out += problems(spec, more, v, path + "." + k)
            elif props:
                out.append("%s.%s is not described" % (path, k))
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            out += problems(spec, schema["items"], v, "%s[%d]" % (path, i))
        if len(value) > schema.get("maxItems", len(value)):
            out.append("%s holds %d" % (path, len(value)))
    return out


class TheSpec(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = load()
        self.fake = Fake()
        self.addCleanup(self.fake.close)
        self.fq = FlowIQ(api_key=KEY, base_url=self.fake.url, sleep=lambda s: None)

    def test_limits(self):
        limits = self.spec["x-flowiq-limits"]
        self.assertEqual(flowiq.MAX_SEARCH_ROWS, limits["search_max_rows"])
        self.assertEqual(client.BUFFERED_ROWS, limits["search_buffered_max_rows"])
        self.assertEqual(flowiq.MAX_BREAKDOWN_BUCKETS, limits["breakdown_max_buckets"])
        self.assertEqual(flowiq.MAX_DOMAIN_NAMES, limits["domain_max_names"])
        self.assertEqual(flowiq.MAX_EXPORT_ROWS, limits["export_max_rows"])
        formats = self.spec["components"]["schemas"]["ExportRequest"]["properties"]["format"]["enum"]
        self.assertEqual(sorted(client.EXPORT_FORMATS + ("jsonl",)), sorted(formats))
        self.assertEqual(self.spec["servers"][0]["url"], flowiq.DEFAULT_BASE_URL)

    def test_every_operation_has_a_method_and_every_call_an_operation(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        fq = self.fq
        list(fq.search("*", fields=["ip"], exclude="port:1", limit=None, page_size=10))
        fq.search_page("*", page=2)
        fq.count("*", exclude="port:1")
        fq.breakdown("asn", "*")
        fq.fields()
        fq.host("203.0.113.5", content=False)
        list(fq.domain("example.com", limit=None, page_size=10, contains="n", resolved=True))
        fq.account()
        fq.export("*", os.path.join(d.name, "x"), fields=["ip"], exclude="port:1")

        called = set()
        for method, path, headers, body in self.fake.requests:
            plain, _, query = path.partition("?")
            for template, item in self.spec["paths"].items():
                if re.fullmatch(re.sub(r"\{[a-z]+\}", "[^/]+", template), plain):
                    break
            else:
                self.fail("%s is not in the description" % plain)
            op = item.get(method.lower())
            self.assertIsNotNone(op, "%s %s" % (method, template))
            called.add((method, template))
            # What it sent is what the operation reads.
            known = set()
            for p in op.get("parameters", []):
                if "$ref" in p:
                    p = self.spec["components"]["parameters"][p["$ref"].rsplit("/", 1)[1]]
                known.add(p["name"])
            for name in re.findall(r"(?:^|&)([a-z_]+)=", query):
                self.assertIn(name, known, "%s %s" % (method, template))
            if body:
                schema = op["requestBody"]["content"]["application/json"]["schema"]
                self.assertEqual(problems(self.spec, schema, body), [])
        # GET search and GET breakdown are the same calls with the parameters in the URL.
        described = {
            (m.upper(), p) for p, item in self.spec["paths"].items() for m in item
        } - {("GET", "/api/v1/search"), ("GET", "/api/v1/breakdown")}
        self.assertEqual(called, described)

    def test_the_fake_answers_as_described(self):
        s = self.spec
        for method, path, body, status in (
            ("post", "/api/v1/search", {"q": "*"}, "200"),
            ("post", "/api/v1/search", {"q": "*", "fields": ["ip"]}, "200"),
            ("get", "/api/v1/count", {}, "200"),
            ("post", "/api/v1/breakdown", {"field": "asn"}, "200"),
            ("get", "/api/v1/breakdown/fields", {}, "200"),
            ("get", "/api/v1/host/203.0.113.5", {}, "200"),
            ("get", "/api/v1/host/203.0.113.250", {}, "200"),
            ("get", "/api/v1/domain/example.com", {}, "200"),
            ("get", "/api/v1/account", {}, "200"),
            ("post", "/api/v1/export", {"q": "*", "limit": 10, "format": "csv"}, "202"),
            ("get", "/api/v1/export/7", {}, "200"),
        ):
            template = next(t for t in s["paths"] if re.fullmatch(re.sub(r"\{[a-z]+\}", "[^/]+", t), path))
            resp = s["paths"][template][method]["responses"][status]
            if "$ref" in resp:
                resp = s["components"]["responses"][resp["$ref"].rsplit("/", 1)[1]]
            schema = resp["content"]["application/json"]["schema"]
            code, answer = self.fake.answer(method.upper(), path, {}, body)
            self.assertEqual(str(code), status)
            self.assertEqual(problems(s, schema, answer), [], path)
        # And a full record is a full record, not the subset that accepts anything.
        self.assertEqual(problems(s, {"$ref": "#/components/schemas/Service"}, service(1)), [])

    def test_the_checker_can_fail(self):
        ref = {"$ref": "#/components/schemas/Service"}
        short = {k: v for k, v in service(1).items() if k != "port"}
        self.assertEqual(problems(self.spec, ref, short), ["$ has no port"])
        self.assertTrue(problems(self.spec, ref, dict(service(1), port="80")))
        self.assertTrue(problems(self.spec, ref, dict(service(1), transport="sctp")))
        self.assertTrue(problems(self.spec, ref, dict(service(1), rdns="")))

    def test_the_types_are_the_schemas(self):
        pairs = {
            "Service": types.Service, "SearchResponse": types.SearchPage, "CountResponse": types.Count,
            "BreakdownResponse": types.Breakdown, "Bucket": types.Bucket, "BreakdownField": types.BreakdownField,
            "HostResponse": types.Host, "HostService": types.HostService, "Certificate": types.Certificate,
            "Liveness": types.Liveness, "SSH": types.SSH, "HostName": types.HostName, "DeviceTag": types.DeviceTag,
            "HostChange": types.HostChange, "FieldChange": types.FieldChange, "DomainResponse": types.DomainPage,
            "DomainTotal": types.DomainTotal, "DomainName": types.DomainName, "AccountResponse": types.Account,
            "ExportStarted": types.ExportStarted, "ExportStatus": types.ExportStatus, "Note": types.Note,
        }
        for name, t in pairs.items():
            props = self.spec["components"]["schemas"][name]["properties"]
            self.assertEqual(set(typing.get_type_hints(t)), set(props), name)
        # Every other object in the document is a request, an error, or a wrapper.
        rest = set(self.spec["components"]["schemas"]) - set(pairs)
        self.assertEqual(rest, {
            "Error", "ExportError", "Timestamp", "ServiceSubset", "SearchRequest", "BreakdownRequest",
            "ExportRequest", "ExportState", "BreakdownFieldsResponse",
        })


if __name__ == "__main__":
    unittest.main()
