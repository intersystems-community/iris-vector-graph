"""4.8.0: `SET n += <map expression>` where the map is not a map literal or a map parameter, offline (the answers
are live in tests/e2e/test_480_set_plus_expression_e2e.py).

On 4.7.2 (dffe4fe7) `UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.props`, `WITH {a: 1} AS m MATCH (n)
SET n += m` and the same with a relationship variable raised "SET n += takes a map literal or a map parameter"
(`SET n += row`, the whole row, already worked). The map is known before the query runs in each shape, as a parameter's
map is: the row's own property, or a map the WITH bound. The oracle is the literal form of the same map: the
statements and the bound values a `SET n += {x: 1, y: null}` writes, which 4.7.2 answers and these must equal.
"""

from __future__ import annotations

import hashlib

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

MARKER = "\x01ivg_set_replace"


def _translate(q, params=None):
    s = translate_to_sql(parse_query(q), dict(params or {}))
    sql = s.sql if isinstance(s.sql, str) else "\n".join(map(str, s.sql))
    return sql, s.parameters


def _param_lists(params):
    return [p for p in params if isinstance(p, list)]


# ---------------------------------------------------------------- the map is a property of the UNWIND row

ROWS = [{"id": "a", "props": {"x": 1, "y": None}}]


def test_a_row_property_map_writes_what_the_literal_map_writes():
    got = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.props", {"rows": ROWS})
    want = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += {x: 1, y: null}", {"rows": ROWS})
    assert got == want


def test_a_row_property_map_sets_its_keys_and_removes_a_null_key():
    _, params = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.props", {"rows": ROWS})
    lists = _param_lists(params)
    assert [1, MARKER, "x"] in lists  # x set to 1 on the pinned node
    assert [MARKER, "y"] in lists  # y: null deletes the property y of the pinned node
    assert not any(isinstance(v, str) and "props" in v for p in lists for v in p), lists


def test_two_rows_each_write_their_own_map():
    rows = [{"id": "a", "props": {"x": 1}}, {"id": "b", "props": {"x": 2, "z": "s"}}]
    got = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.props", {"rows": rows})
    lists = _param_lists(got[1])
    assert [1, MARKER, "x"] in lists and [2, MARKER, "x"] in lists and ["s", MARKER, "z"] in lists


def test_a_row_property_map_on_a_relationship_writes_what_the_literal_map_writes():
    q = "UNWIND $rows AS row MATCH ()-[r:T {id: row.id}]->() SET r += {}"
    got = _translate(q.replace("{}", "row.props"), {"rows": ROWS})
    want = _translate(q.replace("{}", "{x: 1, y: null}"), {"rows": ROWS})
    assert got == want


def test_a_merge_with_a_row_property_map_writes_what_the_literal_map_writes():
    q = "UNWIND $rows AS row MERGE (n:L {id: row.id}) SET n += MAP"
    got = _translate(q.replace("MAP", "row.props"), {"rows": ROWS})
    want = _translate(q.replace("MAP", "{x: 1, y: null}"), {"rows": ROWS})
    assert got == want


def test_a_merge_action_with_a_row_property_map():
    q = "UNWIND $rows AS row MERGE (n:L {id: row.id}) ON CREATE SET n += MAP ON MATCH SET n += MAP"
    got = _translate(q.replace("MAP", "row.props"), {"rows": ROWS})
    want = _translate(q.replace("MAP", "{x: 1, y: null}"), {"rows": ROWS})
    assert got == want


def test_a_row_property_that_is_a_nested_row_map():
    rows = [{"id": "a", "o": {"props": {"x": 1}}}]
    got = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.o.props", {"rows": rows})
    assert [1, MARKER, "x"] in _param_lists(got[1])


def test_a_row_without_the_property_changes_nothing():
    """`SET n += null` is a no-op in openCypher, as `SET n += {}` is."""
    rows = [{"id": "a"}]
    got = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.props", {"rows": rows})
    want = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += {}", {"rows": rows})
    assert got == want


def test_set_equals_a_row_property_map_replaces_as_the_literal_map_does():
    got = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n = row.props", {"rows": ROWS})
    want = _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n = {x: 1, y: null}", {"rows": ROWS})
    assert got == want


@pytest.mark.parametrize("bad", [5, "text", [1, 2], True])
def test_a_row_property_that_is_not_a_map_is_refused(bad):
    rows = [{"id": "a", "props": bad}]
    with pytest.raises(SyntaxError, match=r"SET n \+=.*not a map"):
        _translate("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row.props", {"rows": rows})


# ---------------------------------------------------------------- the map is a variable a WITH bound


def _writes(params, key):
    return [p for p in _param_lists(params) if key in p]


def test_a_with_bound_map_literal_writes_what_the_literal_map_writes():
    _, got = _translate("WITH {a: 1, b: null} AS m MATCH (n) SET n += m")
    _, want = _translate("MATCH (n) SET n += {a: 1, b: null}")
    assert [1, MARKER, "a"] in _param_lists(got)
    assert [MARKER, "b"] in _param_lists(got)
    for key in ("a", "b"):
        assert _writes(want, key) and all(w in _param_lists(got) for w in _writes(want, key))


def test_a_with_bound_map_parameter():
    _, got = _translate("WITH $p AS m MATCH (n) SET n += m", {"p": {"a": 1}})
    assert [1, MARKER, "a"] in _param_lists(got)


def test_a_with_bound_map_passed_through_a_second_with():
    _, got = _translate("WITH {a: 1} AS m WITH m MATCH (n) SET n += m")
    assert [1, MARKER, "a"] in _param_lists(got)


def test_a_with_bound_map_on_a_relationship():
    _, got = _translate("MATCH ()-[r:T]->() WITH r, {a: 1, b: null} AS m SET r += m")
    _, want = _translate("MATCH ()-[r:T]->() WITH r SET r += {a: 1, b: null}")
    assert [p for p in _param_lists(want) if "a" in p or "b" in p]
    for p in _param_lists(want):
        if "a" in p or "b" in p:
            assert p in _param_lists(got)


def test_a_with_bound_map_in_a_merge_action():
    _, got = _translate("WITH {a: 1} AS m MERGE (n:L {id: 'x'}) ON MATCH SET n += m")
    assert any(1 in p and "a" in p for p in _param_lists(got))


def test_a_name_rebound_by_a_later_with_is_not_the_old_map():
    with pytest.raises(SyntaxError, match=r"SET n \+="):
        _translate("WITH {a: 1} AS m WITH 5 AS m MATCH (n) SET n += m")


def test_a_with_bound_map_not_projected_on_is_forgotten():
    with pytest.raises(SyntaxError, match=r"SET n \+="):
        _translate("WITH {a: 1} AS m WITH 1 AS one MATCH (n) SET n += m")


@pytest.mark.parametrize("q", [
    "WITH 5 AS m MATCH (n) SET n += m",
    "WITH 'text' AS m MATCH (n) SET n += m",
    "WITH [1, 2] AS m MATCH (n) SET n += m",
    "MATCH (n) SET n += 5",
    "MATCH (n) SET n += [1]",
])
def test_a_value_that_is_not_a_map_is_refused(q):
    with pytest.raises(SyntaxError, match=r"SET n \+=.*map"):
        _translate(q)


def test_a_map_parameter_that_is_not_a_map_is_refused():
    with pytest.raises(SyntaxError, match=r"SET n \+=.*map"):
        _translate("MATCH (n) SET n += $m", {"m": 3})


def test_a_map_read_from_the_graph_is_refused_with_its_reason():
    with pytest.raises(SyntaxError, match=r"SET n \+=.*known before the query runs"):
        _translate("MATCH (n), (m) SET n += properties(m)")


# ---------------------------------------------------------------- the 4.7.2 forms are byte-identical

GOLDEN = [
    ("MATCH (n) SET n += {a: 1, b: null}", {}, "411f2fbd295e3e8a46523abef1e6579cf9c13cb3e13481ef27a2486da53c8bee"),
    ("MATCH (n) SET n += $m", {"m": {"a": 1, "b": None, "c": [1, 2]}}, "654a9b54c9c118ee408531af092c1aa7955b1278262d1e761c654c56e654f63a"),
    ("MATCH (n) SET n = {a: 1}", {}, "b3e8adda5e83d67e18a540782c8cc9bc9a3d5d3d4b8ed4ea3534768f573a770f"),
    ("MATCH (n) SET n = $m", {"m": {"a": 1}}, "b3e8adda5e83d67e18a540782c8cc9bc9a3d5d3d4b8ed4ea3534768f573a770f"),
    ("MATCH ()-[r:T]->() SET r += {a: 1, b: null}", {}, "ec6ac6d539f70c58ecfc1465984b07169497cb77912411cfc9c5c9d8a184cbe3"),
    ("MATCH ()-[r:T]->() SET r += $m", {"m": {"a": 1}}, "908b16b7d5cd2be8ac2561daf660f4b4c7de0bd1f4b70efe3c45e7eb7915111a"),
    ("MATCH ()-[r:T]->() SET r = {a: 1}", {}, "06f543276310cfa8f7c17a54b248875605d9f7ec5741c41c66cee0d63220afc9"),
    ("MERGE (n:L {id: 'x'}) ON MATCH SET n += {a: 1} ON CREATE SET n += $m", {"m": {"b": 2}}, "b695e879ee45339860a36c0d5573367548a3d58dbd3b2171158175d7adbe51a5"),
    ("UNWIND $rows AS row MATCH (n {id: row.id}) SET n += row", {"rows": [{"id": "a", "x": 1}]}, "5075a45842aa37f9ab588c7d1564c16fe6b4de6d4e9525ccd4de3a90baacffb5"),
    ("UNWIND $rows AS row MERGE (n:L {id: row.id}) SET n += row", {"rows": [{"id": "a", "x": 1}]}, "0ad95e8cf3ccaecf6c764d1dc436225c5e1ca3ecc3830f9a6afc2724be4f207a"),
]


@pytest.mark.parametrize("q, params, digest", GOLDEN, ids=[g[0][:60] for g in GOLDEN])
def test_the_4_7_2_forms_translate_to_the_same_statements(q, params, digest):
    """The digests are sha256 of the SQL and the bound values 4.7.2 (dffe4fe7) produced for these queries."""
    sql, p = _translate(q, params)
    assert hashlib.sha256((sql + "\x00" + repr(p)).encode()).hexdigest() == digest


# ---------------------------------------------------------------- a key of a map is a map


def test_a_key_of_a_map_parameter_that_holds_a_map():
    _, got = _translate("MATCH (n) SET n += $m.inner", {"m": {"inner": {"a": 1}}})
    assert [1, MARKER, "a"] in _param_lists(got)


def test_a_key_of_a_with_bound_map_that_holds_a_map():
    _, got = _translate("WITH {inner: {a: 1}} AS m MATCH (n) SET n += m.inner")
    assert [1, MARKER, "a"] in _param_lists(got)


def test_a_parameter_is_not_shadowed_by_a_with_name_of_the_same_spelling():
    _, got = _translate("WITH {a: 1} AS m MATCH (n) SET n += $m", {"m": {"b": 2}})
    assert [2, MARKER, "b"] in _param_lists(got)
    assert not _writes(got, "a")
