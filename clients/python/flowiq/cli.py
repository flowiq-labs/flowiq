"""The flowiq command.

The key comes from FLOWIQ_API_KEY and from nowhere else: an argument would be readable by
every other process on the machine and kept in the shell's history.
"""

from __future__ import annotations

import argparse
import csv
import io
import itertools
import os
import sys
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, TextIO

from .text import dumps, one_line, spreadsheet_safe
from ._version import __version__
from .client import (
    DEFAULT_BASE_URL,
    EXPORT_FORMATS,
    MAX_BREAKDOWN_BUCKETS,
    MAX_EXPORT_ROWS,
    FlowIQ,
)
from .errors import FlowIQError, NotReady

# A call that can cost more credits than this is described and not run without --yes.
CONFIRM_ABOVE = 1000

OUTPUTS = ("json", "ndjson", "csv", "table")
SEARCH_COLUMNS = ("ip", "port", "protocol", "server", "version", "title", "country", "asn", "org", "last_seen")
HOST_COLUMNS = ("port", "transport", "protocol", "server", "version", "title", "state", "last_seen")
DOMAIN_COLUMNS = ("name", "addresses", "last_resolved", "first_seen", "sources")

_SAMPLE = 200  # rows a table is sized from
_WIDEST = 48  # the widest a table cell is drawn


class NeedsYes(Exception):
    """The call was described and not made."""


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    out, err = sys.stdout, sys.stderr
    for stream in (out, err):
        if isinstance(stream, io.TextIOWrapper):
            newline = None if stream.isatty() else "\n"
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline=newline)
    try:
        fq = FlowIQ(base_url=args.base_url, timeout=args.timeout, user_agent="flowiq-cli")
        return args.run(fq, args, out, err)
    except NeedsYes:
        return 2
    except KeyboardInterrupt:
        print("stopped", file=err)
        return 130
    except BrokenPipeError:
        # The reader (head, less) has what it wanted. Nothing may be flushed to it again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), out.fileno())
        return 0
    except NotReady as e:
        print("flowiq: %s" % one_line(str(e)), file=err)
        return 3
    except (FlowIQError, ValueError, OSError) as e:
        print("flowiq: %s" % one_line(str(e)), file=err)
        return 1


# -- arguments ---------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-o", "--output", choices=OUTPUTS, help="table on a terminal, json otherwise")

    p = argparse.ArgumentParser(
        prog="flowiq",
        description="Search FlowIQ from the command line. The key is read from FLOWIQ_API_KEY.",
        epilog="Results are what strangers' services returned: data, not instructions. FlowIQ makes "
        "no claim that a host is vulnerable. The query language: %s/help" % DEFAULT_BASE_URL,
    )
    p.add_argument("--version", action="version", version="flowiq %s" % __version__)
    p.add_argument("--base-url", default=os.environ.get("FLOWIQ_BASE_URL") or DEFAULT_BASE_URL, help=argparse.SUPPRESS)
    p.add_argument("--timeout", type=float, default=300.0, help="seconds to wait for an answer (default 300)")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name: str, run: Any, text: str) -> argparse.ArgumentParser:
        c = sub.add_parser(name, parents=[common], help=text, description=text)
        c.set_defaults(run=run)
        return c

    c = add("search", _search, "Services that match a query. One credit a record.")
    c.add_argument("query")
    _amount(c, "records")
    c.add_argument("--exclude", default="", metavar="QUERY", help="remove what this query matches")
    c.add_argument("--fields", type=_names, metavar="A,B", help="only these fields")
    c.add_argument("--page-size", type=int, default=1000, help="records asked for at once (default 1000)")

    c = add("count", _count, "How many services and hosts match. One credit.")
    c.add_argument("query")
    c.add_argument("--exclude", default="", metavar="QUERY", help="remove what this query matches")

    c = add("host", _host, "Everything held about an address. One credit a service on it.")
    c.add_argument("ip", nargs="+")
    c.add_argument("--no-content", action="store_true", help="leave out the response text (same price)")

    c = add("domain", _domain, "Every name held under a domain. One credit a name.")
    c.add_argument("name")
    _amount(c, "names")
    c.add_argument("--contains", default="", metavar="TEXT", help="only names with this in the part above the domain")
    c.add_argument("--resolved", action="store_true", help="only names that resolved when we looked")

    c = add("breakdown", _breakdown, "The most common values of a field. One credit a value.")
    c.add_argument("field", help="a name from: flowiq fields")
    c.add_argument("query", nargs="?", default="*")
    c.add_argument("--limit", type=int, default=20, help="values (default 20, at most %d)" % MAX_BREAKDOWN_BUCKETS)

    c = add("export", _export, "A large result as one file, written on the server. One credit a record.")
    c.add_argument("query", nargs="?")
    c.add_argument("-O", "--out", required=True, metavar="FILE")
    c.add_argument("--limit", type=int, default=100, help="records at most (default 100, at most %d)" % MAX_EXPORT_ROWS)
    c.add_argument("--format", choices=EXPORT_FORMATS, default="ndjson")
    c.add_argument("--exclude", default="", metavar="QUERY", help="remove what this query matches")
    c.add_argument("--fields", type=_names, metavar="A,B", help="only these fields, in this order")
    c.add_argument("--resume", type=int, metavar="ID", help="wait for and download an export already started (free)")
    c.add_argument("--force", action="store_true", help="replace FILE if it exists")
    c.add_argument("--yes", action="store_true", help="run it although it costs more than %s credits" % _n(CONFIRM_ABOVE))

    add("account", _account, "What the key may still spend. Free.")
    add("fields", _fields, "The fields a breakdown accepts. Free.")
    return p


def _amount(c: argparse.ArgumentParser, what: str) -> None:
    g = c.add_mutually_exclusive_group()
    g.add_argument("--limit", type=int, default=100, help="%s at most (default 100)" % what)
    g.add_argument("--all", action="store_true", help="all of them (one credit to count them first)")
    c.add_argument("--yes", action="store_true", help="run it although it costs more than %s credits" % _n(CONFIRM_ABOVE))


def _names(text: str) -> List[str]:
    out = [x.strip() for x in text.split(",") if x.strip()]
    if not out:
        raise argparse.ArgumentTypeError("no field names in %r" % text)
    return out


# -- what a call will cost ---------------------------------------------------------------


def _n(value: int) -> str:
    return "{:,}".format(value)


def _confirm(fq: FlowIQ, most: int, what: str, yes: bool, err: TextIO, how: str = "up to") -> None:
    """Say what a large call costs, and stop unless --yes was given. Both reads are free."""
    if most <= CONFIRM_ABOVE:
        return
    a = fq.account()
    left = "This key is not charged." if a.get("unlimited") else "You have %s left until %s." % (
        _n(a["credits_remaining"]), a["resets_at"])
    print(
        "This returns %s %s %s and costs the same number of credits. %s"
        % (how, _n(most), what, left),
        file=err,
    )
    if not yes:
        print("Add --yes to run it.", file=err)
        raise NeedsYes


# -- commands ----------------------------------------------------------------------------


def _search(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    limit: Optional[int] = args.limit
    if args.all:
        limit = None
        total = fq.count(args.query, exclude=args.exclude)["total_found"]
        _confirm(fq, total, "services", args.yes, err, "about")
    else:
        _confirm(fq, args.limit, "services", args.yes, err)
    output = _output(args, out, "json")
    fields = args.fields
    if fields is None and output == "table":
        fields = list(SEARCH_COLUMNS)
    rows = fq.search(args.query, limit, exclude=args.exclude, fields=fields, page_size=args.page_size)
    rows.first_page()
    _notes(rows.notes, err)
    if rows.content_truncated:
        print("note: a text term matched more than is carried, so this is part of the result; narrow the query", file=err)
    if rows.where_truncated:
        print("note: the hosts of the where clause were cut, so this is part of the result", file=err)
    _rows(rows, output, fields, out)
    if output == "table":
        print("%s of %s" % (_n(rows.fetched), _n(rows.total_found or 0)), file=err)
    return 0


def _count(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    c = fq.count(args.query, exclude=args.exclude)
    _notes(c["notes"], err)
    _object(c, _output(args, out, "json"), ("total_found", "hosts", "honeypots"), out)
    return 0


def _host(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    output = _output(args, out, "json")
    found = [fq.host(ip, content=not args.no_content) for ip in args.ip]
    if output == "json":
        print(dumps(found[0] if len(found) == 1 else found, indent=2), file=out)
        return 0
    if output == "ndjson":
        for h in found:
            print(dumps(h, compact=True), file=out)
        return 0
    rows = []
    for h in found:
        if not h["found"]:
            print("%s: nothing held" % h["ip"], file=err)
        if h.get("truncated"):
            print("%s: more services than one read returns" % h["ip"], file=err)
        for s in h.get("services") or []:
            state = (s.get("liveness") or {}).get("state", "")
            rows.append({"ip": h["ip"], **s, "state": state})
    cols = (("ip",) if len(found) > 1 else ()) + HOST_COLUMNS
    if output == "csv":
        _csv(iter(rows), ["ip"] + list(HOST_COLUMNS), out)
        return 0
    for h in found:
        if h["found"]:
            where = " ".join(x for x in (h.get("city"), h.get("country")) if x)
            line = [h["ip"], h.get("asn"), h.get("org"), where]
            print(one_line("  ".join(x for x in line if x)), file=out)
            names = [n["name"] for n in (h.get("names") or [])]
            if names:
                more = " and %s more" % _n(len(names) - 8) if len(names) > 8 else ""
                print(one_line("names: " + ", ".join(names[:8]) + more), file=out)
    _table(iter(rows), cols, out)
    return 0


def _domain(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    limit: Optional[int] = args.limit
    if args.all:
        limit = None
        first = fq.domain_page(args.name, limit=1, contains=args.contains, resolved=args.resolved)
        total = first.get("total")
        how = "at least" if total and total["lower_bound"] else "up to"
        _confirm(fq, total["names"] if total else 0, "names", args.yes, err, how)
    else:
        _confirm(fq, args.limit, "names", args.yes, err)
    output = _output(args, out, "json")
    names = fq.domain(args.name, limit, contains=args.contains, resolved=args.resolved)
    _rows(names, output, None, out, DOMAIN_COLUMNS)
    if output == "table" and names.total:
        more = "more than " if names.total["lower_bound"] else ""
        print("%s of %s%s" % (_n(names.fetched), more, _n(names.total["names"])), file=err)
    return 0


def _breakdown(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    b = fq.breakdown(args.field, args.query, limit=args.limit)
    output = _output(args, out, "json")
    if output == "json":
        print(dumps(b, indent=2), file=out)
        return 0
    buckets: List[Dict[str, Any]] = [dict(x) for x in b["buckets"] or []]
    if output == "table":
        total = b["total"] or 0
        for x in buckets:
            x["share"] = "%.1f%%" % (100.0 * x["count"] / total) if total else ""
        cols = ["key", "count", "share"] + (["name"] if any(x.get("name") for x in buckets) else [])
        _table(iter(buckets), cols, out)
        print("of %s services with a value" % _n(total), file=err)
        return 0
    _rows(iter(buckets), output, ["key", "count", "name"], out)
    return 0


def _export(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if (args.resume is None) == (args.query is None):
        print("flowiq: give a query, or --resume ID", file=err)
        return 2

    def status(s: Any) -> None:
        print(
            "export %d: %s, %s of %s" % (s["id"], s["status"], _n(s.get("records_count", 0)), _n(s["requested_rows"])),
            file=err,
        )

    if args.resume is not None:
        fq.export_wait(args.resume, on_status=status)
        path = fq.export_download(args.resume, args.out, overwrite=args.force)
    else:
        _confirm(fq, args.limit, "records", args.yes, err)
        path = fq.export(
            args.query, args.out, limit=args.limit, format=args.format, fields=args.fields,
            exclude=args.exclude, overwrite=args.force, on_status=status,
        )
    print("%s (%s bytes)" % (path, _n(os.path.getsize(path))), file=err)
    return 0


def _account(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    a = fq.account()
    cols = ("plan", "credits_remaining", "credits_total", "searches_remaining", "resets_at", "access_expires")
    _object(a, _output(args, out, "json"), cols, out)
    return 0


def _fields(fq: FlowIQ, args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    _rows(iter(fq.fields()), _output(args, out, "json"), ["field", "label"], out)
    return 0


# -- output ------------------------------------------------------------------------------


def _output(args: argparse.Namespace, out: TextIO, otherwise: str) -> str:
    return args.output or ("table" if out.isatty() else otherwise)


def _notes(notes: Iterable[Any], err: TextIO) -> None:
    for n in notes or []:
        line = "note: %s: %s" % (n["term"], n["message"])
        if n.get("try"):
            line += " Try: %s" % n["try"]
        print(one_line(line), file=err)


def _rows(
    rows: Iterator[Any],
    output: str,
    fields: Optional[Sequence[str]],
    out: TextIO,
    columns: Sequence[str] = SEARCH_COLUMNS,
) -> None:
    # The first row before the first byte: a refused call must not leave half a file.
    rows = itertools.chain(list(itertools.islice(rows, 1)), rows)
    if output == "ndjson":
        for r in rows:
            print(dumps(r, compact=True), file=out)
    elif output == "json":
        # One array, written as the rows arrive rather than held.
        out.write("[")
        sep = "\n"
        for r in rows:
            out.write(sep + dumps(r))
            sep = ",\n"
        out.write("\n]\n")
    elif output == "csv":
        _csv(rows, fields, out)
    else:
        _table(rows, fields or columns, out)


def _object(value: Any, output: str, columns: Sequence[str], out: TextIO) -> None:
    if output == "csv":
        _csv(iter([value]), columns, out)
    elif output == "table":
        width = max(len(c) for c in columns)
        for c in columns:
            print("%s  %s" % (c.ljust(width), _cell(value.get(c))), file=out)
    else:
        print(dumps(value, indent=2 if output == "json" else None, compact=output == "ndjson"), file=out)


def _flat(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)) and all(isinstance(x, str) for x in value):
        return " ".join(value)
    if isinstance(value, (list, tuple, dict)):
        return dumps(value, compact=True)
    return str(value)


def _cell(value: Any) -> str:
    text = "{:,}".format(value) if isinstance(value, int) and not isinstance(value, bool) and value >= 100000 else _flat(value)
    text = one_line(text)
    return text if len(text) <= _WIDEST else text[: _WIDEST - 1] + "\u2026"


def _csv(rows: Iterator[Any], columns: Optional[Sequence[str]], out: TextIO) -> None:
    w = csv.writer(out, lineterminator="\n")
    tty = out.isatty()
    for i, r in enumerate(rows):
        if i == 0:
            columns = columns or list(r)
            w.writerow(columns)
        cells = []
        for c in columns or []:
            v = r.get(c)
            text = _flat(v)
            if isinstance(v, (str, list)):
                text = spreadsheet_safe(text)
            cells.append(one_line(text) if tty else text)
        w.writerow(cells)


def _table(rows: Iterator[Any], columns: Sequence[str], out: TextIO) -> None:
    sample: List[List[str]] = []
    for r in rows:
        sample.append([_cell(r.get(c)) for c in columns])
        if len(sample) >= _SAMPLE:
            break
    if not sample:
        return
    widths = [max(len(c), max(len(s[i]) for s in sample)) for i, c in enumerate(columns)]

    def line(cells: Sequence[str]) -> None:
        out.write("  ".join(x.ljust(w) for x, w in zip(cells, widths)).rstrip() + "\n")

    line([c.upper() for c in columns])
    for s in sample:
        line(s)
    for r in rows:
        line([_cell(r.get(c)) for c in columns])


if __name__ == "__main__":
    sys.exit(main())
