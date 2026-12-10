"""4.6.0 R307, 4.9.0 spec 266: the documented answer for every (store, writer, value, reader) cell of the value matrix.

Each answer comes from the documentation (docs/USER_GUIDE.md, CHANGELOG.md), cited by a phrase that
tests/unit/test_460_r307_value_spec.py finds in that file; where the documentation says nothing, the answer is
openCypher's, and the cell's source says so (OPENCYPHER). Nothing here is read from IVG's output.

From 4.9.0 (spec 266) every value IVG writes is stored with its type, so every cell answers openCypher's value and
type: a string reads, filters, sorts and adds as a string (`'true'`, `'[1, 2]'`, `'0.95'`, `'P1D'`, `"\x00"`), a
relationship number a Cypher write stores is a number with its float type (`1.0`, `1e+20`, NaN, the infinities), and
a node NaN or infinity the Python API writes is the float (spec 266 FR-001; integration stores the API's as its text,
an open item, so those cells fail until it is fixed). The matrix writes every value with this checkout, so no cell has
an untyped value written before the upgrade, the one case where 4.9.0 keeps 4.8.0's reading (FR-017).

What is left of IVG's own rules, each a KNOWN_ISSUES entry outside spec 266: a map or nested-list literal is no
property (TypeError, as in openCypher), a list predicate over a node's stored NaN fails, an UNWIND of a collected list
hands a boolean, '' and NaN on wrongly (JSON_TABLE), so those cells are left out. Temporal values stay ISO 8601 text
(spec 266, Out of Scope) and sort by their temporal order; durations sort by length (openCypher CIP2015-08-06-date-time;
the TCK has no scenario).
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

from tests.oracle.values import VALUES, Value

# ── citations ──────────────────────────────────────────────────────────────────────────────────────────────────────
#: name -> (file, phrase). The phrase is matched with runs of whitespace collapsed (the docs wrap at 120 columns).
CITATIONS = {
    "node_api_typed": (
        "CHANGELOG.md",
        "`create_node`, `store_node`, `bulk_create_nodes` (both its paths) and the other Python writers store a number "
        "as a Cypher write stores it",
    ),
    "node_cypher_typed": (
        "docs/USER_GUIDE.md",
        "a Cypher `CREATE` or `SET` stores a number as a number",
    ),
    "whole_float_point": (
        "CHANGELOG.md",
        "A native read of a stored whole float keeps its point",
    ),
    "rel_typed": ("docs/USER_GUIDE.md", "A relationship property comes back with its type"),
    "rel_list": ("CHANGELOG.md", "A list-valued relationship property is stored as a JSON list."),
    "rel_empty_string": ("CHANGELOG.md", "An empty-string relationship property reads as the empty string"),
    "varlen_rel_typed": (
        "CHANGELOG.md",
        "Variable-length relationship lists read stored numbers and booleans with their type.",
    ),
    "list_types": ("CHANGELOG.md", "A list's elements keep their types."),
    # spec 266 (4.9.0)
    "typed_string": (
        "CHANGELOG.md",
        "Every reader answers the string: `RETURN x.p`, `get_node()`, `properties(x)`, a whole node or relationship, "
        "`collect()`, a `WITH` column, list and map elements, REST, Bolt and GraphQL.",
    ),
    "rel_cypher_number": (
        "CHANGELOG.md",
        "4.9.0 stores a JSON number, spelled as written (`1.0`, `1e+20`, `1e-07`), with its sign (`-0.0`); NaN and the "
        "infinities are stored as `\"NAN\"`, `\"INF\"` and `\"-INF\"` with a marker and read back as NaN and the "
        "infinities.",
    ),
    "typed_ops": (
        "CHANGELOG.md",
        "read a stored string as a string, on nodes and relationships: `ORDER BY` sorts `'10'` before `'9'`, and over "
        "a stored `'7'` `x.p + 1` answers `'71'`",
    ),
    "edge_qualifier_not_finite": (
        "CHANGELOG.md",
        "`create_edge` and `store_edge` refuse a NaN or infinite qualifier with `ValueError`",
    ),
    "predicate_nan_fails": (
        "docs/KNOWN_ISSUES.md",
        "over a list built from a node property holding NaN or an infinity a Cypher write stored (`any(e IN [n.p] "
        "WHERE ...)`, `all(...)`, `none(...)`, `single(...)`), the query fails with SQLCODE -400 (`Parsing error`).",
    ),
    "order_duration_text": (
        "CHANGELOG.md",
        "Only a well-formed ISO 8601 duration (`P1D`, `PT1H30M`) sorts as one now",
    ),
    "ndjson_plain_string_480": (
        "CHANGELOG.md",
        "The import reads a plain relationship string in a `\"kind\"`-line file as 4.8.0 did (`\"1\"` is the integer 1)",
    ),
}
#: The answer where the documentation says nothing: openCypher's (Cypher 9 and the TCK).
OPENCYPHER = "openCypher (docs silent)"


@dataclass(frozen=True)
class Expect:
    """One cell's documented answer: `value` with its Python type, and where the answer comes from."""

    value: Any
    source: str


# ── stores, writers, readers ───────────────────────────────────────────────────────────────────────────────────────
#: writer -> the class whose stored form it shares
NODE_WRITERS = {
    "api_create": "api",       # create_node(properties=...)
    "api_bulk": "api",         # bulk_create_nodes([...])
    "ndjson": "api",           # import_graph_ndjson, a node line (create_node after a JSON round trip)
    "cy_create": "cypher",     # CREATE (:L {p: <literal>})
    "cy_create_p": "cypher",   # CREATE (:L {p: $v})
    "cy_set": "cypher",        # SET n.p = <literal>
    "cy_set_p": "cypher",      # SET n.p = $v
    "cy_merge": "cypher",      # MERGE (:L {id: ..., p: <literal>})
}
REL_WRITERS = {
    "api_edge": "api",           # create_edge(qualifiers=...)
    "ndjson_edge": "api",        # import_graph_ndjson, an edge line (create_edge after a JSON round trip)
    "cy_create": "cy_create",    # MATCH (a), (b) CREATE (a)-[:R {p: <literal>}]->(b)
    "cy_create_p": "cy_create",  # ... {p: $v}
    "cy_merge": "cy_create",     # MATCH (a), (b) MERGE (a)-[:R {p: <literal>}]->(b)
    "cy_set": "cy_set",          # SET r.p = <literal>
    "cy_set_p": "cy_set_p",      # SET r.p = $v
}
WRITERS = {"node": NODE_WRITERS, "rel": REL_WRITERS}
LITERAL_WRITERS = {"cy_create", "cy_set", "cy_merge"}
PARAM_WRITERS = {"cy_create_p", "cy_set_p"}

#: reader -> (stores it applies to, value groups it applies to, or None for every group)
_SCALAR = {"int", "float", "numstr", "pdurstr", "pstr", "str", "spelled", "dur", "date", "bool"}
READERS = {
    "get_node": ({"node"}, None),          # engine.get_node(id)["p"]
    "ret": ({"node", "rel"}, None),        # RETURN x.p
    "with": ({"node", "rel"}, None),       # WITH x.p AS v RETURN v
    "collect": ({"node", "rel"}, None),    # RETURN collect(x.p)[0], grouped by writer and value
    # WITH i, collect(x.p) AS c UNWIND c AS e RETURN i, e (4.6.0 R310). Not a boolean or '' (JSON_TABLE hands them on as
    # 1 / 0 and null), NaN or an infinity (JSON_TABLE's JSON has none): KNOWN_ISSUES; nor a list or map (an UNWIND of a
    # one-element list of a list iterates the inner one, R255). A string that spells another kind is a string (4.9.0)
    "unwind": ({"node", "rel"}, _SCALAR - {"bool"}),
    "distinct": ({"node", "rel"}, None),   # RETURN DISTINCT x.k, x.w, x.p
    "minmax": ({"node", "rel"}, _SCALAR - {"dur", "date"}),  # min(x.p), max(x.p) per writer and value
    "mapproj": ({"node", "rel"}, None),    # RETURN x {.p}
    # RETURN [x.p], {k: x.p}, [x.p, [x.p]]: the value inside list and map expressions, answered as Python values
    # (4.6.0 R311: execute_cypher answered their JSON text)
    "retexpr": ({"node", "rel"}, None),
    "whole": ({"node", "rel"}, None),      # RETURN x
    "varlen": ({"node", "rel"}, None),     # a *1..1 read: the target node's n.p, or the relationship list's props
    "varlen_comp": ({"rel"}, None),        # [x IN rs | x.p][0] over a *1..1 relationship list
    "props": ({"node", "rel"}, None),      # RETURN properties(x).p  (properties(x) reads as its own family)
    "tostring": ({"node", "rel"}, _SCALAR),
    # a boolean + 1 is a TypeError that fails the whole query; a string that spells one concatenates (4.9.0)
    "arith": ({"node", "rel"}, {"int", "float", "numstr", "pdurstr", "pstr", "str", "spelled"}),
    "any_beside": ({"node", "rel"}, None),  # RETURN x.k, any(e IN [x.p] WHERE e IS NOT NULL)
    "list_fns": ({"node", "rel"}, {"list"}),
    "size_str": ({"node", "rel"}, {"str", "pstr", "pdurstr", "numstr", "spelled"}),
    "eq_param": ({"node", "rel"}, None),    # WHERE x.p = $v
    "eq_lit": ({"node", "rel"}, None),      # WHERE x.p = <literal>
    "ge_param": ({"node", "rel"}, {"int", "float", "numstr", "pdurstr", "pstr", "str", "spelled", "bool"}),
    "gt_param": ({"node", "rel"}, {"int", "float", "numstr", "pdurstr", "pstr", "str", "spelled", "bool"}),
}
#: spec 266 FR-023: an NDJSON edge line's plain string imports as 4.8.0 read that leaf (`ndjson_plain_string_480`). The
#: matrix's strings 4.8.0 read as another value, with that value. Those cells hold no string, so no reader of the matrix
#: applies to them (they carry the group tag NDJSON_480_GROUP); test_an_ndjson_edge_plain_string_reads_as_4_8_0_read_it
#: pins their reading.
NDJSON_EDGE_480 = {"s7": 7, "s095": 0.95, "s10": 1.0, "strue": True, "sfalse": False, "snul": "", "sjson": {"a": 1},
                   "slist": [1, 2]}
NDJSON_480_GROUP = "ndjson480"


def imports_as_480(store: str, writer: str, v: Value) -> bool:
    """Whether the cell's value is a plain string that an NDJSON edge line imports as another value (FR-023)."""
    return store == "rel" and writer == "ndjson_edge" and v.key in NDJSON_EDGE_480


#: ORDER BY groups: name -> value groups sorted together
ORDER_GROUPS = {
    "num": {"int", "float"},
    "numstr": {"numstr"},
    "pdurstr": {"pdurstr"},
    "str": {"str", "pstr"},
    "dur": {"dur"},
    "date": {"date"},
    "bool": {"bool"},
    "list": {"list"},
}


def same(got: Any, want: Any) -> bool:
    """Equal with the same Python type all the way down (1, 1.0 and True are three answers; NaN equals NaN)."""
    if type(got) is not type(want):
        return False
    if isinstance(want, float):
        return (math.isnan(got) and math.isnan(want)) or got == want
    if isinstance(want, list):
        return len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))
    if isinstance(want, dict):
        return got.keys() == want.keys() and all(same(got[k], want[k]) for k in want)
    return got == want


def writes(store: str, writer: str, v: Value) -> bool:
    """Whether `writer` can write `v` at all: a literal writer needs a Cypher literal, every other one a Python value."""
    if writer in LITERAL_WRITERS:
        return v.literal_writable
    return v.api_writable


#: A Cypher property holds a scalar or a list of scalars: a map literal, or a list literal holding a list or a map, is
#: a TypeError (TCK Set1 [10], InvalidPropertyType; IVG's _check_property_value_type for SET). A map or nested list
#: passed as a parameter is stored as JSON (translator.py's existing contract for `SET n.p = $map`).
NOT_A_PROPERTY = {"m1", "mnest", "lnest"}


def write_error(store: str, writer: str, v: Value) -> Optional[Expect]:
    """The exception a write raises, by its class name, or None when the write succeeds."""
    rel_between_matched = store == "rel" and writer in ("cy_create", "cy_merge")
    if writer in LITERAL_WRITERS and v.key in NOT_A_PROPERTY:
        if rel_between_matched:
            # KNOWN_ISSUES: between matched nodes "A literal (a list or a map too) ... are stored"
            return None
        return Expect("TypeError", OPENCYPHER)
    if store == "rel" and writer_class(store, writer) == "api" and isinstance(v.py, float) and not math.isfinite(v.py):
        # create_edge's qualifiers are JSON, which has no NaN or infinity; refused as 4.8.0 refused it (a Cypher write
        # stores one, rel_cypher_number)
        return Expect("ValueError", "edge_qualifier_not_finite")
    return None


def applies(store: str, reader: str, v: Value, writer: Optional[str] = None) -> bool:
    """Whether `reader` has a documented answer for `v` (written by `writer`, when the answer depends on it)."""
    stores, groups = READERS[reader]
    if store not in stores or (groups is not None and v.group not in groups):
        return False
    if writer is not None and imports_as_480(store, writer, v):
        return False
    if reader in ("eq_param", "ge_param", "gt_param") and v.key == "snul":
        # the parameter '\x00' reaches IRIS SQL as $Char(0), which is SQL's '': the driver cannot send it
        return False
    if reader == "any_beside" and store == "node" and v.is_nan_or_inf:
        return False  # the query fails (KNOWN_ISSUES): the matrix leaves these rows out, a test of its own pins it
    if reader == "arith" and writer is not None:
        value = read(store, writer, v).value
        if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= 2**63:
            return False  # past openCypher's 64-bit integers
    if reader == "unwind" and (v.key in ("sempty", "snul") or v.is_nan_or_inf):
        return False  # an empty string unwinds as null; NaN fails the statement (KNOWN_ISSUES)
    if reader == "eq_lit":
        return v.literal_writable
    if reader in ("eq_param", "ge_param", "gt_param"):
        return v.api_writable
    return True


# ── value helpers ──────────────────────────────────────────────────────────────────────────────────────────────────
def java_double(x: float) -> str:
    """openCypher's text for a float: Java's `Double.toString` (shortest digits; plain between 1e-3 and 1e7)."""
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "-0.0" if math.copysign(1.0, x) < 0 else "0.0"
    sign = "-" if x < 0 else ""
    _, digits, exp = Decimal(repr(abs(x))).as_tuple()
    ds = "".join(map(str, digits)).rstrip("0") or "0"
    exp += len("".join(map(str, digits))) - len(ds)
    sci = len(ds) + exp - 1  # x = d.ddd * 10^sci
    if 1e-3 <= abs(x) < 1e7:
        if sci >= 0:
            whole, frac = ds[: sci + 1].ljust(sci + 1, "0"), ds[sci + 1:]
        else:
            whole, frac = "0", "0" * (-sci - 1) + ds
        return f"{sign}{whole}.{frac or '0'}"
    return f"{sign}{ds[0]}.{ds[1:] or '0'}E{sci}"


def cypher_text(value: Any) -> str:
    """openCypher's toString() of a scalar."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return java_double(value)
    return value


_DUR = re.compile(r"^P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$")
#: the CIP's month: 30.436875 days (365.2425 / 12), in seconds
_AVG_MONTH_S = 2_629_746


def duration_seconds(iso: str) -> float:
    """A duration's length in seconds: the order openCypher's ORDER BY gives durations. CIP2015-08-06-date-time
    (vendor/opencypher/cip/2.testable, "Ordering"): "normalising all components as if all years were 365.2425 days
    long, all months were 30.436875 (1/12 year) days long, and all days were 24 hours long". The TCK has no duration
    ORDER BY scenario."""
    m = _DUR.match(iso)
    if not m or iso in ("P", "PT"):
        raise ValueError(f"not an ISO 8601 duration: {iso!r}")
    y, mo, w, d, h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    return (y * 12 + mo) * _AVG_MONTH_S + (w * 7 + d) * 86400 + h * 3600 + mi * 60 + s


#: openCypher orderability, ascending (Cypher 9, "Ordering and comparison"): map < node < relationship < list < path
#: < datetime < localdatetime < date < time < localtime < duration < string < boolean < number < null; NaN after every
#: other number.
_RANK = {"map": 0, "list": 3, "datetime": 5, "localdatetime": 6, "date": 7, "duration": 10, "string": 11,
         "boolean": 12, "number": 13}


def order_key(value: Any, kind: str = "") -> tuple:
    """openCypher's ascending sort key of a value; `kind` names a temporal held as its ISO text."""
    if kind == "duration":
        return (_RANK["duration"], duration_seconds(value))
    if kind in ("date", "datetime", "localdatetime"):
        return (_RANK[kind], value)
    if isinstance(value, bool):
        return (_RANK["boolean"], value)
    if isinstance(value, (int, float)):
        return (_RANK["number"], 1, 0) if math.isnan(value) else (_RANK["number"], 0, value)
    if isinstance(value, str):
        return (_RANK["string"], value)
    if isinstance(value, list):
        return (_RANK["list"], tuple(order_key(e) for e in value))
    if isinstance(value, dict):
        return (_RANK["map"], json.dumps(value, sort_keys=True))
    raise TypeError(value)


# ── the documented reads ───────────────────────────────────────────────────────────────────────────────────────────
def writer_class(store: str, writer: str) -> str:
    return WRITERS[store][writer]


def read(store: str, writer: str, v: Value, family: str = "prop") -> Expect:
    """What a property read answers. `family` "prop" is `RETURN x.p` and every read that carries a value as it does;
    "props" is `properties(x)`, which reads each value as `RETURN x.p` does (4.7.0 row 10, spec 266 FR-006)."""
    cls = writer_class(store, writer)
    if v.temporal:
        return Expect(v.oc, OPENCYPHER)
    if isinstance(v.oc, str):
        return Expect(v.oc, "typed_string" if v.group == "spelled" else OPENCYPHER)
    if store == "node":
        if isinstance(v.oc, float) and math.isfinite(v.oc) and v.oc.is_integer():
            return Expect(v.oc, "whole_float_point")
        if isinstance(v.oc, (int, float)) and not isinstance(v.oc, bool):
            return Expect(v.oc, "node_api_typed" if cls == "api" else "node_cypher_typed")
        return Expect(v.oc, OPENCYPHER)
    if isinstance(v.oc, float) and cls != "api":
        return Expect(v.oc, "rel_cypher_number")
    if isinstance(v.oc, list):
        return Expect(v.oc, "rel_list")
    if isinstance(v.oc, (int, float)) and not isinstance(v.oc, bool) and math.isfinite(v.oc):
        return Expect(v.oc, "rel_typed")
    return Expect(v.oc, OPENCYPHER)


def expect(store: str, writer: str, v: Value, reader: str) -> Expect:
    """The documented answer of one cell. Not defined for ORDER BY (see `order`) or where `applies` is false."""
    base = read(store, writer, v)
    if reader in ("get_node", "ret", "with", "collect", "distinct", "minmax", "mapproj", "unwind", "retexpr"):
        return base
    if reader in ("whole", "varlen"):
        if store == "node":
            return base  # a whole node carries each property as RETURN n.p reads it
        return Expect(base.value, "varlen_rel_typed" if base.source == "rel_typed" else base.source)
    if reader == "varlen_comp":
        return base
    if reader == "props":
        return read(store, writer, v, "props")
    if reader == "tostring":
        return _tostring(store, writer, v, base)
    if reader == "arith":
        return _arith(store, writer, v, base)
    if reader == "any_beside":
        return Expect(True, OPENCYPHER)
    if reader == "list_fns":
        lst = base.value
        return Expect({"size": len(lst), "head": lst[0] if lst else None, "last": lst[-1] if lst else None,
                       "first": lst[0] if lst else None, "any": bool(lst), "all": True}, "list_types")
    if reader == "size_str":
        return Expect(len(v.oc), OPENCYPHER)
    if reader in ("eq_param", "eq_lit"):
        return Expect(not v.is_nan, OPENCYPHER)
    if reader == "ge_param":
        return Expect(not v.is_nan, OPENCYPHER)
    if reader == "gt_param":
        return Expect(False, OPENCYPHER)
    raise KeyError(reader)


def _tostring(store, writer, v, base) -> Expect:
    if v.temporal:
        return Expect(v.oc, OPENCYPHER)
    if isinstance(base.value, str):
        return Expect(base.value, base.source)  # a string as it is, "\x00" included
    return Expect(cypher_text(base.value), OPENCYPHER)


def _arith(store, writer, v, base) -> Expect:
    val = base.value
    if isinstance(val, str):
        return Expect(val + "1", "typed_ops")  # a string concatenates, whatever it spells
    if isinstance(val, bool):
        raise ValueError("booleans are not in the arith groups")
    return Expect(val + 1, OPENCYPHER if base.source == OPENCYPHER else base.source)


def order_value(store: str, writer: str, v: Value) -> tuple:
    """How ORDER BY sorts one written value: openCypher's key of the documented read. A string sorts as a string,
    whatever it spells (4.9.0); a temporal value by its temporal order."""
    if v.temporal:
        return order_key(v.oc, v.temporal)
    return order_key(read(store, writer, v).value)


def order_source(store: str, writer: str, group: str) -> str:
    if group in ("numstr", "pdurstr"):
        return "typed_ops"
    if group == "dur":
        return "order_duration_text"
    return OPENCYPHER


def order(store: str, writer: str, group: str) -> Expect:
    """The value keys of one writer's group in ascending ORDER BY x.p, x.k order."""
    members = [v for v in VALUES if v.group in ORDER_GROUPS[group] and writes(store, writer, v)
               and not write_error(store, writer, v) and not imports_as_480(store, writer, v)]
    ranked = sorted(members, key=lambda v: (order_value(store, writer, v), v.key))
    return Expect([v.key for v in ranked], order_source(store, writer, group))


def cells(store: str):
    """Every (writer, value, reader) cell of a store that has a documented answer."""
    for writer in WRITERS[store]:
        for v in VALUES:
            if not writes(store, writer, v) or write_error(store, writer, v):
                continue
            for reader in READERS:
                if applies(store, reader, v, writer):
                    yield writer, v, reader
