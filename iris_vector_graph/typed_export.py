"""Spec 266: a value's kind in an NDJSON export (contracts/python-api.md, "Exports and snapshots").

``export_graph_ndjson`` writes a value whose stored form carries a type marker (its kind differs from what 4.8.0 reads
from its bytes, data-model.md) as ``{"$ivg_type": kind, "value": json}``, and every other value as it is, so an export
of 4.8.0-era data is 4.8.0's bytes. A map whose keys are exactly ``$ivg_type`` and ``value`` is always wrapped, so a
user's map is never read as a wrapper. JSON has no NaN or infinity, so a value that is or holds one is always
wrapped: a float as the string ``"NaN"``, ``"Infinity"`` or ``"-Infinity"``, a list or map as its JSON text
(``"[1.0, NaN]"``), and every line is JSON (data-model.md, "The NDJSON wire form").

``import_graph_ndjson`` reads both forms. A plain node value is written as it is. A plain relationship string is read
as 4.8.0 reads an unmarked leaf (``typed_kinds.rel_reading_480``: ``"1"`` is the integer 1), so a 4.8.0 file, whose
qualifiers are the stored JSON, reads after the import as it read where it came from.
"""

from __future__ import annotations

import json
import math
from typing import Any, Optional

from iris_vector_graph.typed_kinds import LETTER_KINDS, REL_FLOAT_WORDS, rel_reading_480

TYPE_KEY = "$ivg_type"
WRAPPER_KEYS = frozenset((TYPE_KEY, "value"))
KINDS = frozenset(("null", "boolean", "integer", "float", "string", "list", "map"))
_NONFINITE = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}


def _looks_wrapped(v: Any) -> bool:
    return isinstance(v, dict) and set(v) == WRAPPER_KEYS


def _wire(v: Any) -> Any:
    if not isinstance(v, float) or math.isfinite(v):
        return v
    if math.isnan(v):
        return "NaN"
    return "Infinity" if v > 0 else "-Infinity"


def _holds_nonfinite(v: Any) -> bool:
    if isinstance(v, float):
        return not math.isfinite(v)
    if isinstance(v, dict):
        return any(_holds_nonfinite(x) for x in v.values())
    return isinstance(v, list) and any(_holds_nonfinite(x) for x in v)


def export_value(value: Any, letter: Optional[str]) -> Any:
    """The NDJSON form of a value read with its kind: wrapped when it has a marker (`letter`, data-model.md's kind
    letter), is a map that looks like a wrapper, or holds NaN or an infinity, else `value` itself. JSON has no NaN:
    a non-finite float is the wrapper's string ``"NaN"``, ``"Infinity"`` or ``"-Infinity"``, and a list or map holding
    one is its JSON text as Python's json writes it (``"[1.0, NaN]"``), so every line is JSON."""
    if isinstance(value, (list, dict)) and _holds_nonfinite(value):
        return {TYPE_KEY: "list" if isinstance(value, list) else "map", "value": json.dumps(value)}
    if letter:
        return {TYPE_KEY: LETTER_KINDS.get(letter, letter), "value": _wire(value)}
    if _looks_wrapped(value):
        return {TYPE_KEY: "map", "value": value}
    if isinstance(value, float) and not math.isfinite(value):
        return {TYPE_KEY: "float", "value": _wire(value)}
    return value


def export_rel_value(leaf: Any, letter: Optional[str]) -> Any:
    """:func:`export_value` of a relationship leaf as stored: a leaf marked ``F`` is the JSON string ``"NAN"``,
    ``"INF"`` or ``"-INF"`` (data-model.md), exported as the float it is."""
    if letter == "F" and isinstance(leaf, str):
        leaf = REL_FLOAT_WORDS.get(leaf, leaf)
        if isinstance(leaf, str):
            leaf = float(leaf)
    return export_value(leaf, letter)


def _unwrap(wire: Any):
    """``(True, value)`` for a wrapper of a known kind, else ``(False, wire)``."""
    if not (_looks_wrapped(wire) and wire[TYPE_KEY] in KINDS):
        return False, wire
    kind, v = wire[TYPE_KEY], wire["value"]
    if kind == "float":
        return True, _NONFINITE[v] if isinstance(v, str) and v in _NONFINITE else float(v)
    if kind == "integer":
        return True, int(v)
    if kind == "string":
        return True, v if isinstance(v, str) else json.dumps(v)
    if kind == "null":
        return True, None
    if kind in ("list", "map") and isinstance(v, str):
        # a list or map holding NaN or an infinity: its JSON text, which Python's json reads with them
        try:
            got = json.loads(v)
        except ValueError as exc:
            raise ValueError(f"a {kind} wrapper holds {v[:200]!r}, which is no JSON text: {exc}") from None
        if not isinstance(got, list if kind == "list" else dict):
            raise ValueError(f"a {kind} wrapper holds the text of a {type(got).__name__}: {v[:200]!r}")
        return True, got
    return True, v


def import_node_value(wire: Any) -> Any:
    """A node property value from an NDJSON line."""
    return _unwrap(wire)[1]


def import_rel_value(wire: Any) -> Any:
    """A relationship property value from an NDJSON line: a plain string as 4.8.0 reads that leaf unmarked."""
    wrapped, v = _unwrap(wire)
    if not wrapped and isinstance(v, str):
        return rel_reading_480(json.dumps(v))[1]
    return v
