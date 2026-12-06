"""4.9.0 plan item 10 (PR #14 claim 6), live: an aggregate over a window with no edges answers 0 or 0.0.

Worked by hand: ``src -CALLED-> dst`` at T+5 (weight 2) and T+650 (weight 5), T a multiple of 300. The window
``[T+301, T+649]`` holds neither: count 0, and sum, avg, min, max 0.0 (``get_temporal_aggregate``'s documented answer
for an empty window), through the engine and through the SQL store, which raised ``ValueError`` on ``float("None")``
and answered ``None``. A node with no ``CALLED`` edge at all answers the same. The window ``[T, T+1000]`` still
answers count 2, sum 7.0, avg 3.5, min 2.0, max 5.0.
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = [pytest.mark.e2e]

T = 1_900_000_200
METRICS = ("count", "sum", "avg", "min", "max")


@pytest.fixture(scope="module")
def g(iris_connection):
    from iris_vector_graph import IRISGraphEngine

    assert T % 300 == 0
    e = IRISGraphEngine(iris_connection)
    run = uuid.uuid4().hex[:8]
    src, dst, lone = f"r490w_{run}_src", f"r490w_{run}_dst", f"r490w_{run}_lone"
    written = e.bulk_create_edges_temporal([
        {"s": src, "p": "CALLED", "o": dst, "ts": T + 5, "w": 2.0},
        {"s": src, "p": "CALLED", "o": dst, "ts": T + 650, "w": 5.0},
    ])
    assert int(written) == 2
    yield e, src, lone


@pytest.mark.parametrize("who", ["src", "lone"])
@pytest.mark.parametrize("metric", METRICS)
def test_the_engine_answers_the_documented_zero(g, metric, who):
    e, src, lone = g
    got = e.get_temporal_aggregate(src if who == "src" else lone, "CALLED", metric, T + 301, T + 649)
    assert got == 0 and type(got) is (int if metric == "count" else float), (metric, got)


@pytest.mark.parametrize("metric", METRICS)
def test_the_sql_store_answers_zero(g, metric):
    e, src, _ = g
    assert e._store.get_temporal_aggregate(src, "CALLED", metric, T + 301, T + 649).rows == [[0.0]]


def test_a_window_with_the_edges_still_answers_them(g):
    e, src, _ = g
    got = {m: e.get_temporal_aggregate(src, "CALLED", m, T, T + 1000) for m in METRICS}
    assert got["count"] == 2
    assert {m: got[m] for m in METRICS[1:]} == pytest.approx({"sum": 7.0, "avg": 3.5, "min": 2.0, "max": 5.0})
