"""Spec 266 census item 16: a list element compared in a WHERE matches the rows openCypher's equality picks.

Each value case (tests/fixtures/typed_values.py) is stored on a node as ``p`` (with the marker a 4.9.0 writer sets),
as the one element of ``l``, and beside an index ``i`` = 0; on a relationship the same through a Cypher CREATE, as
tests/e2e/test_266_list_element_e2e.py writes them. Each reader takes one element out of a list (a stored list's at a
constant index, ``head()`` and ``last()`` of it, a WITH-held list's, an element of a list literal holding an
expression) and each test compares it with one probe value, ``=`` and ``<>``. The rows expected are the cases whose
openCypher value (``ORACLE``, never a reader's output) is equal, or unequal, to the probe by openCypher's rules: a
boolean equals only a boolean, a string only a string, a number any equal number, a list or map element-wise; an
element outside the list is null and matches neither. So ``x.l[0] = true`` matches no list holding 1 and
``x.l[0] = 'true'`` no list holding true.

    IVG_NS_IVG470TUS=IVG470U3 pytest tests/e2e/test_266_where_list_element_e2e.py
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional, Set

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_matrix as mx
from tests.e2e.test_266_list_element_e2e import _connect, _id, _write_edge, _write_node
from tests.fixtures.typed_values import CASE_BY_ID, ORACLE

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")
CASES = ("str_true", "str_false", "str_list", "str_map", "str_nul", "str_empty", "str_char1", "str_1", "str_True",
         "bool_true", "bool_false", "list_12", "list_empty", "map_a1", "map_empty", "int_1", "float_1_0",
         "float_0_95")
GRAPHS = (None, "g266wl")
LINK = "T266LE"
STORES = ("node", "edge")

#: reader id -> (query part before RETURN over the entity variable `x`, with {cmp} the comparison, the element's
#: position in `l` = [p]: 0 the element, None outside the list)
READERS: Dict[str, tuple] = {
    "stored_first": ("WHERE {ids} AND x.l[0] {cmp}", 0),
    "stored_last": ("WHERE {ids} AND x.l[-1] {cmp}", 0),
    "stored_out_of_range": ("WHERE {ids} AND x.l[3] {cmp}", None),
    "stored_head": ("WHERE {ids} AND head(x.l) {cmp}", 0),
    "stored_last_fn": ("WHERE {ids} AND last(x.l) {cmp}", 0),
    "with_list": ("WITH {keep}, x.l AS t WHERE {ids} AND t[0] {cmp}", 0),
    "expr_list_index": ("WHERE {ids} AND [x.p, size(x.l)][0] {cmp}", 0),
    "expr_list_head": ("WHERE {ids} AND head([x.p, size(x.l)]) {cmp}", 0),
    "expr_list_last": ("WHERE {ids} AND last([size(x.l), x.p]) {cmp}", 0),
    "expr_list_row_index": ("WHERE {ids} AND [x.p, size(x.l)][x.i] {cmp}", 0),
    "expr_list_out_of_range": ("WHERE {ids} AND [x.p, size(x.l)][7] {cmp}", None),
    "literal_fold": ("WHERE {ids} AND [x.p][0] {cmp}", 0),
}
#: probe id -> (Cypher literal, the Python value openCypher compares)
PROBES: Dict[str, tuple] = {
    "true": ("true", True),
    "false": ("false", False),
    "int_1": ("1", 1),
    "float_1_0": ("1.0", 1.0),
    "float_0_95": ("0.95", 0.95),
    "str_true": ("'true'", "true"),
    "str_1": ("'1'", "1"),
    "str_empty": ("''", ""),
    "list_12": ("[1, 2]", [1, 2]),
    "list_empty": ("[]", []),
    "map_a1": ("{a: 1}", {"a": 1}),
}
OPS = ("=", "<>")


def cypher_equal(a: Any, b: Any) -> Optional[bool]:
    """openCypher's `a = b` for non-null values: None (null) when either is null."""
    if a is None or b is None:
        return None
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is bool and type(b) is bool and a == b
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and a == b
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str) and a == b
    if isinstance(a, list) or isinstance(b, list):
        if not (isinstance(a, list) and isinstance(b, list)) or len(a) != len(b):
            return False
        parts = [cypher_equal(x, y) for x, y in zip(a, b)]
        return False if False in parts else (None if None in parts else True)
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            return False
        parts = [cypher_equal(a[k], b[k]) for k in a]
        return False if False in parts else (None if None in parts else True)
    return False


def test_the_oracle_equality_keeps_kinds_apart():
    assert cypher_equal(True, 1) is False and cypher_equal(1, 1.0) is True and cypher_equal("true", True) is False
    assert cypher_equal([1, 2], [1.0, 2]) is True and cypher_equal({"a": 1}, {"a": True}) is False
    assert cypher_equal(None, 1) is None and cypher_equal("", "\x00") is False


def expected(reader: str, probe: str, op: str) -> Set[str]:
    """The case ids `<reader> <op> <probe>` keeps, from the cases' openCypher values."""
    if READERS[reader][1] is None:
        return set()
    want = True if op == "=" else False
    return {c for c in CASES if cypher_equal(ORACLE[c].value, PROBES[probe][1]) is want}


@pytest.fixture(scope="module")
def world():
    conn, engine = _connect()
    assert engine._typed_storage, f"{NS} does not store typed values: run initialize_schema() there"
    tag = mx.run_id()
    for graph in GRAPHS:
        sink = f"{tag}{'n' if graph else 'd'}_sink"
        assert engine.create_node(sink, labels=["T266LES"], graph=graph)
        for case_id in CASES:
            value = CASE_BY_ID[case_id].value
            _write_node(engine, graph, _id("node", tag, graph, case_id), value)
            src = _id("edge", tag, graph, case_id)
            assert engine.create_node(src, labels=["T266LES"], graph=graph)
            _write_edge(engine, graph, src, sink, value)
    conn.commit()
    yield {"engine": engine, "conn": conn, "tag": tag}
    conn.close()


def _matched(world, store: str, reader: str, graph, probe: str, op: str) -> Set[str]:
    """The case ids whose entity the WHERE keeps."""
    ids = {_id(store, world["tag"], graph, c): c for c in CASES}
    cmp = f"{op} {PROBES[probe][0]}"
    use = f"USE GRAPH '{graph}' " if graph else ""
    if store == "node":
        part = READERS[reader][0].format(ids="x.node_id IN $ids", keep="x", cmp=cmp)
        q = f"MATCH (x) {part} RETURN x.node_id AS i"
    else:
        part = READERS[reader][0].format(ids="a.node_id IN $ids", keep="a, x", cmp=cmp)
        q = f"MATCH (a)-[x:{LINK}]->(b) {part} RETURN a.node_id AS i"
    r = world["engine"].execute_cypher(use + q, {"ids": list(ids)})
    if r.error:
        raise RuntimeError(f"{q}: {str(r.error)[:300]}")
    return {ids[row[0]] for row in r.rows}


def _cells():
    for store in STORES:
        for reader in READERS:
            for graph in GRAPHS:
                for probe in PROBES:
                    for op in OPS:
                        yield pytest.param(store, reader, graph, probe, op,
                                           id=f"{store}-{reader}-{'named' if graph else 'default'}-{op}-{probe}")


@pytest.mark.parametrize("store, reader, graph, probe, op", list(_cells()))
def test_a_list_element_compared_in_a_where_keeps_the_rows_opencypher_keeps(world, store, reader, graph, probe, op):
    got = _matched(world, store, reader, graph, probe, op)
    want = expected(reader, probe, op)
    assert sorted(got) == sorted(want), (f"{reader} {op} {PROBES[probe][0]}: kept {sorted(got - want)} wrongly, "
                                         f"missed {sorted(want - got)}")


@pytest.mark.parametrize("store", STORES)
@pytest.mark.parametrize("graph", GRAPHS)
def test_an_element_equal_to_true_keeps_no_list_holding_1(world, store, graph):
    got = _matched(world, store, "stored_first", graph, "true", "=")
    assert "int_1" not in got and "float_1_0" not in got and "bool_true" in got, sorted(got)


@pytest.mark.parametrize("store", STORES)
@pytest.mark.parametrize("graph", GRAPHS)
def test_an_element_equal_to_the_string_true_keeps_no_list_holding_true(world, store, graph):
    got = _matched(world, store, "stored_first", graph, "str_true", "=")
    assert "bool_true" not in got and "str_true" in got, sorted(got)
