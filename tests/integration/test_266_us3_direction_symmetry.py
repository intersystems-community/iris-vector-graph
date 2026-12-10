"""Spec 266 T045b (US3, constitution VII): each typed filter, sort, DISTINCT and grouping answers the same, and as
openCypher answers it, whichever direction the pattern is spelled in.

One hub node points at a target per value. The target holds the value as its property ``p`` (``create_node``) and the
relationship holds it as its property ``p`` (Cypher ``CREATE ... {p: $v}``), each written by a 4.9.0 writer; one target
and its relationship hold no ``p``. Each form reads ``b.p`` (node) or ``r.p`` (relationship) on the SQL route
(``native_cypher=False``) and on the engine's default, which runs a plan it compiled natively where it has one,
spelled ``(a)-[r:R]->(b)``, ``(b)<-[r:R]-(a)`` and ``(a)-[r:R]-(b)``. The three answers are equal, and equal to the
answer tests/fixtures/cypher_compare.py (the TCK's rules) derives from the values written, never one IVG gave.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Tuple

import pytest

from tests.fixtures import cypher_compare as cc

pytestmark = pytest.mark.requires_database

LABEL, REL = "DS266U3", "DS266U3R"
MISSING = object()
#: one target per entry; the repeats give DISTINCT and grouping classes of more than one row, and MISSING a target
#: (and relationship) with no ``p``
VALUES: List[Any] = [
    1, 1, 2, 10, 1.0, 0.95, -3, True, True, False, "true", "1", "1", "10", "2", "a", "", [1, 2], ["1"], MISSING,
]
#: the value a read answers for each target: null where nothing is stored
READ = [None if v is MISSING else v for v in VALUES]

#: (operator, probe) for ``X <op> $v``
PARAM_FILTERS: List[Tuple[str, Any]] = [
    ("=", 1), ("=", 1.0), ("=", True), ("=", "1"), ("=", "true"), ("=", [1, 2]),
    ("<>", 1), ("<>", "true"), ("<", 2), ("<", "b"), (">=", 2), (">=", "10"),
]
#: (Cypher literal, operator, the literal's value) for ``X <op> <literal>``
LITERAL_FILTERS: List[Tuple[str, str, Any]] = [
    ("true", "=", True), ("1", "=", 1), ("'1'", "=", "1"), ("2", ">=", 2), ("'2'", "<", "2"),
]
IN_PROBES: List[List[Any]] = [[1, "true"], [False, "a", 10]]


@pytest.fixture
def eng(iris_connection, iris_master_cleanup, node_graph_reset):
    from iris_vector_graph.engine import IRISGraphEngine

    e = IRISGraphEngine(iris_connection, embedding_dimension=4)
    if not e._typed_storage:
        e.initialize_schema()
        e = IRISGraphEngine(iris_connection, embedding_dimension=4)
    assert e._typed_storage, "initialize_schema() did not turn typed storage on"
    return e


@pytest.fixture
def hub(eng) -> Tuple[str, List[str]]:
    """The hub's id and each target's id, in VALUES order."""
    tag = f"ds266u3_{uuid.uuid4().hex[:8]}_"
    a = tag + "hub"
    assert eng.create_node(a, labels=[LABEL])
    targets = []
    for i, v in enumerate(VALUES):
        b = f"{tag}{i:02d}"
        props = {} if v is MISSING else {"p": v}
        assert eng.create_node(b, labels=[LABEL], properties=props) is not False
        if v is MISSING:
            q, params = f"MATCH (a {{node_id: $a}}), (b {{node_id: $b}}) CREATE (a)-[:{REL}]->(b)", {"a": a, "b": b}
        else:
            q, params = (f"MATCH (a {{node_id: $a}}), (b {{node_id: $b}}) CREATE (a)-[:{REL} {{p: $v}}]->(b)",
                         {"a": a, "b": b, "v": v})
        res = eng.execute_cypher(q, params)
        assert not res.error, res.error
        targets.append(b)
    eng.conn.commit()
    # the state the writers left, before any form reads it: one relationship per target
    cur = eng.conn.cursor()
    cur.execute("SELECT COUNT(*) FROM Graph_KG.rdf_edges WHERE s = ? AND p = ?", [a, REL])
    assert cur.fetchone()[0] == len(VALUES)
    return a, targets


def _engine(eng, route):
    from iris_vector_graph.engine import IRISGraphEngine

    return IRISGraphEngine(eng.conn, embedding_dimension=4, native_cypher=False) if route == "sql" else eng


def _unordered(rows: List[list]) -> List[list]:
    """Rows in one order whatever order they came in: by their first column's openCypher order, then their text."""
    return sorted(rows, key=lambda r: (cc.order_key(r[0]), repr(r)))


def _three_ways(eng, tail: str, params: Dict[str, Any], ordered: bool = False) -> List[list]:
    """The rows of `tail` after the canonical, mirror and undirected match; asserts the three agree (as lists when
    `tail` orders its rows, else as bags)."""
    shapes = {
        "canonical": f"MATCH (a {{node_id: $a}})-[r:{REL}]->(b) ",
        "mirror": f"MATCH (b)<-[r:{REL}]-(a {{node_id: $a}}) ",
        "undirected": f"MATCH (a {{node_id: $a}})-[r:{REL}]-(b) ",
    }
    answers = {}
    for name, head in shapes.items():
        res = eng.execute_cypher(head + tail, params)
        assert not res.error, f"{name}: {res.error}"
        rows = [list(row) for row in res.rows]
        answers[name] = rows if ordered else _unordered(rows)
    assert answers["canonical"] == answers["mirror"] == answers["undirected"], f"direction asymmetry: {answers}"
    return answers["canonical"]


def _ids_where(targets: List[str], keep) -> List[str]:
    return sorted(b for b, v in zip(targets, READ) if keep(v) is True)


STORES = {"node": "b.p", "rel": "r.p"}
ROUTES = ("sql", "native")


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("store", sorted(STORES))
@pytest.mark.parametrize("op, probe", PARAM_FILTERS, ids=[f"{o}{p!r}" for o, p in PARAM_FILTERS])
@pytest.mark.parametrize("stage", ["match", "with"])
def test_a_parameter_filter_is_the_same_both_ways_and_answers_as_opencypher(eng, hub, store, route, op, probe, stage):
    """``WHERE X <op> $v`` on the matched property and on a WITH column of it."""
    a, targets = hub
    x = STORES[store]
    if stage == "match":
        tail = f"WHERE {x} {op} $v RETURN b.node_id"
    else:
        tail = f"WITH b, {x} AS x WHERE x {op} $v RETURN b.node_id"
    rows = _three_ways(_engine(eng, route), tail, {"a": a, "v": probe})
    assert sorted(r[0] for r in rows) == _ids_where(targets, lambda v: cc.compare(op, v, probe))


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("store", sorted(STORES))
@pytest.mark.parametrize("literal, op, value", LITERAL_FILTERS, ids=[f"{o}{lit}" for lit, o, _v in LITERAL_FILTERS])
def test_a_literal_filter_is_the_same_both_ways_and_answers_as_opencypher(eng, hub, store, route, literal, op, value):
    a, targets = hub
    rows = _three_ways(_engine(eng, route), f"WHERE {STORES[store]} {op} {literal} RETURN b.node_id", {"a": a})
    assert sorted(r[0] for r in rows) == _ids_where(targets, lambda v: cc.compare(op, v, value))


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("store", sorted(STORES))
@pytest.mark.parametrize("items", IN_PROBES, ids=[repr(i) for i in IN_PROBES])
def test_an_in_filter_is_the_same_both_ways_and_answers_as_opencypher(eng, hub, store, route, items):
    a, targets = hub
    rows = _three_ways(_engine(eng, route), f"WHERE {STORES[store]} IN $v RETURN b.node_id", {"a": a, "v": items})
    assert sorted(r[0] for r in rows) == _ids_where(targets, lambda v: cc.in_list(v, items))


def _sorted_ids(targets: List[str], descending: bool) -> List[str]:
    """Targets in ``ORDER BY X [DESC], b.node_id`` order: openCypher's order of the values (nulls last ascending,
    first descending), ties by id. Python's sort is stable under reverse=True, so ties keep the id order."""
    by_id = sorted(zip(targets, READ))
    return [b for b, _v in sorted(by_id, key=lambda bv: cc.order_key(bv[1]), reverse=descending)]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("store", sorted(STORES))
@pytest.mark.parametrize("stage", ["match", "with"])
@pytest.mark.parametrize("descending", [False, True], ids=["asc", "desc"])
def test_order_by_is_the_same_both_ways_and_orders_as_opencypher(eng, hub, store, route, stage, descending):
    a, targets = hub
    x, way = STORES[store], " DESC" if descending else ""
    if stage == "match":
        tail = f"RETURN b.node_id ORDER BY {x}{way}, b.node_id"
    else:
        tail = f"WITH b, {x} AS x RETURN b.node_id ORDER BY x{way}, b.node_id"
    rows = _three_ways(_engine(eng, route), tail, {"a": a}, ordered=True)
    assert [r[0] for r in rows] == _sorted_ids(targets, descending)


def _classes() -> List[List[Any]]:
    """The values written, as the rows DISTINCT keeps (cypher_compare.equivalent)."""
    classes: List[List[Any]] = []
    for v in READ:
        for c in classes:
            if cc.equivalent(c[0], v):
                c.append(v)
                break
        else:
            classes.append([v])
    return classes


def _match_classes(values: List[Any]) -> List[int]:
    """For each value read back, the index of the class it is equivalent to, of the same kind."""
    classes = _classes()
    out = []
    for v in values:
        hits = [i for i, c in enumerate(classes) if cc._kind(c[0]) == cc._kind(v) and cc.equivalent(c[0], v)]
        assert len(hits) == 1, f"{v!r} matches classes {hits}"
        out.append(hits[0])
    return out


#: a WITH column of a relationship leaf answers its DISTINCT as SELECT DISTINCT over the marked reading (``__t_x``), so
#: 1 and 1.0 stay two rows in every direction; 4.8.0 keeps them apart too (and folds '1' into 1): next release
WITH_REL_DISTINCT = pytest.mark.xfail(
    strict=True, reason="next release: WITH r.p AS x RETURN DISTINCT x keeps 1 and 1.0 as two rows (4.8.0 does too)")
DISTINCT_CASES = [
    pytest.param(stage, store, route, id=f"{stage}-{store}-{route}",
                 marks=[WITH_REL_DISTINCT] if (stage, store) == ("with", "rel") else [])
    for stage in ("match", "with") for store in sorted(STORES) for route in ROUTES
]


@pytest.mark.parametrize("stage, store, route", DISTINCT_CASES)
def test_distinct_is_the_same_both_ways_and_keeps_one_row_per_opencypher_value(eng, hub, store, route, stage):
    """'1' and 1, 'true' and true stay two rows; 1 and 1.0 are one; the missing property is one null row."""
    a, _targets = hub
    x = STORES[store]
    tail = f"RETURN DISTINCT {x} AS x" if stage == "match" else f"WITH {x} AS x RETURN DISTINCT x"
    rows = _three_ways(_engine(eng, route), tail, {"a": a})
    got = _match_classes([r[0] for r in rows])
    assert sorted(got) == list(range(len(_classes()))), f"rows {rows} against classes {_classes()}"


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("store", sorted(STORES))
def test_grouping_is_the_same_both_ways_and_counts_each_opencypher_value(eng, hub, store, route):
    a, _targets = hub
    rows = _three_ways(_engine(eng, route), f"RETURN {STORES[store]} AS x, count(*) AS c", {"a": a})
    classes = _classes()
    got = _match_classes([r[0] for r in rows])
    assert sorted(got) == list(range(len(classes))), f"rows {rows} against classes {classes}"
    assert {i: r[1] for i, r in zip(got, rows)} == {i: len(c) for i, c in enumerate(classes)}
