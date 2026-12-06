"""4.9.0 plan item 10 (PR #14 claim 6): an aggregate over a window with no edges answers 0 or 0.0.

``get_temporal_aggregate`` documents that an empty window or an unknown metric gives ``0`` (count) or ``0.0``
(sum, avg, min, max), never ``None``. ``Graph.KG.TemporalIndex.GetAggregate`` answers ``""`` for an empty window's
min, max and avg, which the Native API can hand back as ``None``: the store took ``str(None)`` and raised
``ValueError: could not convert string to float: 'None'``. The engine answered ``None`` for a store with no rows, or a
row holding ``None``.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.result import IVGResult
from iris_vector_graph.stores.iris_sql_store import IRISGraphStore

METRICS = ("count", "sum", "avg", "min", "max")


def _store(answer):
    st = IRISGraphStore.__new__(IRISGraphStore)
    st._call_classmethod = MagicMock(return_value=answer)
    return st


@pytest.mark.parametrize("answer", [None, ""])
@pytest.mark.parametrize("metric", METRICS)
def test_the_store_answers_zero_for_an_empty_window(metric, answer):
    rows = _store(answer).get_temporal_aggregate("a", "p", metric, 0, 10).rows
    assert rows == [[0.0]]


@pytest.mark.parametrize("answer, value", [("2.5", 2.5), (3, 3.0), ("0", 0.0), (".5", 0.5)])
def test_the_store_still_reads_a_value(answer, value):
    assert _store(answer).get_temporal_aggregate("a", "p", "avg", 0, 10).rows == [[value]]


def _engine(store_result):
    e = IRISGraphEngine.__new__(IRISGraphEngine)
    e._store = MagicMock()
    e._store.get_temporal_aggregate.return_value = store_result
    return e


@pytest.mark.parametrize("rows", [[], [[None]]])
@pytest.mark.parametrize("metric", METRICS)
def test_the_engine_answers_the_documented_zero(metric, rows):
    got = _engine(IVGResult(columns=["value"], rows=rows)).get_temporal_aggregate("a", "p", metric, 0, 10)
    if metric == "count":
        assert got == 0 and type(got) is int
    else:
        assert got == 0.0 and type(got) is float


@pytest.mark.parametrize("answer", [None, ""])
@pytest.mark.parametrize("metric", METRICS)
def test_engine_over_the_sql_store_answers_the_documented_zero(metric, answer):
    e = IRISGraphEngine.__new__(IRISGraphEngine)
    e._store = _store(answer)
    got = e.get_temporal_aggregate("a", "p", metric, 0, 10)
    assert got == 0 and type(got) is (int if metric == "count" else float)
