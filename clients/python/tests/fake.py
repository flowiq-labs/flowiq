"""A small FlowIQ on a local port. It is held to the API description by test_spec.py, so a
test that passes here is a test of the shapes the real server sends."""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

KEY = "test-key-000"
LAST_MODIFIED = "Wed, 25 Nov 2026 07:00:00 GMT"


def service(i: int) -> Dict[str, Any]:
    return {
        "ip": "203.0.113.%d" % (i % 256), "port": 1000 + i, "transport": "tcp", "protocol": "http", "tls": 0,
        "server": "nginx", "title": "site %d" % i, "version": "1.24.0", "os": "", "redirect": "", "asn": "AS64500",
        "asn_type": "hosting", "org": "Example", "isp": "Example", "country": "BR", "countryCode": "BR", "region": "",
        "city": "", "html_hash": "1", "headers_hash": "2", "favicon_hash": "0", "cert_hash": "0", "probe": "http",
        "signature": "http-status", "tags": [], "first_seen": "2026-11-01 00:00:00", "last_seen": "2026-11-20 00:00:00",
        "banner": "HTTP/1.1 200 OK", "decoded": "HTTP/1.1 200 OK",
    }


class Fake:
    """The server's state: what it holds, what it was asked, and what it should do wrong."""

    def __init__(self) -> None:
        self.rows = [service(i) for i in range(25)]
        self.names = [
            {"name": "n%03d.example.com" % i, "first_seen": "2026-11-01 00:00:00", "sources": ["list"], "addresses": []}
            for i in range(25)
        ]
        self.requests: List[Tuple[str, str, Dict[str, str], Any]] = []
        # Answers given before the real ones: (status, headers, body). A body that is not a
        # string is sent as JSON.
        self.script: List[Tuple[int, Dict[str, str], Any]] = []
        self.cut_json = False  # end the next JSON answer in the middle
        self.cut_download: List[int] = []  # bytes to send of each of the next downloads
        self.file = b"".join(b'{"ip":"203.0.113.%d"}\n' % (i % 256) for i in range(5000))
        self.ignore_range = False
        self.last_modified = LAST_MODIFIED
        self.polls = 0  # status calls before the export is completed
        self.end = "completed"
        self.credits = 482113
        self.notes: List[Dict[str, str]] = []
        self.stuck_cursor = False

        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                fake._handle(self, "GET")

            def do_POST(self) -> None:
                fake._handle(self, "POST")

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.http.server_address[1]
        self._thread = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()
        self._thread.join(5)

    def paths(self) -> List[str]:
        return ["%s %s" % (m, p.split("?")[0]) for m, p, _, _ in self.requests]

    # -- answering -----------------------------------------------------------------------

    def _handle(self, h: BaseHTTPRequestHandler, method: str) -> None:
        size = int(h.headers.get("Content-Length") or 0)
        raw = h.rfile.read(size) if size else b""
        body = json.loads(raw) if raw else {}
        self.requests.append((method, h.path, {k.lower(): v for k, v in h.headers.items()}, body))
        if self.script:
            status, headers, answer = self.script.pop(0)
            self._send(h, status, answer, headers)
            return
        if h.headers.get("X-API-Key") != KEY:
            self._send(h, 401, {"error": "Invalid API Key."})
            return
        u = urllib.parse.urlsplit(h.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        if u.path.endswith("/download"):
            self._download(h)
            return
        status, answer = self.answer(method, u.path, q, body)
        self._send(h, status, answer)

    def _send(self, h: BaseHTTPRequestHandler, status: int, answer: Any, headers: Optional[Dict[str, str]] = None) -> None:
        data = answer.encode() if isinstance(answer, str) else json.dumps(answer).encode()
        sent = data
        if self.cut_json and status == 200:
            self.cut_json = False
            sent = data[: len(data) // 2]
        h.send_response(status)
        h.send_header("Content-Type", "text/html" if isinstance(answer, str) else "application/json")
        h.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            h.send_header(k, v)
        h.end_headers()
        h.wfile.write(sent)
        if len(sent) != len(data):
            h.close_connection = True

    def answer(self, method: str, path: str, q: Dict[str, str], body: Dict[str, Any]) -> Tuple[int, Any]:
        if path == "/api/v1/search":
            return 200, self._search(body if method == "POST" else q)
        if path == "/api/v1/count":
            return 200, {
                "success": True, "query": q.get("q", "*"), "total_found": len(self.rows), "hosts": 12, "honeypots": 1,
                "content_truncated": False, "content_total_lower_bound": False, "where_hosts": None,
                "where_truncated": False, "notes": self.notes,
            }
        if path == "/api/v1/breakdown":
            limit = int(body.get("limit", 100))
            buckets = [{"key": "AS64500", "count": 15, "name": "Example"}, {"key": "AS64501", "count": 10, "name": "Other"}]
            return 200, {
                "success": True, "query": body.get("q", "*"), "field": body["field"], "label": "ASN", "total": 25,
                "count": len(buckets[:limit]), "buckets": buckets[:limit], "content_truncated": False,
                "content_set_size": 0, "content_total": 0, "content_total_lower_bound": False, "content_negated": False,
            }
        if path == "/api/v1/breakdown/fields":
            return 200, {"success": True, "fields": [{"field": "asn", "label": "ASN"}, {"field": "port", "label": "Port"}]}
        if path.startswith("/api/v1/host/"):
            return 200, self._host(urllib.parse.unquote(path.rsplit("/", 1)[1]), q.get("content") != "0")
        if path.startswith("/api/v1/domain/"):
            return 200, self._domain(urllib.parse.unquote(path.rsplit("/", 1)[1]), q)
        if path == "/api/v1/account":
            return 200, {
                "success": True, "plan": "basic", "credits_used": 17887, "credits_total": 500000,
                "credits_remaining": self.credits, "searches_used": 3, "searches_total": 10000,
                "searches_remaining": 9997, "resets_at": "2026-12-01 00:00:00", "access_expires": "2027-01-01T00:00:00Z",
            }
        if path == "/api/v1/export":
            return 202, {
                "success": True, "id": 7, "status": "processing", "requested_rows": body["limit"], "format": body["format"],
                "status_url": "/api/v1/export/7", "download_url": "/api/v1/export/7/download",
            }
        if path.startswith("/api/v1/export/"):
            return self._status(path.rsplit("/", 1)[1])
        return 404, "<html>not found</html>"

    def _search(self, p: Dict[str, Any]) -> Dict[str, Any]:
        limit, after = int(p.get("limit", 100)), p.get("after")
        start = after[0] if after else 0
        rows = self.rows[start : start + limit]
        more = start + limit < len(self.rows)
        if p.get("fields"):
            rows = [{k: v for k, v in r.items() if k in p["fields"]} for r in rows]
        end = start if self.stuck_cursor else start + limit
        return {
            "success": True, "count": len(rows), "total_found": len(self.rows), "page": int(p.get("page", 1)),
            "next_after": [end] if more else None, "has_more": more, "content_truncated": False, "content_set_size": 0,
            "content_total": 0, "content_total_lower_bound": False, "content_negated": False, "where_hosts": None,
            "where_truncated": False, "where_negated": False, "notes": self.notes, "results": rows,
        }

    def _host(self, ip: str, content: bool) -> Dict[str, Any]:
        if ip == "203.0.113.250":
            return {"success": True, "ip": ip, "found": False}
        s: Dict[str, Any] = {
            "port": 443, "transport": "tcp", "protocol": "https", "tls": 1, "server": "nginx", "version": "1.24.0",
            "os": "", "title": "\x1b[31mred\x1b[0m", "redirect": "", "html_hash": "1", "headers_hash": "2",
            "favicon_hash": "0", "tags": None, "first_seen": "2026-11-01 00:00:00", "last_seen": "2026-11-20 00:00:00",
            "certificate": {
                "cert_hash": "99", "sha256": "ab", "subject_cn": "example.com", "issuer_cn": "CA", "san": ["example.com"],
                "not_before": "2026-01-01 00:00:00", "not_after": "2027-01-01 00:00:00", "sig_alg": "1.2.840.113549.1.1.11",
            },
            "ssh": {"hassh": "", "host_key_type": "ssh-ed25519", "host_key_sha256": "xUTavtza7rzUUfWcrMg2"},
            "liveness": {"state": "live", "last_check": "2026-11-24 00:00:00", "last_answered": "2026-11-24 00:00:00"},
        }
        if content:
            s["banner"] = s["decoded"] = "HTTP/1.1 200 OK"
        return {
            "success": True, "ip": ip, "found": True, "asn": "AS64500", "asn_type": "hosting", "org": "Example",
            "isp": "Example", "country": "BR", "region": "", "city": "Recife", "first_seen": "2026-11-01 00:00:00",
            "last_seen": "2026-11-20 00:00:00", "tags": None, "services": [s], "service_count": 1, "truncated": False,
            "names": [{"name": "www.example.com", "source": "forward", "last_seen": "2026-11-20 00:00:00"}],
            "device_tags": [{"port": 443, "transport": "tcp", "tag": "vendor:example"}],
            "changes": [{
                "port": 443, "transport": "tcp", "before": "2026-11-25 00:00:00", "at": "2026-11-26 00:00:00",
                "alternating": False, "fields": {"version": {"from": "1.23.0", "to": "1.24.0"}},
            }],
        }

    def _domain(self, name: str, q: Dict[str, str]) -> Dict[str, Any]:
        limit, after = int(q.get("limit", "100")), q.get("after", "")
        rows = [n for n in self.names if n["name"] > after][: limit + 1]
        more = len(rows) > limit
        rows = rows[:limit]
        out: Dict[str, Any] = {
            "success": True, "domain": name, "count": len(rows), "names": rows,
            "next_after": rows[-1]["name"] if more else None, "has_more": more,
        }
        if not after:
            out["total"] = {"names": len(self.names), "resolved": 0, "on_certificates": 0, "lower_bound": False}
        return out

    def _status(self, export_id: str) -> Tuple[int, Any]:
        if export_id != "7":
            return 404, {"error": "Export not found."}
        out: Dict[str, Any] = {
            "success": True, "id": 7, "status": "processing", "records_count": 10, "requested_rows": 5000, "format": "ndjson",
        }
        if self.polls > 0:
            self.polls -= 1
        else:
            out["status"] = self.end
            if self.end == "completed":
                out["download_url"] = "/api/v1/export/7/download"
                out["records_count"] = 5000
        return 200, out

    def _download(self, h: BaseHTTPRequestHandler) -> None:
        start, status = 0, 200
        rng = h.headers.get("Range", "")
        if rng and not self.ignore_range and h.headers.get("If-Range") == self.last_modified:
            start, status = int(rng[len("bytes=") : -1]), 206
            if start >= len(self.file):
                h.send_response(416)
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
        data = self.file[start:]
        h.send_response(status)
        h.send_header("Content-Length", str(len(data)))
        h.send_header("Last-Modified", self.last_modified)
        if status == 206:
            h.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(self.file) - 1, len(self.file)))
        h.end_headers()
        if self.cut_download:
            h.wfile.write(data[: self.cut_download.pop(0)])
            h.close_connection = True
            return
        h.wfile.write(data)
