"""Spec 266 census item 5: an element of a list answers the value the list holds, typed, by every route to it.

Each value case (tests/fixtures/typed_values.py) is stored on a node as ``p`` (with the marker a 4.9.0 writer sets, as
tests/e2e/test_266_us1_readers_e2e.py writes it), as the one element of ``l``, and beside an index ``i`` = 0; on a
relationship the same through a Cypher CREATE. Each reader takes one element out of a list: a stored list's (``x.l[0]``, ``x.l[-1]``), a ``collect()``'s,
a list literal's at a constant, a parameter or a row's index, ``head()`` and ``last()`` of a list literal, the list
holding the property alone, beside parameters, or beside an expression. The answer expected is
openCypher's for the value written (``ORACLE``), never a reader's output; an index outside the list answers null.
``[x.p][0]``, which the translator reads as ``x.p`` (``_pick_literal_list_element``), answers what the general route
``[x.p, $v][$i]`` answers.

    IVG_NS_IVG470TUS=IVG470U3 pytest tests/e2e/test_266_list_element_e2e.py
"""

from __future__ import annotations

import os
from typing import Dict

import pytest

from iris_vector_graph import typed_kinds
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_matrix as mx
from tests.fixtures.typed_values import CASE_BY_ID, ORACLE, check_answer

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")
CASES = ("str_true", "str_false", "str_list", "str_map", "str_nul", "str_empty", "str_char1", "str_40_list",
         "str_1", "str_True", "bool_true", "bool_false", "list_12", "list_empty", "map_a1", "map_empty", "int_1",
         "float_1_0", "float_0_95")
GRAPHS = (None, "g266le")
LINK = "T266LE"
PARAMS = {"v": 0, "i": 0, "j": -2, "k": 1, "o": 2}

#: the answer of an element that is no stored value: null outside the list, `$v` where the index picks it
NULL, PARAM_V = object(), object()
#: reader id -> (expression over the entity variable `x`, its answer: True the stored value, NULL, or PARAM_V)
ELEMENT_READERS = {
    "stored_first": ("x.l[0]", True),
    "stored_last": ("x.l[-1]", True),
    "stored_out_of_range": ("x.l[3]", NULL),
    "collect_first": ("collect(x.p)[0]", True),
    "literal_param_index": ("[x.p, $v][$i]", True),
    "literal_negative_param_index": ("[x.p, $v][$j]", True),
    "literal_param_index_picks_param": ("[x.p, $v][$k]", PARAM_V),
    "literal_param_index_out_of_range": ("[x.p, $v][$o]", NULL),
    "literal_head": ("head([x.p])", True),
    "literal_last": ("last([0, x.p])", True),
    "literal_fold": ("[x.p][0]", True),
    "literal_fold_negative": ("[x.p][-1]", True),
    "literal_out_of_range": ("[x.p][5]", NULL),
    "expr_list_index": ("[x.p, size(x.l)][0]", True),
    "expr_list_head": ("head([x.p, size(x.l)])", True),
    "expr_list_last": ("last([size(x.l), x.p])", True),
    "expr_list_row_index": ("[x.p, size(x.l)][x.i]", True),
    "expr_list_out_of_range": ("[x.p, size(x.l)][7]", NULL),
}
STORES = ("node", "edge")


def _id(store: str, tag: str, graph, case_id: str) -> str:
    return f"{tag}{'n' if graph else 'd'}_{store}_{case_id}"


def _connect():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    return conn, IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)


def _write_node(engine, graph, nid: str, value) -> None:
    """`p` as create_node stores it with the marker a 4.9.0 writer sets beside it; `l` the list holding it."""
    if not engine.create_node(nid, labels=["T266LE"], properties={"p": value, "l": [value], "i": 0}, graph=graph):
        raise RuntimeError(f"create_node({nid!r}) answered False")
    marker = typed_kinds.node_marker(typed_kinds._kind_of(value), value)
    if marker:
        engine._iris_obj().classMethodValue("Graph.KG.TypedStore", "SetProp", graph or "", nid, "p", marker)


def _write_edge(engine, graph, nid: str, sink: str, value) -> None:
    """A relationship from `nid` to `sink` with `p` and `l` = [p], through a typed Cypher relationship writer."""
    use = f"USE GRAPH '{graph}' " if graph else ""
    r = engine.execute_cypher(use + f"MATCH (a {{node_id: $a}}), (b {{node_id: $b}}) CREATE (a)-[:{LINK} {{p: $v, l: [$v], i: 0}}]->(b)",
                              {"a": nid, "b": sink, "v": value})
    if r.error:
        raise RuntimeError(f"CREATE of {nid!r}'s relationship failed: {r.error}")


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
    w = {"engine": engine, "conn": conn, "tag": tag, "answers": {}}
    yield w
    conn.close()


def _answers(world, store: str, reader: str, graph) -> Dict[str, object]:
    """{entity id: the reader's answer} for every case of `store` in `graph`, read in one query."""
    key = (store, reader, graph)
    if key in world["answers"]:
        return world["answers"][key]
    expr = ELEMENT_READERS[reader][0]
    ids = [_id(store, world["tag"], graph, c) for c in CASES]
    use = f"USE GRAPH '{graph}' " if graph else ""
    if store == "node":
        q = f"MATCH (x) WHERE x.node_id IN $ids RETURN x.node_id AS i, {expr} AS e"
    else:
        q = f"MATCH (a)-[x:{LINK}]->(b) WHERE a.node_id IN $ids RETURN a.node_id AS i, {expr} AS e"
    r = world["engine"].execute_cypher(use + q, {"ids": ids, **PARAMS})
    if r.error:
        got: Dict[str, object] = {i: RuntimeError(str(r.error)[:300]) for i in ids}
    else:
        got = {row[0]: row[1] for row in r.rows}
    world["answers"][key] = got
    return got


def _cells():
    for store in STORES:
        for reader in ELEMENT_READERS:
            for graph in GRAPHS:
                for case_id in CASES:
                    yield pytest.param(store, reader, graph, case_id,
                                       id=f"{store}-{reader}-{case_id}-{'named' if graph else 'default'}")


@pytest.mark.parametrize("store, reader, graph, case_id", list(_cells()))
def test_an_element_read_answers_the_value_the_list_holds(world, store, reader, graph, case_id):
    got = _answers(world, store, reader, graph).get(_id(store, world["tag"], graph, case_id), mx.NO_ROW)
    if isinstance(got, Exception):
        raise got
    assert got is not mx.NO_ROW, "no row"
    expr, want = ELEMENT_READERS[reader]
    if want is NULL:
        assert got is None, f"{expr} is outside the list: null, not {got!r}"
    elif want is PARAM_V:
        assert (type(got), got) == (int, PARAMS["v"]), f"{expr} picks $v ({PARAMS['v']!r}), not {got!r}"
    else:
        check_answer(got, ORACLE[case_id], where=f"{store} {expr}")


@pytest.mark.parametrize("store", STORES)
@pytest.mark.parametrize("graph", GRAPHS)
def test_the_fold_answers_what_the_general_route_answers(world, store, graph):
    fold = _answers(world, store, "literal_fold", graph)
    general = _answers(world, store, "literal_param_index", graph)
    assert not any(isinstance(v, Exception) for v in (*fold.values(), *general.values()))
    pairs = {i: (fold.get(i), general.get(i)) for i in general}
    assert {i: (type(a), a) for i, (a, _) in pairs.items()} == {i: (type(b), b) for i, (_, b) in pairs.items()}
