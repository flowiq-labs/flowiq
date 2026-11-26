"""Every name FlowIQ knows under a domain you are responsible for, as CSV.

    export FLOWIQ_API_KEY=...
    python names_under.py example.com --max-credits 2000 > names.csv

1 credit a name. FlowIQ collects names from public DNS lists and from the certificates services
present; a name here was seen somewhere public, which is not the same as being in use today.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from typing import List, Optional

from flowiq import FlowIQ
from flowiq.text import spreadsheet_safe


def main(argv: Optional[List[str]] = None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="List the names FlowIQ knows under a domain, as CSV.")
    ap.add_argument("domain")
    ap.add_argument("--max-credits", type=int, default=1000, help="the most names to fetch (default 1000)")
    a = ap.parse_args(argv)

    fq = FlowIQ(base_url=os.environ.get("FLOWIQ_BASE_URL") or None)
    names = fq.domain(a.domain, limit=a.max_credits)
    w = csv.writer(out)
    w.writerow(["name", "first_seen", "sources"])
    n = 0
    for row in names:
        w.writerow([spreadsheet_safe(row["name"]), row.get("first_seen", ""), " ".join(row.get("sources") or [])])
        n += 1
    more = " (more exist: raise --max-credits)" if getattr(names, "next_after", None) else ""
    print("%d names under %s, %d credits%s" % (n, a.domain, max(n, 1), more), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
