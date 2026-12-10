"""Value kinds, markers and the read guard of typed storage (spec 266, data-model.md).

One table, read by both sides: a writer asks `node_marker` / `rel_marker` whether a value needs a marker, and the
reader looks the marker up only for stored text that can carry one: `node_guard` is the test the node readers
(CY_TYPED_ID, CY_SORT_ID, CY_PROPS_MAP_T, Graph.KG.Cypher.TypedProps.GetT) make inside their ObjectScript, and
`rel_guard_sql` the SQL the translator puts in front of a relationship read, with `rel_guard` its Python twin (the unit
tests hold them to the table; the integration tests hold the SQL and the ObjectScript to the twins).

A value gets a marker only when 4.8.0's reading of its stored bytes answers another kind or value than was written.
Bytes carry the kind where they can (a node float a writer stores directly is a `$DOUBLE`, a relationship float a JSON
number spelled with a point or an exponent), so a node marker a direct writer sets is a string's (a string whose
text 4.8.0 reads as a boolean, a list, a map, or the empty string, or that begins with `$Char(1)`), a list's or a
map's holding NaN or an infinity (`L`, `M`: its text `[1.0, NaN]` is no JSON), or a non-finite float's (`F`,
typed_writes.node_mark). A node float the ledger applies is its FloatText (`repr`: `0.5`, `-0.0`, `1e+300`, `nan`, `inf`) with marker "F", the bytes 4.8.0's
ledger writes, so the guard also lets text of that shape through (`node_float_text`). On a relationship, a string with any of those texts or one
that spells a number (`0.95`, `1`; not `.95` or `1e20`) is marked "S", and a float NaN or infinity, stored as the JSON
string `"NAN"`, `"INF"` or `"-INF"` (which 4.8.0 reads as that string; t266-store's live check of v4.8.0), is marked
"F".
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, Optional, Tuple

#: The kinds and their one-letter spelling in the marker globals.
KIND_LETTERS = {
    "null": "Z",
    "boolean": "B",
    "integer": "I",
    "float": "F",
    "string": "S",
    "list": "L",
    "map": "M",
}
LETTER_KINDS = {v: k for k, v in KIND_LETTERS.items()}

#: Node text that 4.8.0 reads as another kind or value than the string it spells: whole texts, then first characters.
#: `$Char(0)` is how `rdf_props.val` holds '' (so the one-character string "\x00" has those bytes too).
NODE_MARKED_TEXTS = ("true", "false", "\x00")
NODE_MARKED_PREFIXES = ("[", "{", "\x01")
#: Node text a ledger-applied float (marker F) can be: `nan`, `inf`, `-inf`, or a digit after an optional "-" in text
#: holding a point or an "e" (every finite `repr`).
NODE_FLOAT_WORDS = ("nan", "inf", "-inf")

#: Relationship string leaves 4.8.0 reads as numbers: the spelling CY_RETYPE_MAP and CY_JSON_TYPE accept.
REL_NUMBER_RE = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")
#: The JSON strings that hold a relationship float NaN and the infinities (`_cypher_json_number`); 4.8.0 reads them as
#: strings, so the float carries the marker "F" and the string none.
REL_FLOAT_WORDS = {"NAN": math.nan, "INF": math.inf, "-INF": -math.inf}

#: A key the relationship guard can spell inside JSON text without escaping.
_PLAIN_KEY = re.compile(r"^[A-Za-z0-9_]+$")


def _no_json_constant(name: str):
    """NaN, Infinity and -Infinity, which Python's json reads and JSON (IRIS's %FromJSON, 4.8.0's readers) does not."""
    raise ValueError(name)


def _json_list_map(text: str) -> Optional[Any]:
    """The list or map `text` spells, as 4.8.0's readers decide it (prop_values.decode_json_list_map); else None."""
    if len(text) < 2 or (text[0], text[-1]) not in (("[", "]"), ("{", "}")):
        return None
    try:
        got = json.loads(text)
    except ValueError:
        return None
    return got if isinstance(got, (list, dict)) else None


def _kind_of(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "map"
    return "string"


# ---------------------------------------------------------------------------------------------------------------------
# Node values (rdf_props.val)
# ---------------------------------------------------------------------------------------------------------------------


def node_stored(kind: str, value: Any) -> Any:
    """What a 4.9.0 writer binds into `rdf_props.val`: an int an IRIS integer, a float a `$DOUBLE`, a boolean
    'true' / 'false', a list or map its JSON text, a string its text ('' as `$Char(0)`), null no row (None)."""
    if kind == "null":
        return None
    if kind == "boolean":
        return "true" if value else "false"
    if kind in ("list", "map"):
        return json.dumps(value)
    if kind == "string":
        return "\x00" if value == "" else value
    return value


def node_reading_480(stored: Any) -> Tuple[str, Any]:
    """The (kind, value) 4.8.0's `RETURN x.p` answers for stored bytes with no marker (data-model.md's first table)."""
    if stored is None:
        return "null", None
    if isinstance(stored, bool):
        raise TypeError("a node value is never stored as a Python bool")
    if isinstance(stored, (int, float)):
        return _kind_of(stored), stored
    if stored in ("true", "false"):
        return "boolean", stored == "true"
    if stored == "\x00":
        return "string", ""
    got = _json_list_map(stored)
    if got is not None:
        return _kind_of(got), got
    return "string", stored


def node_marker(kind: str, value: Any) -> Optional[str]:
    """The marker letter a node value is stored with, or None when its bytes read back as it is. A list or map holding
    NaN or an infinity is stored as text that is no JSON (`[1.0, NaN]`), which 4.8.0's readers answer as that string:
    it is marked L or M."""
    if kind in ("list", "map"):
        text = node_stored(kind, value)
        if "NaN" not in text and "Infinity" not in text:  # the write budget: no parse for a list without either word
            return None
        try:
            json.loads(text, parse_constant=_no_json_constant)
        except ValueError:
            return KIND_LETTERS[kind]
        return None
    if kind != "string":
        return None
    if value.startswith("\x01"):
        return "S"  # the table marks it: text a reader would otherwise take for a typed mark
    return None if node_reading_480(node_stored(kind, value)) == ("string", value) else "S"


def node_float_text(stored: str) -> bool:
    """Whether node text has the shape of a ledger-applied float's FloatText (`node_float_guard_os`'s Python twin)."""
    if stored in NODE_FLOAT_WORDS:
        return True
    digit = stored[1:2] if stored[:1] == "-" else stored[:1]
    return digit != "" and digit in "0123456789" and ("." in stored or "e" in stored)


#: Whether ObjectScript value `{v}` is text, at any length and either width ('' too); false for an integer, a decimal
#: and a $DOUBLE, which concatenation turns into their text. The second byte of `$ListBuild(v)` is its type only
#: while the item's header is one byte: a string of 255+ bytes has a longer header, whose second byte is its length.
#: Graph.KG.Cypher.TypedCmp.IsText is this text (tests/unit/test_266_listbuild_probe.py).
TEXT_OS = '($ListBuild({v}) = $ListBuild({v} _ ""))'
#: The `$ListBuild` type of `{v}`: 1 for text (TEXT_OS), else a number's type byte (4 and 5 an integer, 6 and 7 a
#: decimal, 8 and 9 a $DOUBLE), which a number's one-byte header always holds. TypedCmp.LBType is this text.
LB_TYPE_OS = '$Select($ListBuild({v}) = $ListBuild({v} _ ""): 1, 1: $ASCII($ListBuild({v}), 2))'
#: Whether text `{v}` spells a number, at any magnitude: an optional sign, digits with an optional fraction (or a fraction
#: alone) and an optional exponent. `$IsValidNum` answers 0 past IRIS's range (259 digits); a typed sort key reads
#: such text as the string it is (Graph.KG.Cypher.TypedCmp.SortKey kind "v", Exec's inline copies).
NUM_TEXT_OS = '({v}?.1(1"-",1"+")1(1.N.1(1".".N),1"."1.N).1(1(1"E",1"e").1(1"+",1"-")1.N))'
#: Whether `{v}` is plain text: a string other than '' whose typed key is "l" and its text, so that no other value
#: equals it but its marked-S twin (it starts with none of $Char(1), a digit, - + . space, P, [ or { and is none of
#: 'true', 'false', 'NaN'). Graph.KG.Cypher.Exec's Plain is this rule over a key list; GroupOf and Gen inline it for a
#: key list of one (tests/unit/test_266_group_fast_path.py).
PLAIN_TEXT_OS = ('(({v} \'= "") && ' + TEXT_OS + ' && \'($Char(1)_"0123456789-+. P[{{"[$Extract({v}))'
                 ' && ({v} \'= "true") && ({v} \'= "false") && ({v} \'= "NaN"))')


def node_float_guard_os(var: str) -> str:
    """The ObjectScript the node readers add to their guard for text `var`: `node_float_text`, and the bytes are text
    (an IRIS number spells its kind; TEXT_OS). No `'` or `?`: it goes into SQL function DDL."""
    return (f'((({var} = "nan") || ({var} = "inf") || ({var} = "-inf") || '
            f'(($Find("0123456789", $Extract({var}, 1 + ($Extract({var}) = "-"))) > 1) && '
            f'($Find({var}, ".") + $Find({var}, "e")))) && {TEXT_OS.format(v=var)})')


#: node_guard as a table on the first character of the text, for the native executor's $Case spelling
#: (`node_guard_case_os`): (first character, condition), where the condition is "all" (admitted), ("is", text) (the
#: text itself), "minus" (-inf, or FloatText after a -) or "digit" (FloatText starting with a digit, every other first
#: character). The float conditions hold only for string text, as `node_float_guard_os`'s last part says.
NODE_GUARD_FIRST = (("", "all"), ("[", "all"), ("{", "all"), ("\x01", "all"), ("\x00", ("is", "\x00")),
                    ("t", ("is", "true")), ("f", ("is", "false")), ("n", ("is", "nan")), ("i", ("is", "inf")),
                    ("-", "minus"))


def node_guard_case(stored: Any) -> bool:
    """`node_guard` decided by `NODE_GUARD_FIRST`: the Python twin of `node_guard_case_os`."""
    if not isinstance(stored, str):
        return False
    first = stored[:1]
    cond = dict(NODE_GUARD_FIRST).get(first, "digit")
    has_float = "." in stored or "e" in stored
    if cond == "all":
        return True
    if cond == "minus":
        return stored == "-inf" or (stored[1:2] != "" and stored[1:2] in "0123456789" and has_float)
    if cond == "digit":
        return first != "" and first in "0123456789" and has_float
    return stored == cond[1]


def _guard_case_label(first: str) -> str:
    return {"\x00": "$Char(0)", "\x01": "$Char(1)"}.get(first, f'"{first}"')


def node_guard_case_os(var: str) -> str:
    """`node_guard` for string text `var` as one ObjectScript $Case on its first character (`NODE_GUARD_FIRST`), the
    native executor's spelling: a first character no marked text starts with decides in one comparison. Equal to the
    node readers' chain (`node_float_guard_os` and the texts and prefixes before it) on every text."""
    text = TEXT_OS.format(v=var)
    has_float = f'($Find({var}, ".") + $Find({var}, "e"))'

    def digit(pos: int) -> str:
        return f'($Find("0123456789", $Extract({var}{", " + str(pos) if pos > 1 else ""})) > 1)'

    parts = []
    for first, cond in NODE_GUARD_FIRST:
        if cond == "all":
            body = "1"
        elif cond == "minus":
            body = f'((({var} = "-inf") || ({digit(2)} && {has_float})) && {text})'
        else:
            body = f"({var} = {_guard_case_label(cond[1])})"
        parts.append(f"{_guard_case_label(first)}: {body}")
    parts.append(f": ({digit(1)} && {has_float} && {text})")
    return f"$Case($Extract({var}), {', '.join(parts)})"


def node_guard(stored: Any) -> bool:
    """Whether stored node bytes can carry a marker: the test each node reader makes before its marker lookup."""
    if not isinstance(stored, str):
        return False
    return stored in NODE_MARKED_TEXTS or stored[:1] in NODE_MARKED_PREFIXES or node_float_text(stored)


# ---------------------------------------------------------------------------------------------------------------------
# Relationship leaves (rdf_edges.qualifiers)
# ---------------------------------------------------------------------------------------------------------------------


def node_value_sql(schema: str, typed: bool) -> str:
    """The SQL an engine read of one rdf_props row's value selects (FROM the table, no alias): the row's typed read
    (CY_TYPED_ID of its %ID, the value marked with its marker's kind) on a typed namespace, else CY_TYPED(val)."""
    return f"{schema}.CY_TYPED_ID(%ID)" if typed else f"{schema}.CY_TYPED(val)"


def rel_stored(kind: str, value: Any) -> str:
    """The JSON text of the leaf a 4.9.0 writer stores: an integer a JSON integer, a float a JSON number with a point or
    an exponent (`repr`), NaN and the infinities the strings "NAN", "INF", "-INF", anything else its JSON."""
    if kind == "float":
        if math.isnan(value):
            return '"NAN"'
        if math.isinf(value):
            return '"INF"' if value > 0 else '"-INF"'
        return repr(float(value))
    return json.dumps(value)


def rel_reading_480(leaf: str) -> Tuple[str, Any]:
    """The (kind, value) 4.8.0 answers for a relationship leaf's JSON with no marker (data-model.md)."""
    got = json.loads(leaf)
    if not isinstance(got, str):
        if isinstance(got, (int, float)) and not isinstance(got, bool):
            spelled_float = any(c in leaf for c in ".eE")
            return ("float", float(got)) if spelled_float else ("integer", int(got))
        return _kind_of(got), got
    if REL_NUMBER_RE.match(got):
        return ("float", float(got)) if "." in got else ("integer", int(got))
    if got in ("true", "false"):
        return "boolean", got == "true"
    if got == "\x00":
        return "string", ""
    lm = _json_list_map(got)
    if lm is not None:
        return _kind_of(lm), lm
    return "string", got


def rel_marker(kind: str, value: Any) -> Optional[str]:
    """The marker letter a relationship leaf is stored with, or None when its JSON reads back as it is."""
    if kind == "float" and not math.isfinite(value):
        return "F"
    if kind != "string":
        return None
    if node_marker("string", value) is not None or REL_NUMBER_RE.match(value):
        return "S"
    return None


def rel_write(quals: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """What a 4.9.0 relationship writer stores for properties `quals`: ``(leaves, marks)``, the leaves to serialize
    with `json.dumps` (which spells each as `rel_stored` does) and the row marker's overrides ``{leaf: letter}``.

    A None value is no leaf (storing null removes a property). NaN and the infinities are the strings "NAN", "INF",
    "-INF" with marker "F"; a string 4.8.0 reads as another kind has marker "S"; every other value is stored as given.
    A NaN or infinity inside a list or map is left as it is, for the caller's `json.dumps(allow_nan=False)` to refuse:
    JSON cannot spell it, and a marker types a whole leaf."""
    leaves: Dict[str, Any] = {}
    marks: Dict[str, str] = {}
    for k, v in quals.items():
        if v is None:
            continue
        kind = _kind_of(v)
        if kind == "float" and not math.isfinite(v):
            leaves[k] = json.loads(rel_stored(kind, v))
        else:
            leaves[k] = v
        mark = rel_marker(kind, v) if kind != "string" or isinstance(v, str) else None
        if mark:
            marks[k] = mark
    return leaves, marks


def rel_marked_text(marked: Optional[str]) -> Optional[str]:
    """The marker letter `CY_RPROP_T`'s answer for a string leaf says it has: "S", "F", or None for none."""
    if marked and marked[:1] == "\x01":
        return {"S": "S", "D": "F"}.get(marked[1:2])
    return None


def _leaf_openers(key: str) -> Tuple[str, str]:
    """The texts that open a string leaf `key` in compact (`%ToJSON`) and spaced (`json.dumps`) JSON."""
    return f'"{key}":"', f'"{key}": "'


def rel_guard(qualifiers: str, key: str) -> bool:
    """The Python twin of `rel_guard_sql`: whether leaf `key` of the qualifiers JSON can be a marked string (it is a
    JSON string; the guard does not read inside it)."""
    if not _PLAIN_KEY.match(key):
        return True
    return any(o in qualifiers for o in _leaf_openers(key))


def rel_guard_sql(col: str, key: str) -> Optional[str]:
    """SQL true when leaf `key` of qualifiers `col` is a JSON string (`rel_guard`); None for a key JSON would escape,
    for which the translator reads every row through the typed function."""
    if not _PLAIN_KEY.match(key):
        return None
    compact, spaced = _leaf_openers(key)
    exact = f"%EXACT({col})"
    return f"({exact} [ '{compact}' OR {exact} [ '{spaced}')"
