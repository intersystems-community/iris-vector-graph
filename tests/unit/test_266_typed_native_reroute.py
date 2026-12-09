"""Spec 266, the FR-026 exemption of Graph.KG.Cypher.Exec and Gen (spec Clarifications 2026-12-09) and US3: on a typed
namespace every native plan runs natively, comparisons included, and carries ``"typed": 1``.

With that key the executor reads every value the plan touches by its marker (returned columns, sort and grouping keys)
and makes every comparison (an inline map, a WHERE comparison, a cross filter) through Graph.KG.Cypher.TypedCmp.Cmp,
the comparison the SQL twin CY_JCMP_T makes. Without it (a 4.8.0 engine, or this one on a namespace with no typed
storage) the executor compares stored text as 4.8.0 does. No plan is sent to the SQL path for being typed: the list of
such reroutes is empty. The live answers are tests/e2e/test_266_filter_matrix_e2e.py (both surfaces) and
tests/e2e/test_266_fr017_native_e2e.py (the 4.8.0 wheel on an upgraded namespace).
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from iris_vector_graph.cypher import native_plan
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.result import IVGResult

#: plans that compare a stored value: an inline map, a WHERE comparison, a cross filter, and two at once
COMPARING = [
    "MATCH (n:L) WHERE n.q > '3' RETURN n.node_id",
    "MATCH (n:L {k: 'x'})-[:R]->(m) RETURN m.node_id",
    "MATCH (a:L)-[:R]->(b) WHERE a.k = b.k RETURN a.node_id",
    "MATCH (n:L {k: 'x'}) WHERE n.q > '3' RETURN n.p",
    "MATCH (p:L)-[:R*1..3]-(f:L) WHERE p.sid = $id AND f.first = $first RETURN DISTINCT f.sid ORDER BY f.sid LIMIT 20",
]
#: plans that read stored values without comparing them
READING = [
    "MATCH (n:L) RETURN n.p",
    "MATCH (n:L) RETURN n.node_id, n.p ORDER BY n.p LIMIT 10",
    "MATCH (n:L)-[:R]->(m) RETURN m.p, count(*)",
    "MATCH (n:L) RETURN substring(n.p, 0, 2), count(*)",
    "MATCH (n:L)-[:R*1..3]->(m) RETURN DISTINCT m.p",
]
IDS_ONLY = ["MATCH (n:L) RETURN n.node_id", "MATCH (n {node_id: 'a'})-[:R]->(m) RETURN m.node_id"]
PARAMS = {"id": "a", "first": "Ann"}


def _engine(typed):
    e = IRISGraphEngine(MagicMock(), native_cypher=True)
    e._adjacency_indexed_cached = True
    e._in_bulk_load = False
    e._native_privileges = lambda: True
    e._native_executor_cached = True
    e.__dict__["_typed_on"] = typed
    e._run_native_plan = MagicMock(side_effect=lambda plan, params: IVGResult(columns=list(plan["columns"]), rows=[]))
    return e


def _sent(e, q):
    assert e._try_native(parse_query(q), PARAMS) is not None, q
    return e._run_native_plan.call_args[0][0]


def test_no_plan_is_rerouted_for_being_typed():
    assert not hasattr(native_plan, "untyped_reads")
    assert not hasattr(native_plan, "TYPED_REROUTES")


@pytest.mark.parametrize("q", COMPARING + READING + IDS_ONLY)
def test_a_typed_namespace_runs_every_plan_natively_marked_typed(q):
    e = _engine(True)
    assert _sent(e, q).get("typed") == 1
    assert not hasattr(e, "_typed_rerouted_sql")


@pytest.mark.parametrize("q", COMPARING + READING + IDS_ONLY)
def test_an_untyped_namespace_sends_the_480_plan(q):
    """No "typed" key: the executor compares as 4.8.0 does, which the 4.8.0 wheel's plans rely on (FR-017)."""
    assert "typed" not in _sent(_engine(False), q)
