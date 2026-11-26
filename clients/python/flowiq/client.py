"""The client: one method per endpoint, and iterators over the two that page."""

from __future__ import annotations

import email.utils
import http.client
import ipaddress
import json
import os
import platform
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    Iterator,
    List,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from ._version import __version__
from .errors import (
    APIError,
    ConfigError,
    ConnectionFailed,
    ExportFailed,
    FlowIQError,
    IncompleteResponse,
    NotReady,
    error_for,
)
from .types import (
    Account,
    Breakdown,
    BreakdownField,
    Count,
    DomainName,
    DomainPage,
    DomainTotal,
    ExportStarted,
    ExportStatus,
    Host,
    Note,
    SearchPage,
    Service,
)

DEFAULT_BASE_URL = "https://flowiq-labs.com"

# What the server refuses above. tests/test_spec.py reads these against the API description.
MAX_SEARCH_ROWS = 100_000
MAX_BREAKDOWN_BUCKETS = 1_000
MAX_DOMAIN_NAMES = 10_000
MAX_EXPORT_ROWS = 1_000_000
EXPORT_FORMATS = ("json", "ndjson", "csv")

# A page above this is streamed by the server: a break part-way has already been charged for
# what was sent. Below it a failed page costs at most one credit, so the iterators stay below.
BUFFERED_ROWS = 10_000

_RETRY_STATUS = (429, 503)
_MAX_WAIT = 120.0  # a Retry-After longer than this is handed to the caller instead
_ERROR_BODY = 64 * 1024
_CHUNK = 256 * 1024
_LOCAL = ("localhost", "127.0.0.1", "::1")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib repeats every header, the key included, to wherever a redirect points."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class SearchResults(Iterator[Service]):
    """The records of a search, fetched a page at a time as they are read.

    After the first record is read these are filled:

    total_found        services that match, over all pages
    notes              terms the server read differently from how they look
    content_truncated  a text term matched more than the server carries: a subset
    where_truncated    the host set of a `where` was cut
    next_after         where to continue; pass it as `after` to a new search. None at the end
    fetched            records received so far, which is what they cost
    """

    def __init__(
        self,
        client: "FlowIQ",
        q: str,
        limit: Optional[int],
        exclude: str,
        fields: Optional[Sequence[str]],
        page_size: int,
        after: Optional[List[Any]],
    ) -> None:
        self._client = client
        self._q = q
        self._limit = limit
        self._exclude = exclude
        self._fields = fields
        self._page_size = page_size
        self._buffer: List[Service] = []
        self._pos = 0
        self._done = limit == 0
        self.next_after: Optional[List[Any]] = after
        self.total_found: Optional[int] = None
        self.notes: List[Note] = []
        self.content_truncated = False
        self.where_truncated = False
        self.fetched = 0

    def __iter__(self) -> "SearchResults":
        return self

    def __next__(self) -> Service:
        while self._pos >= len(self._buffer):
            if self._done:
                raise StopIteration
            self._fetch()
        row = self._buffer[self._pos]
        self._pos += 1
        return row

    def first_page(self) -> "SearchResults":
        """Fetch the first page now, so total_found and notes can be read before a record is."""
        if self.total_found is None and not self._done:
            self._fetch()
        return self

    def _fetch(self) -> None:
        want = self._page_size
        if self._limit is not None:
            want = min(want, self._limit - self.fetched)
        sent = self.next_after
        page = self._client.search_page(
            self._q, limit=want, exclude=self._exclude, fields=self._fields, after=sent
        )
        rows = page["results"] or []
        self._buffer, self._pos = rows, 0
        self.fetched += len(rows)
        if self.total_found is None:
            self.total_found = page["total_found"]
            self.notes = page.get("notes") or []
        self.content_truncated = self.content_truncated or bool(page.get("content_truncated"))
        self.where_truncated = self.where_truncated or bool(page.get("where_truncated"))
        self.next_after = page["next_after"]
        if self.next_after is None or not page["has_more"]:
            self.next_after = None
            self._done = True
        elif self._limit is not None and self.fetched >= self._limit:
            self._done = True
        elif self.next_after == sent:
            # The same cursor twice is the same page for ever, at a credit a record.
            raise FlowIQError("the server returned the cursor it was sent; stopping")


class DomainNames(Iterator[DomainName]):
    """The names under a domain, in name order, fetched a page at a time.

    After the first name is read `total` holds the counts for the whole list, `next_after`
    is where to continue and `fetched` is how many were received, which is what they cost.
    """

    def __init__(
        self,
        client: "FlowIQ",
        name: str,
        limit: Optional[int],
        contains: str,
        resolved: bool,
        page_size: int,
        after: str,
    ) -> None:
        self._client = client
        self._name = name
        self._limit = limit
        self._contains = contains
        self._resolved = resolved
        self._page_size = page_size
        self._buffer: List[DomainName] = []
        self._pos = 0
        self._done = limit == 0
        self.next_after: Optional[str] = after or None
        self.total: Optional[DomainTotal] = None
        self.fetched = 0

    def __iter__(self) -> "DomainNames":
        return self

    def __next__(self) -> DomainName:
        while self._pos >= len(self._buffer):
            if self._done:
                raise StopIteration
            self._fetch()
        row = self._buffer[self._pos]
        self._pos += 1
        return row

    def _fetch(self) -> None:
        want = self._page_size
        if self._limit is not None:
            want = min(want, self._limit - self.fetched)
        sent = self.next_after
        page = self._client.domain_page(
            self._name,
            limit=want,
            after=sent or "",
            contains=self._contains,
            resolved=self._resolved,
        )
        rows = page["names"] or []
        self._buffer, self._pos = rows, 0
        self.fetched += len(rows)
        if "total" in page:
            self.total = page["total"]
        self.next_after = page["next_after"]
        if not self.next_after or not page["has_more"]:
            self.next_after = None
            self._done = True
        elif self._limit is not None and self.fetched >= self._limit:
            self._done = True
        elif self.next_after == sent:
            raise FlowIQError("the server returned the cursor it was sent; stopping")


class FlowIQ:
    """A FlowIQ API client.

    api_key   your key. Left out, it is read from the environment variable FLOWIQ_API_KEY.
    base_url  the server. It must be https, except on your own machine.
    timeout   seconds to wait for an answer. The server may hold a call that waits its turn
              and then runs a large query for several minutes.
    retries   how many times to try again after 429 and 503, waiting as the server says or
              longer each time. Trying again after 503 can cost one credit a try.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        *,
        timeout: float = 300.0,
        retries: int = 4,
        user_agent: str = "",
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        key = (api_key if api_key is not None else os.environ.get("FLOWIQ_API_KEY", "")).strip()
        if not key:
            raise ConfigError(
                "No API key. Set FLOWIQ_API_KEY (your key is on %s/account)." % DEFAULT_BASE_URL
            )
        if not re.fullmatch(r"[\x21-\x7e]+", key):
            # Never the value: this text ends up in logs and bug reports.
            raise ConfigError("The API key holds a character a key cannot hold.")
        self._key = key
        self.base_url = _check_base_url(base_url or DEFAULT_BASE_URL)
        self.timeout = timeout
        self.retries = max(0, retries)
        self._sleep = sleep
        self._agent = "%sflowiq-python/%s (Python %s; +%s)" % (
            user_agent + " " if user_agent else "",
            __version__,
            platform.python_version(),
            DEFAULT_BASE_URL,
        )
        self._opener = urllib.request.build_opener(_NoRedirect())

    def __repr__(self) -> str:
        return "FlowIQ(base_url=%r)" % self.base_url

    # -- search ------------------------------------------------------------------------

    def search(
        self,
        q: str = "*",
        limit: Optional[int] = 100,
        *,
        exclude: str = "",
        fields: Optional[Sequence[str]] = None,
        page_size: int = 1000,
        after: Optional[List[Any]] = None,
    ) -> SearchResults:
        """Records that match q, newest first. One credit a record, at least one a page.

        limit=None reads to the end. `after` continues a search that stopped.
        """
        if limit is not None and limit < 0:
            raise ValueError("limit cannot be negative")
        if not 1 <= page_size <= BUFFERED_ROWS:
            raise ValueError("page_size must be between 1 and %d" % BUFFERED_ROWS)
        return SearchResults(self, q, limit, exclude, fields, page_size, after)

    def search_page(
        self,
        q: str = "*",
        *,
        limit: int = 100,
        exclude: str = "",
        fields: Optional[Sequence[str]] = None,
        after: Optional[List[Any]] = None,
        page: Optional[int] = None,
    ) -> SearchPage:
        """One page, as the server sent it."""
        _within("limit", limit, MAX_SEARCH_ROWS)
        body: Dict[str, Any] = {"q": q, "limit": limit}
        if exclude:
            body["exclude"] = exclude
        if fields:
            body["fields"] = _field_list(fields)
        if after is not None:
            body["after"] = after
        elif page is not None:
            body["page"] = page
        return self._json("POST", "/api/v1/search", body=body)

    def count(self, q: str = "*", *, exclude: str = "") -> Count:
        """How many services and hosts match. One credit."""
        return self._json("GET", "/api/v1/count", params={"q": q, "exclude": exclude})

    def breakdown(self, field: str, q: str = "*", *, limit: int = 100) -> Breakdown:
        """The most common values of a field. One credit a value returned."""
        _within("limit", limit, MAX_BREAKDOWN_BUCKETS)
        body = {"q": q, "field": field, "limit": limit}
        return self._json("POST", "/api/v1/breakdown", body=body)

    def fields(self) -> List[BreakdownField]:
        """The fields breakdown() accepts. Free."""
        return self._json("GET", "/api/v1/breakdown/fields", safe=True)["fields"]

    # -- lookup ------------------------------------------------------------------------

    def host(self, ip: str, *, content: bool = True) -> Host:
        """Everything held about one address. One credit a service on it, at least one."""
        addr = str(ipaddress.ip_address(str(ip).strip()))
        params = {} if content else {"content": "0"}
        return self._json("GET", "/api/v1/host/" + _quote(addr), params=params)

    def domain(
        self,
        name: str,
        limit: Optional[int] = 100,
        *,
        contains: str = "",
        resolved: bool = False,
        page_size: int = 1000,
        after: str = "",
    ) -> DomainNames:
        """Every name held under a domain, in name order. One credit a name.

        limit=None reads to the end. `after` continues a list that stopped.
        """
        if limit is not None and limit < 0:
            raise ValueError("limit cannot be negative")
        _within("page_size", page_size, MAX_DOMAIN_NAMES)
        return DomainNames(self, name, limit, contains, resolved, page_size, after)

    def domain_page(
        self,
        name: str,
        *,
        limit: int = 100,
        after: str = "",
        contains: str = "",
        resolved: bool = False,
    ) -> DomainPage:
        """One page of names, as the server sent it."""
        _within("limit", limit, MAX_DOMAIN_NAMES)
        if not name.strip():
            raise ValueError("name is empty")
        params = {"limit": str(limit), "after": after, "contains": contains}
        if resolved:
            params["resolved"] = "1"
        return self._json("GET", "/api/v1/domain/" + _quote(name.strip()), params=params)

    def account(self) -> Account:
        """What the key may still spend. Free."""
        return self._json("GET", "/api/v1/account", safe=True)

    # -- export ------------------------------------------------------------------------

    def export(
        self,
        q: str,
        path: Union[str, "os.PathLike[str]"],
        *,
        limit: int = 100,
        format: str = "ndjson",
        fields: Optional[Sequence[str]] = None,
        exclude: str = "",
        overwrite: bool = False,
        timeout: Optional[float] = None,
        on_status: Optional[Callable[[ExportStatus], None]] = None,
    ) -> str:
        """Start an export, wait for it, download it to path. One credit a record in it.

        If this is interrupted the export is not lost: export_download(id, path) continues
        where the file stopped. on_status sees every status, the first one included.
        """
        dest = os.fspath(path)
        # Both before anything is charged.
        if not overwrite and os.path.exists(dest):
            raise FileExistsError("%s exists" % dest)
        if not os.path.isdir(os.path.dirname(dest) or "."):
            raise FileNotFoundError("no such directory: %s" % os.path.dirname(dest))
        started =self.export_start(q, limit=limit, format=format, fields=fields, exclude=exclude)
        if on_status:
            on_status({"id": started["id"], "status": started["status"], "records_count": 0,
                       "requested_rows": started["requested_rows"], "format": started["format"]})
        self.export_wait(started["id"], timeout=timeout, on_status=on_status)
        return self.export_download(started["id"], path, overwrite=overwrite)

    def export_start(
        self,
        q: str = "*",
        *,
        limit: int = 100,
        format: str = "ndjson",
        fields: Optional[Sequence[str]] = None,
        exclude: str = "",
    ) -> ExportStarted:
        """Start an export. `limit` credits are reserved; what is not used comes back."""
        _within("limit", limit, MAX_EXPORT_ROWS)
        if format not in EXPORT_FORMATS:
            raise ValueError("format must be one of %s" % ", ".join(EXPORT_FORMATS))
        body: Dict[str, Any] = {"q": q, "limit": limit, "format": format}
        if fields:
            body["fields"] = _field_list(fields)
        if exclude:
            body["exclude"] = exclude
        return self._json("POST", "/api/v1/export", body=body)

    def export_status(self, export_id: int) -> ExportStatus:
        """Where an export has got to. Free."""
        return self._json("GET", "/api/v1/export/%d" % int(export_id), safe=True)

    def export_wait(
        self,
        export_id: int,
        *,
        timeout: Optional[float] = None,
        on_status: Optional[Callable[[ExportStatus], None]] = None,
    ) -> ExportStatus:
        """Wait until an export is finished. Raises ExportFailed if it ends without a file."""
        waited, pause = 0.0, 2.0
        while True:
            s = self.export_status(export_id)
            if on_status:
                on_status(s)
            if s["status"] == "completed":
                return s
            if s["status"] in ("failed", "expired"):
                why = s.get("note") or (
                    "The export failed and its credits were returned."
                    if s["status"] == "failed"
                    else "The export's file has expired."
                )
                raise ExportFailed(why, s["status"])
            if timeout is not None and waited >= timeout:
                raise NotReady(
                    409, "Export %d is still being written after %d s." % (export_id, waited)
                )
            self._sleep(pause)
            waited += pause
            pause = min(pause * 1.5, 15.0)

    def export_download(
        self,
        export_id: int,
        path: Union[str, "os.PathLike[str]"],
        *,
        overwrite: bool = False,
        on_bytes: Optional[Callable[[int, Optional[int]], None]] = None,
    ) -> str:
        """Download a finished export to path, continuing a partial download if there is one.

        The bytes go to `path.part` and the file takes its name only when it is whole.
        """
        dest = os.fspath(path)
        if not overwrite and os.path.exists(dest):
            raise FileExistsError("%s exists" % dest)
        part, note = dest + ".part", dest + ".part.json"
        url = "/api/v1/export/%d/download" % int(export_id)

        failures = 0
        while True:
            have, stamp = _partial(part, note, int(export_id))
            headers = {}
            if have and stamp:
                # If the file changed since, the server sends all of it instead.
                headers = {"Range": "bytes=%d-" % have, "If-Range": stamp}
            try:
                if self._save(url, headers, have, part, note, int(export_id), on_bytes):
                    break
                failures += 1
                if failures > self.retries:
                    raise IncompleteResponse("the server does not continue the download")
            except (ConnectionFailed, IncompleteResponse):
                now = os.path.getsize(part) if os.path.exists(part) else 0
                failures = 0 if now > have else failures + 1
                if failures > self.retries:
                    raise
                self._sleep(_backoff(failures))
        os.replace(part, dest)
        _unlink(note)
        return dest

    def _save(
        self,
        url: str,
        headers: Dict[str, str],
        have: int,
        part: str,
        note: str,
        export_id: int,
        on_bytes: Optional[Callable[[int, Optional[int]], None]],
    ) -> bool:
        """One try at the bytes. True when the file is whole, False when to start over."""
        try:
            resp = self._open("GET", url, headers=headers, safe=True)
        except APIError as e:
            if e.status == 416:  # past the end: whole, or not the file we began
                _unlink(part)
                _unlink(note)
                return False
            raise
        with resp:
            total: Optional[int] = None
            if resp.status == 206:
                m = re.fullmatch(r"bytes (\d+)-\d+/(\d+)", resp.headers.get("Content-Range", ""))
                if not m or int(m.group(1)) != have:
                    _unlink(part)
                    _unlink(note)
                    return False
                total = int(m.group(2))
                mode = "ab"
            else:
                length = resp.headers.get("Content-Length")
                total = int(length) if length and length.isdigit() else None
                mode, have = "wb", 0
                stamp = {"export_id": export_id, "last_modified": resp.headers.get("Last-Modified", "")}
                with open(note, "w", encoding="utf-8") as f:
                    json.dump(stamp, f)
            with open(part, mode) as f:
                while True:
                    try:
                        chunk = resp.read(_CHUNK)
                    except (OSError, http.client.HTTPException) as e:
                        raise IncompleteResponse("the download stopped: %s" % _reason(e)) from e
                    if not chunk:
                        break
                    f.write(chunk)
                    have += len(chunk)
                    if on_bytes:
                        on_bytes(have, total)
        if total is not None and have != total:
            raise IncompleteResponse("the download stopped at %d of %d bytes" % (have, total))
        return True

    # -- the wire ------------------------------------------------------------------------

    def _json(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, str]] = None,
        body: Optional[Dict[str, Any]] = None,
        safe: bool = False,
    ) -> Any:
        with self._open(method, path, params=params, body=body, safe=safe) as resp:
            try:
                raw = resp.read()
            except (OSError, http.client.HTTPException) as e:
                raise IncompleteResponse(
                    "the answer stopped part-way (%s). What was sent may have been charged."
                    % _reason(e)
                ) from e
        try:
            return json.loads(raw)
        except ValueError as e:
            raise IncompleteResponse(
                "the answer is not whole. What was sent may have been charged."
            ) from e

    def _open(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, str]] = None,
        body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        safe: bool = False,
    ) -> Any:
        """One call, tried again after 429 and 503.

        safe: asking twice costs nothing, so a connection lost while waiting is tried again
        too. Anything else is not: the server may have run it and charged for it.
        """
        url = self.base_url + path
        if params:
            q = {k: v for k, v in params.items() if v != ""}
            if q:
                url += "?" + urllib.parse.urlencode(q)
        data = None if body is None else json.dumps(body).encode("utf-8")

        tried = 0
        while True:
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("X-API-Key", self._key)
            req.add_header("User-Agent", self._agent)
            req.add_header("Accept", "*/*" if headers is not None else "application/json")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            try:
                return self._opener.open(req, timeout=self.timeout)
            except urllib.error.HTTPError as e:
                err = _api_error(e)
                if err.status not in _RETRY_STATUS or tried >= self.retries:
                    raise err from None
                wait = err.retry_after if err.retry_after is not None else _backoff(tried + 1)
                if wait > _MAX_WAIT:
                    raise err from None
            except (OSError, http.client.HTTPException) as e:
                if tried >= self.retries or not (safe or _never_arrived(e)) or _is_tls(e):
                    raise ConnectionFailed("%s: %s" % (self.base_url, _reason(e))) from None
                wait = _backoff(tried + 1)
            tried += 1
            self._sleep(wait)


# ---------------------------------------------------------------------------------------


def _check_base_url(base: str) -> str:
    u = urllib.parse.urlsplit(base.strip())
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ConfigError("base_url must be an https address, like %s" % DEFAULT_BASE_URL)
    if u.scheme == "http" and u.hostname not in _LOCAL:
        raise ConfigError("base_url must be https: the key would cross the network in the clear")
    if u.username or u.password or u.query or u.fragment:
        raise ConfigError("base_url must be an address alone")
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path.rstrip("/"), "", ""))


def _within(name: str, value: int, most: int) -> None:
    if not 1 <= value <= most:
        raise ValueError("%s must be between 1 and %d" % (name, most))


def _field_list(fields: Iterable[str]) -> List[str]:
    if isinstance(fields, str):
        raise TypeError("fields is a list of names, not one string")
    return list(fields)


def _quote(segment: str) -> str:
    return urllib.parse.quote(segment, safe=".-_~:")


def _backoff(n: int) -> float:
    """1, 2, 4 ... seconds, up to 30, each varied so that many clients do not return together."""
    return min(2.0 ** (max(n, 1) - 1), 30.0) * random.uniform(0.75, 1.25)


def _retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    if value.strip().isdigit():
        return float(value.strip())
    try:
        when = email.utils.parsedate_to_datetime(value)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _api_error(e: urllib.error.HTTPError) -> APIError:
    retry_after = _retry_after(e.headers.get("Retry-After"))
    try:
        raw = e.read(_ERROR_BODY)
    except (OSError, http.client.HTTPException):
        raw = b""
    finally:
        e.close()
    message, refused = "", None
    try:
        body = json.loads(raw)
        if isinstance(body, dict):
            message = str(body.get("error") or "")
            refused = body.get("refused")
    except ValueError:
        pass  # a proxy's HTML page, not the API's answer
    if 300 <= e.code < 400:
        message = "The server redirected, and the key is not sent anywhere else. Check base_url."
    if not message:
        message = "The server answered %d %s" % (e.code, e.reason or "")
    return error_for(e.code, message.strip(), refused, retry_after)


def _cause(e: BaseException) -> BaseException:
    inner = getattr(e, "reason", None)
    return inner if isinstance(inner, BaseException) else e


def _reason(e: BaseException) -> str:
    c = _cause(e)
    return str(c) or type(c).__name__


def _never_arrived(e: BaseException) -> bool:
    """The connection was never made, so the server cannot have run anything."""
    return isinstance(_cause(e), (ConnectionRefusedError, socket.gaierror))


def _is_tls(e: BaseException) -> bool:
    return isinstance(_cause(e), ssl.SSLCertVerificationError)


def _partial(part: str, note: str, export_id: int) -> Tuple[int, str]:
    """How much of this export is on disk, and when the server said it was written. A partial
    file of some other export, or one nobody described, counts as nothing."""
    try:
        with open(note, encoding="utf-8") as f:
            stamp = json.load(f)
        if stamp.get("export_id") == export_id and stamp.get("last_modified"):
            return os.path.getsize(part), str(stamp["last_modified"])
    except (OSError, ValueError, AttributeError):
        pass
    return 0, ""


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
