"""How many services match a query, and where they are: counts only, no addresses.

    export FLOWIQ_API_KEY=...
    python how_many.py 'protocol:mongodb' --by country --by asn --by-body

1 credit for the count and 1 a value for each breakdown. Read the notes the server sends: a
field name it does not know is not an error, it is searched as text and the note says so.

A count is of services (an address, a port and a transport). Before you quote one, look at
how concentrated it is: the --by-body option shows how many services share the most common
response body, which is how a decoy set shows itself (one page on tens of thousands of ports).
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from flowiq import FlowIQ


def main(argv: Optional[List[str]] = None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="Count a FlowIQ query and break it down by a field.")
    ap.add_argument("query")
    ap.add_argument("--by", action="append", default=[], metavar="FIELD", help="a field to break down by (repeatable)")
    ap.add_argument("--top", type=int, default=10, help="values to show per field (default 10)")
    ap.add_argument("--by-body", action="store_true", help="also break down by response body (html_hash)")
    a = ap.parse_args(argv)

    fq = FlowIQ(base_url=os.environ.get("FLOWIQ_BASE_URL") or None)
    c = fq.count(a.query)
    print("%s services on %s hosts match %s" % ("{:,}".format(c["total_found"]), "{:,}".format(c.get("hosts") or 0),
                                                 a.query), file=out)
    for n in c.get("notes") or []:
        print("  note: %s" % n.get("message", n), file=out)
    fields = list(a.by) + (["html_hash"] if a.by_body else [])
    for field in fields:
        b = fq.breakdown(field, a.query, limit=a.top)
        print("\nby %s:" % (b.get("label") or field), file=out)
        for bucket in b.get("buckets") or []:
            name = bucket.get("name")
            label = "%s (%s)" % (bucket["key"], name) if name else str(bucket["key"])
            share = 100.0 * bucket["count"] / c["total_found"] if c["total_found"] else 0.0
            print("  %10s  %5.1f %%  %s" % ("{:,}".format(bucket["count"]), share, label), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
