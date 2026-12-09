"""Spec 266 T029 (c), narrowed by the FR-026 exemption of Graph.KG.Cypher.Exec and Gen (spec Clarifications
2026-12-09): on a typed namespace the engine answers on the SQL path only a native plan that compares a stored value.

The executor reads returned columns, sort keys and grouping keys typed (each value's marker, as the row readers read
it), so those plans run natively on a typed namespace. A comparison is still made on the stored bytes: an inline map
(`{k: 'x'}`), a WHERE comparison and a cross filter (`a.k = b.k`) are the reroutes kept, listed in
`native_plan.TYPED_REROUTES`. Each reroute is logged at debug level and counted (`_typed_rerouted_sql`); the live
answers are tests/e2e/test_266_us1_native_reroute_e2e.py and tests/e2e/test_266_fr017_native_e2e.py.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.cypher import native_plan
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.result import IVGResult

#: query -> the reroutes its plan keeps
REROUTED = {
    "MATCH (n:L) WHERE n.q > '3' RETURN n.node_id": ["comparison"],
    "MATCH (n:L {k: 'x'})-[:R]->(m) RETURN m.node_id": ["inline map"],
    "MATCH (a:L)-[:R]->(b) WHERE a.k = b.k RETURN a.node_id": ["cross filter"],
    "MATCH (n:L {k: 'x'}) WHERE n.q > '3' RETURN n.p": ["inline map", "comparison"],
}
#: plans that read stored values the executor types: they run natively on a typed namespace
TYPED_NATIVE = [
    "MATCH (n:L) RETURN n.p",
    "MATCH (n:L) RETURN n.node_id ORDER BY n.p",
    "MATCH (n:L) RETURN n.node_id, n.p ORDER BY n.p LIMIT 10",
    "MATCH (n:L)-[:R]->(m) RETURN m.p ORDER BY m.p",
    "MATCH (n:L)-[:R]->(m) RETURN m.p, count(*)",
    "MATCH (n:L) RETURN n.p, count(*)",
    "MATCH (n:L)-[:R]->(m) RETURN m.p AS p, count(*) AS c ORDER BY p",
    "MATCH (n:L) RETURN substring(n.p, 0, 2), count(*)",
    "MATCH (n:L)-[:R*1..3]->(m) RETURN DISTINCT m.p",
    "MATCH (n:L) WITH n.p AS x, count(*) AS c RETURN x, c",
]
IDS_ONLY = [
    "MATCH (n:L) RETURN n.node_id",
    "MATCH (n {node_id: 'a'})-[:R]->(m) RETURN m.node_id ORDER BY m.node_id",
    "MATCH (n:L)-[:R*1..3]->(m) RETURN DISTINCT m.node_id",
    "MATCH (n:L)-[:R]->(m) RETURN n.node_id, count(*)",
]


def _plan(q):
    plan = native_plan.plan_query(parse_query(q), {})
    assert plan is not None, f"no native plan for {q}"
    return plan


def test_the_kept_reroutes_are_the_three_comparisons():
    assert native_plan.TYPED_REROUTES == ("inline map", "comparison", "cross filter")


@pytest.mark.parametrize("q", sorted(REROUTED))
def test_a_plan_that_compares_a_stored_value_names_its_reroutes(q):
    assert native_plan.untyped_reads(_plan(q)) == REROUTED[q]


@pytest.mark.parametrize("q", TYPED_NATIVE + IDS_ONLY)
def test_a_plan_that_returns_sorts_or_groups_keeps_no_reroute(q):
    assert native_plan.untyped_reads(_plan(q)) == []


def _engine(typed):
    e = IRISGraphEngine(MagicMock(), native_cypher=True)
    e._adjacency_indexed_cached = True
    e._in_bulk_load = False
    e._native_privileges = lambda: True
    e._native_executor_cached = True
    e.__dict__["_typed_on"] = typed
    e._run_native_plan = MagicMock(side_effect=lambda plan, params: IVGResult(columns=list(plan["columns"]), rows=[]))
    return e


def test_a_typed_namespace_answers_a_comparing_plan_on_the_sql_path(caplog):
    e = _engine(True)
    with caplog.at_level(logging.DEBUG, logger="iris_vector_graph._engine.query"):
        for q in REROUTED:
            assert e._try_native(parse_query(q), {}) is None, q
    e._run_native_plan.assert_not_called()
    assert e._typed_rerouted_sql == len(REROUTED)
    assert any("typed" in r.getMessage() and r.levelno == logging.DEBUG for r in caplog.records)


@pytest.mark.parametrize("q", TYPED_NATIVE + IDS_ONLY[:1])
def test_a_typed_namespace_runs_a_returning_sorting_or_grouping_plan_natively(q):
    e = _engine(True)
    assert e._try_native(parse_query(q), {}) is not None
    assert getattr(e, "_typed_rerouted_sql", 0) == 0


def test_an_untyped_namespace_runs_a_comparing_plan_natively():
    e = _engine(False)
    for q in REROUTED:
        assert e._try_native(parse_query(q), {}) is not None, q
    assert getattr(e, "_typed_rerouted_sql", 0) == 0
