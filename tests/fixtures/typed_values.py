"""The value kinds of spec 266 (Edge Cases, T002), each with the answer openCypher gives when it is stored as a
property and read back.

``CASES`` are the values a test writes. ``ORACLE`` is read from ``typed_values_oracle.json`` beside this file: for
every case, the kind and the value openCypher answers for ``RETURN x.p`` after the value was stored in ``x.p``,
with the TCK scenario or Neo4j rule it comes from. The oracle file is written by hand from those sources; nothing in
it was taken from IVG's output, and no code here computes an expected answer from IVG.

Kinds are spelled as spec 266 spells them: ``null``, ``boolean``, ``integer``, ``float``, ``string``, ``list``,
``map``.

Neo4j refuses some of these as property values (a map, a nested list, a list of mixed kinds: TCK
``clauses/set/Set1.feature`` [10], InvalidPropertyType). IVG stores them; for those cases the oracle is openCypher's
value semantics for the value as written (TCK ``expressions/literals/Literals7.feature`` and ``Literals8.feature``)
and the oracle entry says ``"neo4j_property": "refused"``.

    from tests.fixtures.typed_values import CASES, ORACLE, check_answer
    check_answer(got, ORACLE["str_true"])   # raises TypeMismatch naming what differs
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ORACLE_PATH = Path(__file__).with_name("typed_values_oracle.json")

KINDS = ("null", "boolean", "integer", "float", "string", "list", "map")


@dataclass(frozen=True)
class Case:
    """One value to store. ``id`` is a test id; ``value`` the Python value a writer is given."""

    id: str
    value: Any
    note: str = ""


_FORTY = "abcdefghij" * 4
_FORTY_LIST = "[" + ", ".join(["1"] * 12 + ["22"]) + "]"  # 40 characters of text that parses as a JSON list
assert len(_FORTY) == 40 and len(_FORTY_LIST) == 40
#: Strings of 255+ bytes, whose $ListBuild header is $Char(0) and the length: its second byte is the length's low byte,
#: (length + 1) mod 256, which a probe of that byte alone read as a type: 263 characters as a $DOUBLE (8), 259 as an
#: integer (4); 132 16-bit characters (264 bytes) as a $DOUBLE (9). Two of 263 differ in their last character only.
LONG_263_A = "a" * 262 + "1"
LONG_263_B = "a" * 262 + "2"
LONG_259_DIGITS = "1" * 259
LONG_132_WIDE = "\u0401" * 131 + "1"
assert len(LONG_263_A) == len(LONG_263_B) == 263 and len(LONG_259_DIGITS) == 259 and len(LONG_132_WIDE) == 132

CASES: Tuple[Case, ...] = (
    # strings that spell another kind, or a mark (spec Edge Cases; data-model.md "strings that get the marker S")
    Case("str_true", "true", "spells the boolean true"),
    Case("str_false", "false", "spells the boolean false"),
    Case("str_list", "[1, 2]", "spells a list"),
    Case("str_map", '{"a": 1}', "spells a map"),
    Case("str_nul", "\u0000", "the one-character string NUL, 4.8.0's stored form of ''"),
    Case("str_empty", "", "the empty string"),
    Case("str_0_95", "0.95", "spells a float"),
    Case("str_dot95", ".95", "spells a float without integer digits"),
    Case("str_inf", "inf", "spells an infinity to a number filter (KNOWN_ISSUES line 425)"),
    Case("str_p1d", "P1D", "spells a duration"),
    Case("str_1", "1", "a pre-4.1.0 boolean spelling (FR-012)"),
    Case("str_True", "True", "a pre-4.1.0 boolean spelling (FR-012)"),
    Case("str_char1", "\u0001N5", "starts with $Char(1), today's in-row mark (prop_values.py clause 1)"),
    Case("str_40", _FORTY, "40 characters: CY_TYPED never marks a string this long"),
    Case("str_40_list", _FORTY_LIST, "40 characters that parse as a JSON list"),
    # numbers
    Case("int_1", 1),
    Case("float_1_0", 1.0, "a float whose text equals an integer"),
    Case("float_0_95", 0.95),
    Case("float_1e20", 1e20),
    Case("float_1e_07", 1e-07),
    Case("float_neg0", -0.0),
    Case("float_nan", float("nan")),
    Case("float_inf", float("inf")),
    Case("float_ninf", float("-inf")),
    # booleans and null
    Case("bool_true", True),
    Case("bool_false", False),
    Case("null", None, "storing null removes the property"),
    # lists and maps
    Case("list_12", [1, 2]),
    Case("list_empty", []),
    Case("list_nested", [[1, 2], [3]]),
    Case("list_nan", [1.0, float("nan")], "a list holding NaN, which JSON cannot spell"),
    Case("map_a1", {"a": 1}),
    Case("map_empty", {}),
    Case("map_nested", {"a": {"b": [1, 2]}}),
)

#: Strings of 255+ bytes (spec 266: the $ListBuild type probe). Apart from CASES: an id built from a value, or a value
#: used as an endpoint id, cannot hold them; the filter matrix (tests/e2e/typed266_filters.py) writes them with CASES.
LONG_CASES: Tuple[Case, ...] = (
    Case("str_263_a", LONG_263_A, "263 characters: a $ListBuild type probe of its second byte reads a $DOUBLE"),
    Case("str_263_b", LONG_263_B, "str_263_a but its last character: never equal to it"),
    Case("str_259_digits", LONG_259_DIGITS, "259 digits: text that spells a number, read by a type probe as an integer"),
    Case("str_132_wide", LONG_132_WIDE, "132 16-bit characters (264 bytes): read by a type probe as a $DOUBLE"),
)

CASE_BY_ID: Dict[str, Case] = {c.id: c for c in CASES + LONG_CASES}
assert len(CASE_BY_ID) == len(CASES) + len(LONG_CASES), "duplicate case id"


@dataclass(frozen=True)
class Oracle:
    """openCypher's answer for one case: ``kind`` and ``value`` of ``RETURN x.p``; ``present`` is whether
    ``properties(x)`` holds the key; ``source`` the TCK scenario or Neo4j rule."""

    id: str
    kind: str
    value: Any
    present: bool
    neo4j_property: str
    source: str


class TypeMismatch(AssertionError):
    """A read answered another value or another kind than openCypher. The matrices' strict xfails name this
    exception (``raises=TypeMismatch``), so a setup error or a refused query is never counted as the expected
    failure."""


def _decode(v: Any) -> Any:
    """The oracle file's value encoding: plain JSON, except ``{"$float": "nan" | "inf" | "-inf" | "-0.0"}``."""
    if isinstance(v, dict):
        if set(v) == {"$float"}:
            return float(v["$float"])
        return {k: _decode(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_decode(x) for x in v]
    return v


def load_oracle(path: Path = ORACLE_PATH) -> Dict[str, Oracle]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for case_id, entry in raw["cases"].items():
        out[case_id] = Oracle(
            id=case_id,
            kind=entry["kind"],
            value=_decode(entry["value"]),
            present=entry["present"],
            neo4j_property=entry["neo4j_property"],
            source=entry["source"],
        )
    return out


ORACLE: Dict[str, Oracle] = load_oracle()


def kind_of(v: Any) -> str:
    """The openCypher kind of a Python value as the drivers hand it back (``bool`` before ``int``)."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "string"
    if isinstance(v, (list, tuple)):
        return "list"
    if isinstance(v, dict):
        return "map"
    return type(v).__name__


def _same(got: Any, want: Any, path: str) -> Optional[str]:
    """None when ``got`` is ``want`` in kind and value (floats by value, NaN equal to NaN, ``-0.0`` equal to ``0.0``
    as the TCK compares them: Literals5 [9]); else what differs."""
    gk, wk = kind_of(got), kind_of(want)
    if gk != wk:
        return f"{path}: kind {gk} ({got!r}), openCypher answers {wk} ({want!r})"
    if wk == "float":
        if math.isnan(want):
            return None if math.isnan(got) else f"{path}: {got!r}, openCypher answers NaN"
        return None if got == want else f"{path}: {got!r}, openCypher answers {want!r}"
    if wk == "list":
        if len(got) != len(want):
            return f"{path}: list {got!r}, openCypher answers {want!r}"
        for i, (g, w) in enumerate(zip(got, want)):
            why = _same(g, w, f"{path}[{i}]")
            if why:
                return why
        return None
    if wk == "map":
        if set(got) != set(want):
            return f"{path}: map keys {sorted(got)}, openCypher answers {sorted(want)}"
        for k in want:
            why = _same(got[k], want[k], f"{path}.{k}")
            if why:
                return why
        return None
    return None if got == want else f"{path}: {got!r}, openCypher answers {want!r}"


def mismatch(got: Any, oracle: Oracle) -> Optional[str]:
    """What differs between a read and openCypher's answer, or None."""
    return _same(got, oracle.value, oracle.id)


def check_answer(got: Any, oracle: Oracle, where: str = "") -> None:
    """Raise :class:`TypeMismatch` when ``got`` is not openCypher's answer."""
    why = mismatch(got, oracle)
    if why:
        raise TypeMismatch(f"{where}: {why}" if where else why)
