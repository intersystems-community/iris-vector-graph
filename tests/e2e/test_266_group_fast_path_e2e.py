"""Spec 266 US3, SC-005: the native executor's group key takes 4.8.0's path for plain text, and the answers stay
openCypher's. Grouping by a node value answers the same groups, with the same counts, on the SQL path and on the
native executor (interpreted and compiled), through a label scan (ScanGroups), a scan grouped with a filter (the
per-match GroupOf) and a hop.

Each case is one set of node values and the groups openCypher makes of them (tests/fixtures/cypher_compare's
equivalence: numbers by value, -0.0 equal to 0, a string never equal to a number or a boolean):

- `numbers_and_text`: the int 84, the float 84.0, a ledger float's FloatText "84.0" (marker F), the string "84"
  (unmarked: its bytes are text, which every reader reads as the string) and the string "84" with marker S. Two groups:
  the three numbers, and the two strings.
- `zeros`: 0, -0.0 and 0.0, one group.
- `true`: the boolean true and the string 'true' (which the writer marks S), two groups.
- `plain`: plain strings, grouped by their text: the fast path's own case.
- `long`, `long_263`, `long_wide`: plain strings of 451 and 263 characters and 132 16-bit ones, two equal and one
  differing only in its last character: two groups. `$ListBuild` writes such a string with a longer header, whose second byte is its length,
  not its type, so a type probe on that byte alone reads it as a number.

And two cases where text starting with "P" or a digit must key as the typed path keys it (the fast path leaves such
text out): the string "P1D" beside `duration('P1D')`, and the string "2026-01-01" beside `date('2026-01-01')`. A
Cypher write stores a temporal value on a node as its ISO text, unmarked, the bytes of the string spelling it, so
each pair is one stored value and one group on every surface (openCypher's answer is two groups, a string and a
temporal: the str_p1d gap, docs/KNOWN_ISSUES.md and the SC-002 order cells, left to Tom's scope). What these cases
hold is that the native executor's group is the SQL path's: one group of two, the same text.

    IVG_NS_IVG470TFM=IVG470N16 pytest tests/e2e/test_266_group_fast_path_e2e.py
"""

from __future__ import annotations

import math
import os
import uuid
from collections import Counter

import pytest

from tests.e2e import ns262, scratch_vars
from tests.fixtures.typed_values import LONG_132_WIDE, LONG_259_DIGITS, LONG_263_A, LONG_263_B

NS = os.environ.get("IVG_NS_IVG470TFM", "")
pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TFM")]

#: 451 characters (253 family_b's key), 263 (a $ListBuild probe of the second byte reads a $DOUBLE) and 132 16-bit
#: characters (264 bytes, read so too): tests/fixtures/typed_values' long strings
LONG1, LONG2 = "b" * 450 + "1", "b" * 450 + "2"
L263A, L263B = LONG_263_A, LONG_263_B
WIDE1, WIDE2 = LONG_132_WIDE, "\u0401" * 131 + "2"
#: (case, [(node suffix, value written, marker set after the write or None)], {group: count}); a group is
#: ("number", value) or ("string", text) or ("boolean", value), the kind and value openCypher answers
CASES = [
    ("numbers_and_text",
     [("i", 84, None), ("f", 84.0, None), ("lf", "84.0", "F"), ("s", "84", None), ("ms", "84", "S")],
     {("number", 84.0): 3, ("string", "84"): 2}),
    ("zeros", [("i", 0, None), ("nf", -0.0, None), ("f", 0.0, None)], {("number", 0.0): 3}),
    ("true", [("b", True, None), ("s", "true", None)], {("boolean", True): 1, ("string", "true"): 1}),
    ("plain", [("a1", "alpha", None), ("a2", "alpha", None), ("b", "beta", None), ("e", "", None)],
     {("string", "alpha"): 2, ("string", "beta"): 1, ("string", ""): 1}),
    ("long", [("a1", LONG1, None), ("a2", LONG1, None), ("b", LONG2, None)],
     {("string", LONG1): 2, ("string", LONG2): 1}),
    ("long_263", [("a1", L263A, None), ("a2", L263A, None), ("b", L263B, None)],
     {("string", L263A): 2, ("string", L263B): 1}),
    ("long_wide", [("a1", WIDE1, None), ("a2", WIDE1, None), ("b", WIDE2, None)],
     {("string", WIDE1): 2, ("string", WIDE2): 1}),
]
#: ORDER BY a list value: lists of 150+ items (their JSON text 400+ characters) sort by their items, as openCypher
#: compares lists, not by their text ("..., 10]" sorts before "..., 9]" as text)
ORDER_LISTS = [("ten", [1] * 150 + [10]), ("nine", [1] * 150 + [9]), ("two", [2])]
ORDER_WANT = ["nine", "ten", "two"]
#: (case, [(node suffix, value or ("cypher", expression))], text of the one group): one stored value, one group
TEMPORAL_CASES = [
    ("duration_text", [("s", "P1D"), ("d", ("cypher", "duration('P1D')"))], "P1D"),
    ("date_text", [("s", "2026-01-01"), ("d", ("cypher", "date('2026-01-01')"))], "2026-01-01"),
]
SHAPES = {
    "scan": "MATCH (n:{L}) RETURN n.p AS v, count(*) AS c",
    # n.k, not n.id: the native planner leaves a filter on id to the SQL path (4.8.0 too)
    "scan_filtered": "MATCH (n:{L}) WHERE n.k <> 'none' RETURN n.p AS v, count(*) AS c",
    "hop": "MATCH (a:{A})-[:{R}]->(m) RETURN m.p AS v, count(*) AS c",
}
MODES = ("off", "sync")


def _group(v):
    if isinstance(v, bool):
        return ("boolean", v)
    if isinstance(v, (int, float)):
        return ("number", 0.0 if v == 0 else float(v))
    assert isinstance(v, str), v
    return ("string", v)


@pytest.fixture(scope="module")
def world():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    nat = iris.createIRIS(conn)
    tag = os.environ.get("IVG_266_RUN_TAG") or ("g" + uuid.uuid4().hex[:6])
    native = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0, native_cypher=True)
    sql = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    cases = [(c, v, w) for c, v, w in CASES] + [(c, [(sx, v, None) for sx, v in vals], w)
                                                 for c, vals, w in TEMPORAL_CASES]
    for case, values, _want in cases:
        label, anchor = f"G266{tag}{case}", f"{tag}_{case}_anchor"
        assert native.create_node(anchor, labels=[f"A{label}"])
        for suffix, value, mark in values:
            nid = f"{tag}_{case}_{suffix}"
            if isinstance(value, tuple):
                res = native.execute_cypher(f"CREATE (:{label} {{id: $id, k: 'x', p: {value[1]}}})", {"id": nid})
                assert res.error is None, res.error
            else:
                assert native.create_node(nid, labels=[label], properties={"id": nid, "k": "x", "p": value}), nid
            if mark:
                nat.classMethodValue("Graph.KG.TypedStore", "SetProp", "", nid, "p", mark)
            assert native.create_edge(anchor, f"R{label}", nid), nid
    for suffix, value in ORDER_LISTS:
        nid = f"{tag}_order_{suffix}"
        assert native.create_node(nid, labels=[f"G266{tag}order"], properties={"id": nid, "p": value}), nid
    conn.commit()
    yield {"tag": tag, "native": native, "sql": sql, "nat": nat}
    nat.classMethodValue("Graph.KG.Cypher.Gen", "Mode", "")
    conn.close()


def _run(world, surface, mode, q):
    """The rows `surface` answers q with in executor mode `mode`; a native surface must answer it natively."""
    eng = world[surface]
    world["nat"].classMethodValue("Graph.KG.Cypher.Gen", "Mode", mode)
    before = getattr(eng, "_native_answers", 0)
    res = eng.execute_cypher(q)
    assert res.error is None, (q, res.error)
    if surface == "native":
        assert getattr(eng, "_native_answers", 0) - before == 1, f"the native executor did not answer {q}"
    return res.rows


def _rows(world, surface, mode, case, shape):
    label = f"G266{world['tag']}{case}"
    return _run(world, surface, mode, SHAPES[shape].format(L=label, A=f"A{label}", R=f"R{label}"))


def _answer(world, surface, mode, case, shape):
    rows = _rows(world, surface, mode, case, shape)
    got = Counter()
    for v, c in rows:
        assert not (isinstance(v, float) and math.isnan(v)), v
        got[_group(v)] += c
    per = Counter(_group(v) for v, _c in rows)
    assert all(n == 1 for n in per.values()), f"one group answered as two rows: {rows}"
    return dict(got)


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("case, values, want", CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("mode", MODES)
def test_native_groups_are_opencypher_groups(world, mode, case, values, want, shape):
    assert _answer(world, "native", mode, case, shape) == want


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("case, values, want", CASES, ids=[c[0] for c in CASES])
def test_sql_groups_are_opencypher_groups(world, case, values, want, shape):
    assert _answer(world, "sql", "off", case, shape) == want


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("case, values, text", TEMPORAL_CASES, ids=[c[0] for c in TEMPORAL_CASES])
@pytest.mark.parametrize("surface, mode", [("native", "off"), ("native", "sync"), ("sql", "off")])
def test_text_starting_p_or_a_digit_groups_with_the_temporal_it_spells(world, surface, mode, case, values, text, shape):
    rows = _rows(world, surface, mode, case, shape)
    assert [(str(v), c) for v, c in rows] == [(text, 2)], rows


#: the native executor files a row under its sort key, a subscript: a key of 500+ bytes overflows it (<SUBSCRIPT> in
#: SortRef, 4.8.0 too) and the statement falls back to the SQL path, which answers right
SORT_KEY_OVERFLOW = pytest.mark.xfail(strict=True, raises=AssertionError,
                                      reason="native ORDER BY of a 500+ byte sort key falls back to SQL (SortRef)")


@pytest.mark.parametrize("surface, mode", [pytest.param("native", "off", marks=SORT_KEY_OVERFLOW),
                                           pytest.param("native", "sync", marks=SORT_KEY_OVERFLOW), ("sql", "off")])
def test_long_lists_order_by_their_items(world, surface, mode):
    # n.node_id, not n.id: the native planner leaves a returned id property to the SQL path
    rows = _run(world, surface, mode, f"MATCH (n:G266{world['tag']}order) RETURN n.node_id AS id ORDER BY n.p")
    assert [r[0].rsplit("_", 1)[1] for r in rows] == ORDER_WANT, rows


#: the Cypher writers of a long text (CREATE with a parameter, SET with a literal: the typed writers' marker, CY_MARK_PROP_T
#: and TypedSet.TMark), each read back on both surfaces as the text written
CREATE_PARAM, SET_LITERAL = "CREATE (:{L} {{id: $id, p: $v}})", "CREATE (n:{L} {{id: $id}}) SET n.p = '{V}'"
LONG_WRITES = [
    ("create_param", CREATE_PARAM, L263A),
    ("set_literal", SET_LITERAL, L263B),
    ("create_wide", CREATE_PARAM, WIDE1),
    ("set_digits", SET_LITERAL, LONG_259_DIGITS),
]


@pytest.mark.parametrize("how, stmt, text", LONG_WRITES, ids=[w[0] for w in LONG_WRITES])
def test_a_long_text_written_by_cypher_reads_back_as_that_text(world, how, stmt, text):
    label, nid = f"G266{world['tag']}w{how}", f"{world['tag']}_w_{how}"
    res = world["native"].execute_cypher(stmt.format(L=label, V=text), {"id": nid, "v": text})
    assert res.error is None, res.error
    for surface, mode in (("sql", "off"), ("native", "off"), ("native", "sync")):
        rows = _run(world, surface, mode, f"MATCH (n:{label}) RETURN n.p AS v")
        assert rows == [[text]], (surface, mode, [len(str(r[0])) for r in rows])


#: 4.8.0's CY_TOSTRING, CY_ARITH and CY_VALUE_TYPE read a value's type from $ListBuild's second byte, which for a string
#: of 255+ bytes is its length: toString() spelled the text as a float, + added two texts as numbers, and SET r.c = n.p
#: copied the text to the edge as a JSON number (IN_PLACE_266)
OLD_READERS = [
    ("tostring", "MATCH (n:{L}) RETURN toString(n.p) AS v", L263A),
    ("plus_text", "MATCH (n:{L}) RETURN n.p + n.p AS v", L263A + L263A),
    ("plus_digits", "MATCH (n:{L}) RETURN n.d + n.d AS v", LONG_259_DIGITS + LONG_259_DIGITS),
    ("value_type", "MATCH (n:{L})-[r:R{L}]->() SET r.c = n.p RETURN r.c AS v", L263A),
]


@pytest.mark.parametrize("how, q, want", OLD_READERS, ids=[r[0] for r in OLD_READERS])
def test_a_long_text_is_text_to_tostring_plus_and_a_copy_to_an_edge(world, how, q, want):
    label, nid = f"G266{world['tag']}o{how}", f"{world['tag']}_o_{how}"
    eng = world["sql"]
    assert eng.create_node(nid, labels=[label], properties={"p": L263A, "d": LONG_259_DIGITS}), nid
    assert eng.create_node(nid + "_m", labels=[f"M{label}"]), nid
    assert eng.create_edge(nid, f"R{label}", nid + "_m"), nid
    rows = _run(world, "sql", "off", q.format(L=label))
    assert rows == [[want]], (how, [(type(r[0]).__name__, len(str(r[0]))) for r in rows])
    if how == "value_type":
        rows = _run(world, "sql", "off", f"MATCH ()-[r:R{label}]->() RETURN r.c AS v")
        assert rows == [[want]], [(type(r[0]).__name__, len(str(r[0]))) for r in rows]


#: ORDER BY of unmarked text (TypedCmp.SortKey kind "v", Exec's typed key): text that spells a number is a string at any
#: magnitude. $IsValidNum is 0 past IRIS's range, so a 259-digit text read as a local time ("j") and sorted before every
#: string. Text spelling a time keeps sorting as the time it spells (4.8.0's reading, at any length: a zoned datetime
#: runs past 40 characters), and short text spelling a number as the string, as today. Expected order, ascending:
#: the datetime, the time, then the strings by code point.
LONG_ZONED = "2026-01-01T12:00:00.123456789+01:00[America/Argentina/Buenos_Aires]"
ORDER_TEXTS = [
    ("dt_long", LONG_ZONED), ("time", "12:30"), ("neg300", "-" + "3" * 299), ("d40", "1" * 40), ("d41", "1" * 41),
    ("d259", LONG_259_DIGITS), ("e300", "1" * 296 + "e+10"), ("n123", "123"), ("d260", "2" * 260), ("a", "a"),
    ("zz", "zz"),
]
#: a list whose element is text spelling a number: SortKey.Key keys a list's string element as a computed value
#: ("x"), so "123" reads as the number 123 and 259 digits as a time; openCypher compares the elements as strings
ORDER_TEXT_LISTS = [("l_d259", [LONG_259_DIGITS]), ("l_n123", ["123"]), ("l_a", ["a"])]
LIST_ELEMENT_KIND = pytest.mark.xfail(strict=True, raises=AssertionError,
                                      reason="SortKey.Key (a 4.8.0 name) keys a list's string element as a computed "
                                             "value: '123' sorts as 123, a 259-digit text as a time")


@pytest.fixture(scope="module")
def order_texts(world):
    label = f"G266{world['tag']}otext"
    for case, value in ORDER_TEXTS + ORDER_TEXT_LISTS:
        nid = f"{world['tag']}_otext_{case}"
        lab = label + ("l" if case.startswith("l_") else "")
        assert world["sql"].create_node(nid, labels=[lab], properties={"k": case, "p": value}), nid
    return label


@pytest.mark.parametrize("direction", ["", " DESC"])
@pytest.mark.parametrize("surface, mode", [("sql", "off"), ("native", "off"), ("native", "sync")])
def test_order_by_sorts_text_that_spells_a_number_as_a_string(world, order_texts, surface, mode, direction):
    rows = _run(world, surface, mode, f"MATCH (n:{order_texts}) RETURN n.k ORDER BY n.p{direction}")
    want = [c for c, _v in ORDER_TEXTS]
    assert [r[0] for r in rows] == (want[::-1] if direction else want)


@pytest.mark.parametrize("surface, mode", [pytest.param("sql", "off", marks=LIST_ELEMENT_KIND),
                                           pytest.param("native", "sync", marks=LIST_ELEMENT_KIND)])
def test_order_by_sorts_a_lists_text_element_as_a_string(world, order_texts, surface, mode):
    rows = _run(world, surface, mode, f"MATCH (n:{order_texts}l) RETURN n.k ORDER BY n.p")
    assert [r[0] for r in rows] == ["l_d259", "l_n123", "l_a"]
