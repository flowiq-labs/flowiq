"""What FlowIQ has recorded on address ranges you are responsible for, as CSV.

    export FLOWIQ_API_KEY=...
    python my_ranges.py 203.0.113.0/24 198.51.100.0/25 > mine.csv
    python my_ranges.py 203.0.113.0/24 --dry-run          # count only, 1 credit

Run it on your own networks, or on networks whose owner asked you to look. It counts first
(1 credit), stops if the list would cost more than --max-credits, and otherwise lists every
service (1 credit each). By default only services that answered in the last 30 days are listed.

Titles and banners are written by whoever runs a service; cells a spreadsheet would run as a
formula get a leading apostrophe.
"""

from __future__ import annotations

import argparse
import csv
import ipaddress
import os
import sys
from typing import List, Optional

from flowiq import FlowIQ
from flowiq.text import spreadsheet_safe

FIELDS = ["ip", "port", "transport", "protocol", "server", "version", "title", "last_seen"]


def query(ranges: List[str], days: int) -> str:
    nets = [str(ipaddress.ip_network(r.strip(), strict=False)) for r in ranges]
    q = "ip:" + ",".join(nets)
    if days > 0:
        q += " last_seen:%dd" % days
    return q


def main(argv: Optional[List[str]] = None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="List what FlowIQ recorded on your own address ranges, as CSV.")
    ap.add_argument("ranges", nargs="+", help="CIDR blocks or single addresses")
    ap.add_argument("--days", type=int, default=30, help="only services that answered in the last N days; 0 = all")
    ap.add_argument("--max-credits", type=int, default=5000, help="stop if the list would cost more (default 5000)")
    ap.add_argument("--dry-run", action="store_true", help="count, print the count, and stop")
    a = ap.parse_args(argv)
    try:
        q = query(a.ranges, a.days)
    except ValueError as e:
        print("not an address range: %s" % e, file=sys.stderr)
        return 2

    fq = FlowIQ(base_url=os.environ.get("FLOWIQ_BASE_URL") or None)
    total = fq.count(q)["total_found"]
    print("%s services match %s (1 credit)" % ("{:,}".format(total), q), file=sys.stderr)
    if a.dry_run or total == 0:
        return 0
    if total > a.max_credits:
        print("listing them would cost %s credits, more than --max-credits %s" % (
            "{:,}".format(total), "{:,}".format(a.max_credits)), file=sys.stderr)
        return 3

    w = csv.writer(out)
    w.writerow(FIELDS)
    for s in fq.search(q, limit=None, fields=FIELDS):
        w.writerow([spreadsheet_safe(str(s.get(f, "") if s.get(f) is not None else "")) for f in FIELDS])
    return 0


if __name__ == "__main__":
    sys.exit(main())
