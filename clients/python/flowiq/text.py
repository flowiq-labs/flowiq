"""Text that strangers wrote.

A title, a banner or a name in a result was chosen by whoever runs the service. Printed
raw it can move the cursor, recolour the screen or reverse the line it is on, so anything
shown to a person goes through here first.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

# C1 controls, the soft hyphen, zero-width and direction marks, unpaired surrogates and the
# invisible "tag" letters. C0 controls are separate: json.dumps already escapes those.
_HIDDEN = (
    "\x7f-\x9f\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff"
    "\U000e0000-\U000e007f"
)
_CONTROL = re.compile("[\x00-\x1f" + _HIDDEN + "]")
_JSON_UNSAFE = re.compile("[" + _HIDDEN + "]")


def one_line(text: str) -> str:
    """text as a single printable line."""
    return _CONTROL.sub(lambda m: " " if m.group() in "\t\r\n" else "", text).strip()


def _escape(m: "re.Match[str]") -> str:
    c = ord(m.group())
    if c > 0xFFFF:
        c -= 0x10000
        return "\\u%04x\\u%04x" % (0xD800 + (c >> 10), 0xDC00 + (c & 0x3FF))
    return "\\u%04x" % c


def dumps(value: Any, indent: Optional[int] = None, compact: bool = False) -> str:
    """JSON that keeps readable letters and escapes what a terminal would act on."""
    separators = (",", ":") if compact else None
    text = json.dumps(value, ensure_ascii=False, indent=indent, separators=separators)
    return _JSON_UNSAFE.sub(_escape, text)


def spreadsheet_safe(text: str) -> str:
    """A leading = + - @ (or a tab or a return) is a formula to a spreadsheet. The server's
    own CSV export writes the same apostrophe."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
