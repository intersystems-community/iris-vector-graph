"""4.9.0 item 3b: a KNN search keeps only the nodes a property predicate or an allow-list of node ids admits, inside
its one SQL statement.

Found by a LlamaIndex property-graph store built on IVG: ``kg_KNN_VEC`` took ``graph=`` and ``label_filter`` and
nothing else, so a caller who wanted "the nearest nodes whose ``doc_id`` is X" asked for many more than k and filtered
in Python, and missed a neighbour that ranked below the widened k. ``property_filters`` (``{key: value}``, every pair
must hold) and ``node_ids`` (the ids a neighbour may have) are now conditions of the KNN statement itself, so ``TOP k``
counts only the nodes that pass (AGENTS.md hard rule 1: no Python post-processing of SQL results).

What these pin, on a fake cursor: the conditions are in the statement, every value is bound (a property's key and
value, each allowed id; the allow-list of more than 500 ids as one JSON parameter, because IRIS refuses a statement of
1000 or more parameters), the rows the statement answers are the method's answer, and refusals come before any
search. tests/e2e/test_490_knn_filter_e2e.py runs them against IRIS for the known answers and reads the plans.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.engine import IRISGraphEngine
from tests.unit.route_fakes_227 import teach_registry_route

GRAPH = "ivg490-knn"
Q = "[0.1,0.2,0.3,0.4]"


def _engine():
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = None
    cursor.description = []
    engine = IRISGraphEngine(conn, embedding_dimension=4)
    teach_registry_route(cursor, GRAPH)
    cursor.execute.reset_mock()
    return engine, cursor


def _knn_calls(cursor):
    """``(sql, params)`` of each statement that scores vectors, whitespace-normalised."""
    out = []
    for c in cursor.execute.call_args_list:
        if c.args and "VECTOR_COSINE" in str(c.args[0]):
            out.append((" ".join(str(c.args[0]).split()), list(c.args[1]) if len(c.args) > 1 else []))
    return out


def test_a_property_filter_is_an_exists_on_rdf_props_scoped_to_the_graph_and_bound():
    eng, cur = _engine()
    eng.kg_KNN_VEC(Q, k=3, graph=GRAPH, property_filters={"doc_id": "d-17"})
    [(sql, params)] = _knn_calls(cur)
    assert "EXISTS (SELECT 1 FROM Graph_KG.rdf_props" in sql
    assert "P0.s = n.node_id" in sql and "COALESCE(P0.graph_id, '') = COALESCE(?, '')" in sql
    assert 'P0."key" = ?' in sql and "P0.val = ?" in sql
    assert "d-17" not in sql and "doc_id" not in sql
    assert params == [3, Q, GRAPH, GRAPH, "doc_id", "d-17"]


def test_the_statement_keeps_top_order_by_and_the_vector_function():
    """The shape IRIS needs before it can answer from the HNSW index: TOP, ORDER BY the cosine DESC."""
    eng, cur = _engine()
    eng.kg_KNN_VEC(Q, k=3, graph=GRAPH, property_filters={"a": 1}, node_ids=["x"])
    [(sql, _)] = _knn_calls(cur)
    assert sql.startswith("SELECT TOP ? n.node_id, VECTOR_COSINE(n.emb, TO_VECTOR(?, DOUBLE)) AS score")
    assert sql.endswith("ORDER BY score DESC")


def test_every_pair_must_hold():
    eng, cur = _engine()
    eng.kg_KNN_VEC(Q, k=3, graph=GRAPH, property_filters={"doc_id": "d-17", "lang": "en"})
    [(sql, params)] = _knn_calls(cur)
    assert sql.count("EXISTS (SELECT 1 FROM Graph_KG.rdf_props") == 2
    assert params[-6:] == [GRAPH, "doc_id", "d-17", GRAPH, "lang", "en"]


def test_a_number_is_bound_as_the_python_writers_store_it():
    eng, cur = _engine()
    eng.kg_KNN_VEC(Q, k=3, graph=GRAPH, property_filters={"year": 2024, "score": 0.5})
    [(_, params)] = _knn_calls(cur)
    assert params[-6:] == [GRAPH, "year", 2024, GRAPH, "score", 0.5]


def test_a_boolean_matches_every_spelling_a_stored_boolean_has():
    """prop_values: 'true'; rows written before it hold '1' or 'True'."""
    eng, cur = _engine()
    eng.kg_KNN_VEC(Q, k=3, graph=GRAPH, property_filters={"active": True})
    [(sql, params)] = _knn_calls(cur)
    assert "P0.val IN (?, ?, ?)" in sql
    assert params[-4:] == ["active", "true", "1", "True"]


def test_a_short_allow_list_is_an_in_list_of_bound_ids():
    eng, cur = _engine()
    eng.kg_KNN_VEC(Q, k=2, graph=GRAPH, node_ids=["a'b", "c", "c"])
    [(sql, params)] = _knn_calls(cur)
    assert "n.node_id IN (?, ?)" in sql
    assert "a'b" not in sql
    assert params == [2, Q, GRAPH, "a'b", "c"]


def test_a_long_allow_list_is_one_bound_json_parameter():
    """IRIS refuses a statement of 1000 parameters or more (SQLCODE -1 at Prepare, measured on 2026.3), so more than
    500 ids go in as one JSON array read by JSON_TABLE in a derived table (the CTE form is refused by xDBC)."""
    ids = [f"id{i}" for i in range(501)]
    eng, cur = _engine()
    eng.kg_KNN_VEC(Q, k=2, graph=GRAPH, node_ids=ids)
    [(sql, params)] = _knn_calls(cur)
    assert "n.node_id IN (SELECT jt.id FROM (SELECT ? AS j) d, JSON_TABLE(d.j, '$[*]'" in sql
    assert "id17" not in sql
    assert json.loads(params[-1]) == ids
    assert len(params) == 4


def test_an_empty_allow_list_answers_nothing_and_searches_nothing():
    eng, cur = _engine()
    assert eng.kg_KNN_VEC(Q, k=2, graph=GRAPH, node_ids=[]) == []
    assert _knn_calls(cur) == []


def test_the_filters_combine_with_the_label_and_the_seed_node():
    eng, cur = _engine()
    cur.fetchone.return_value = ("0.1,0.2,0.3,0.4",)
    eng.kg_KNN_VEC("seed", k=4, label_filter="Doc", graph=GRAPH, property_filters={"lang": "en"},
                   node_ids=["a", "b"])
    [(sql, params)] = _knn_calls(cur)
    assert "L.label = ?" in sql and "n.node_id != ?" in sql and "P0.val = ?" in sql and "n.node_id IN (?, ?)" in sql
    assert params == [4, Q, GRAPH, GRAPH, "Doc", "seed", GRAPH, "lang", "en", "a", "b"]


def test_the_answer_is_the_statements_rows_with_nothing_removed_in_python():
    """Rows the fake answers are returned as they are: the filter is the statement's, not a pass over its rows."""
    eng, cur = _engine()
    cur.fetchall.return_value = [("n1", 0.9), ("n2", 0.8)]
    got = eng.kg_KNN_VEC(Q, k=2, graph=GRAPH, property_filters={"lang": "en"}, node_ids=["n9"])
    assert got == [("n1", 0.9), ("n2", 0.8)]


@pytest.mark.parametrize(
    "kwargs, words",
    [
        ({"property_filters": ["lang", "en"]}, "property_filters"),
        ({"property_filters": {"": "en"}}, "key"),
        ({"property_filters": {1: "en"}}, "key"),
        ({"property_filters": {"lang": None}}, "None"),
        ({"property_filters": {"tags": ["a"]}}, "list"),
        ({"property_filters": {"m": {"a": 1}}}, "dict"),
        ({"property_filters": {"x": float("nan")}}, "finite"),
        ({"node_ids": "abc"}, "node_ids"),
        ({"node_ids": ["a", 3]}, "node_ids"),
    ],
)
def test_a_filter_it_cannot_express_is_refused_before_any_search(kwargs, words):
    eng, cur = _engine()
    with pytest.raises(ValueError, match=words):
        eng.kg_KNN_VEC(Q, k=2, graph=GRAPH, **kwargs)
    assert _knn_calls(cur) == []


def test_the_sql_fallback_carries_the_filters_too():
    """When the main statement fails, the fallback's statement is filtered the same way, never widened."""
    eng, cur = _engine()
    first = {"done": False}
    real = cur.execute.side_effect

    def execute(sql, params=None):
        if "VECTOR_COSINE" in str(sql) and not first["done"]:
            first["done"] = True
            raise RuntimeError("[SQLCODE: <-400>] first statement fails")
        return real(sql, params) if real else None

    cur.execute.side_effect = execute
    eng.kg_KNN_VEC(Q, k=2, graph=GRAPH, property_filters={"lang": "en"}, node_ids=["a"])
    scoring = [" ".join(str(c.args[0]).split()) for c in cur.execute.call_args_list if "VECTOR_COSINE" in str(c.args[0])]
    assert len(scoring) >= 2
    for sql in scoring:
        assert "P0.val = ?" in sql and "n.node_id IN (?)" in sql, sql


def test_search_nodes_by_vector_and_the_operators_pass_the_filters_on():
    from iris_vector_graph.operators import IRISGraphOperators

    eng, _ = _engine()
    eng._probe_native_vec = lambda: True
    eng.kg_KNN_VEC = MagicMock(return_value=[])
    eng.search_nodes_by_vector([0.1, 0.2, 0.3, 0.4], k=2, graph=GRAPH, property_filters={"a": "b"}, node_ids=["x"])
    assert eng.kg_KNN_VEC.call_args.kwargs["property_filters"] == {"a": "b"}
    assert eng.kg_KNN_VEC.call_args.kwargs["node_ids"] == ["x"]

    ops = IRISGraphOperators.__new__(IRISGraphOperators)
    ops._engine = MagicMock()
    ops.kg_KNN_VEC(Q, k=2, graph=GRAPH, property_filters={"a": "b"}, node_ids=["x"])
    assert ops._engine.kg_KNN_VEC.call_args.kwargs["property_filters"] == {"a": "b"}
    assert ops._engine.kg_KNN_VEC.call_args.kwargs["node_ids"] == ["x"]
