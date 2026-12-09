"""Spec 266 T029, option (c): on a typed namespace the engine answers on the SQL path any statement whose native plan
reads a stored node value, as a returned column, a sort key, a grouping key or a filter.

Graph.KG.Cypher.Exec reads a value's stored bytes with no marker (FR-026 keeps its body 4.8.0's), so a stored '[1, 2]'
marked "S" would come back as the list. A plan that reads only node ids (`__id`), and any plan on an untyped
namespace, runs natively as before. Each reroute is logged at debug level and counted (`_typed_rerouted_sql`). The
live answer is tests/e2e/test_266_us1_native_reroute_e2e.py.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.cypher import native_plan
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.result import IVGResult

READS = [
    "MATCH (n:L) RETURN n.p",
    "MATCH (n:L) RETURN n.node_id ORDER BY n.p",
    "MATCH (n:L)-[:R]->(m) RETURN m.p, count(*)",
    "MATCH (n:L) RETURN substring(n.p, 0, 2), count(*)",
    "MATCH (n:L) WHERE n.q > '3' RETURN n.node_id",
    "MATCH (n:L {k: 'x'})-[:R]->(m) RETURN m.node_id",
    "MATCH (a:L)-[:R]->(b) WHERE a.k = b.k RETURN a.node_id",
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


@pytest.mark.parametrize("q", READS)
def test_a_plan_that_reads_a_stored_value_says_so(q):
    assert native_plan.reads_stored_values(_plan(q))


@pytest.mark.parametrize("q", IDS_ONLY)
def test_a_plan_that_reads_only_ids_does_not(q):
    assert not native_plan.reads_stored_values(_plan(q))


def _engine(typed):
    e = IRISGraphEngine(MagicMock(), native_cypher=True)
    e._adjacency_indexed_cached = True
    e._in_bulk_load = False
    e._native_privileges = lambda: True
    e._native_executor_cached = True
    e.__dict__["_typed_on"] = typed
    e._run_native_plan = MagicMock(side_effect=lambda plan, params: IVGResult(columns=list(plan["columns"]), rows=[]))
    return e


def test_a_typed_namespace_answers_a_value_reading_plan_on_the_sql_path(caplog):
    e = _engine(True)
    with caplog.at_level(logging.DEBUG, logger="iris_vector_graph._engine.query"):
        assert e._try_native(parse_query(READS[0]), {}) is None
        assert e._try_native(parse_query(READS[1]), {}) is None
    e._run_native_plan.assert_not_called()
    assert e._typed_rerouted_sql == 2
    assert any("typed" in r.getMessage() and r.levelno == logging.DEBUG for r in caplog.records)


def test_a_typed_namespace_still_runs_an_ids_only_plan_natively():
    e = _engine(True)
    assert e._try_native(parse_query(IDS_ONLY[0]), {}) is not None
    assert getattr(e, "_typed_rerouted_sql", 0) == 0


def test_an_untyped_namespace_runs_a_value_reading_plan_natively():
    e = _engine(False)
    assert e._try_native(parse_query(READS[0]), {}) is not None
    assert getattr(e, "_typed_rerouted_sql", 0) == 0
