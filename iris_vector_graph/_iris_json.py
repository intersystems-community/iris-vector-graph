"""JSON text from ObjectScript, read as JSON.

ObjectScript writes a number between -1 and 1 without its leading zero (0.5 as ``.5``, -0.5 as ``-.5``), which is
not JSON. A server method that builds JSON by concatenation can hand such a number to Python; the readers here put
the 0 back. Only numbers are changed: a string literal, such as a stored node id ``part:.5``, is copied as it is
(4.9.0: the rewrite ran over the whole text and answered ``part:0.5``).
"""

from __future__ import annotations

import json
import re

# A JSON string literal (copied as is), or a bare decimal in a value position: after ":", "[" or "," and any
# whitespace, an optional minus, then "." and a digit.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|(?<=[:\[,])(\s*-?)\.(?=\d)')


def _fix(match: re.Match) -> str:
    lead = match.group(1)
    return match.group(0) if lead is None else lead + "0."


def repair_iris_json(text: str) -> str:
    """``text`` with a 0 put before each bare decimal number; string literals untouched."""
    return _TOKEN.sub(_fix, text)


def loads_iris_json(text):
    """``json.loads`` of ObjectScript-built JSON text, after `repair_iris_json`."""
    return json.loads(repair_iris_json(str(text)))
