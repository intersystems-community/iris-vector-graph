"""4.9.0 item 3b: ``kg_KNN_VEC(..., property_filters=..., node_ids=...)`` answers the nearest nodes that pass the
filters, from one SQL statement, against a live namespace.

Found by a LlamaIndex property-graph store built on IVG: with ``graph=`` and ``label_filter`` only, a caller who wanted
"the nearest nodes whose ``lang`` is ``fr``" asked for a wider k and filtered in Python, and a neighbour ranked below
the widened k was lost.

The graph, worked by hand. In the named graph G, the query q = [1, 0, 0, 0] against

    n1 [1, .1, 0, 0]  lang en, doc d1   cosine 1/sqrt(1.01) = 0.99504
    n2 [1, .2, 0, 0]  lang en, doc d1          1/sqrt(1.04) = 0.98058
    n3 [1, .3, 0, 0]  lang en, doc d2          1/sqrt(1.09) = 0.95783
    n4 [1, .4, 0, 0]  lang en                  1/sqrt(1.16) = 0.92848
    t  [1, 1, 1, 1]   lang fr, year 2024, active true    1/2 = 0.5
    u  [0, 1, 0, 0]   lang fr, year 2023                      0.0
    o'q [0, 0, 1, 0]  lang de                                 0.0

The unfiltered top 3 is n1, n2, n3: t is not in it. With ``{"lang": "fr"}`` and k = 1 the answer is t at 0.5. Node n1
also exists in the default graph with ``lang: fr``: the filter reads G's properties, so n1 does not pass in G.

Then the plan: on a route of 5,000 tuned rows, EXPLAIN of the statement the call sends reads the route's HNSW index
(``idx_<route>_ann``) with the property filter tested on its way; a short allow-list is read through the route's
unique (graph_id, node_id) index and its rows scored exactly.

    IVG_NS_IVG470ADP=IVG470A1 pytest tests/e2e/test_490_knn_filter_e2e.py
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import uuid

import pytest

from tests.e2e import reading_role460 as rr
from tests.e2e import scratch_vars

NS = os.environ.get("IVG_NS_IVG470ADP", "")

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not rr.container_running(), reason=f"{rr.CONTAINER} is not running"),
    scratch_vars.requires("IVG_NS_IVG470ADP"),
]

Q = json.dumps([1.0, 0.0, 0.0, 0.0])
NODES = {
    "n1": ([1.0, 0.1, 0.0, 0.0], {"lang": "en", "doc": "d1"}),
    "n2": ([1.0, 0.2, 0.0, 0.0], {"lang": "en", "doc": "d1"}),
    "n3": ([1.0, 0.3, 0.0, 0.0], {"lang": "en", "doc": "d2"}),
    "n4": ([1.0, 0.4, 0.0, 0.0], {"lang": "en"}),
    "t": ([1.0, 1.0, 1.0, 1.0], {"lang": "fr", "year": 2024, "active": True}),
    "u": ([0.0, 1.0, 0.0, 0.0], {"lang": "fr", "year": 2023}),
    "o'q": ([0.0, 0.0, 1.0, 0.0], {"lang": "de"}),
}
COS = {
    "n1": 1 / math.sqrt(1.01),
    "n2": 1 / math.sqrt(1.04),
    "n3": 1 / math.sqrt(1.09),
    "n4": 1 / math.sqrt(1.16),
    "t": 0.5,
    "u": 0.0,
    "o'q": 0.0,
}


def _connect():
    import iris

    return iris.connect("localhost", rr.PORT, NS, "_SYSTEM", "SYS")


@pytest.fixture(scope="module")
def world():
    from iris_vector_graph import IRISGraphEngine

    conn = _connect()
    engine = IRISGraphEngine(conn, embedding_dimension=rr.DIM, namespace=NS)
    tag = "k" + uuid.uuid4().hex[:8]
    graph = "g490knn" + tag
    ids = {k: tag + k for k in NODES}
    for k, (vec, props) in NODES.items():
        assert engine.create_node(ids[k], labels=["Doc"], properties=props, graph=graph)
        assert engine.store_embedding(ids[k], vec, graph=graph)
    # the same id in the default graph, with the property the filter asks for: it must not pass in G
    engine.create_node(ids["n1"], labels=["Doc"], properties={"lang": "fr"})
    conn.commit()
    yield engine, conn, graph, ids
    engine.erase_graph(graph)
    engine.delete_node(ids["n1"], graph=None)
    conn.commit()
    conn.close()


def _named(rows, ids):
    inverse = {v: k for k, v in ids.items()}
    return [(inverse.get(r[0], r[0]), round(float(r[1]), 5)) for r in rows]


def _want(*names):
    return [(n, round(COS[n], 5)) for n in names]


def test_the_unfiltered_top_3_misses_t(world):
    engine, _, graph, ids = world
    assert _named(engine.kg_KNN_VEC(Q, k=3, graph=graph), ids) == _want("n1", "n2", "n3")


@pytest.mark.parametrize(
    "filters, k, answer",
    [
        ({"lang": "fr"}, 1, ("t",)),
        ({"lang": "fr"}, 5, ("t", "u")),
        ({"year": 2024}, 3, ("t",)),
        ({"active": True}, 3, ("t",)),
        ({"lang": "fr", "year": 2023}, 3, ("u",)),
        ({"doc": "d1"}, 5, ("n1", "n2")),
        ({"lang": "xx"}, 5, ()),
    ],
    ids=["lang-k1", "lang-k5", "int", "bool", "two-keys", "two-match", "none-match"],
)
def test_a_property_filter_answers_the_nearest_nodes_that_hold_it(world, filters, k, answer):
    engine, _, graph, ids = world
    assert _named(engine.kg_KNN_VEC(Q, k=k, graph=graph, property_filters=filters), ids) == _want(*answer)


def test_the_filter_reads_the_searched_graphs_properties(world):
    """n1 holds lang fr in the default graph, not in G."""
    engine, _, graph, ids = world
    got = _named(engine.kg_KNN_VEC(Q, k=1, graph=graph, property_filters={"lang": "fr"}), ids)
    assert got == _want("t")


def test_the_filters_combine_with_the_label_and_a_seed_node(world):
    engine, _, graph, ids = world
    got = engine.kg_KNN_VEC(Q, k=5, label_filter="Doc", graph=graph, property_filters={"doc": "d2"})
    assert _named(got, ids) == _want("n3")
    # seeded by n1's own vector: n1 is left out, and the nearest d1 node to it is n2
    got = engine.kg_KNN_VEC(ids["n1"], k=5, graph=graph, property_filters={"doc": "d1"})
    assert [n for n, _ in _named(got, ids)] == ["n2"]


def test_an_allow_list_answers_the_nearest_nodes_it_names(world):
    engine, _, graph, ids = world
    got = engine.kg_KNN_VEC(Q, k=1, graph=graph, node_ids=[ids["u"], ids["t"]])
    assert _named(got, ids) == _want("t")
    got = engine.kg_KNN_VEC(Q, k=5, graph=graph, node_ids=[ids["o'q"]])
    assert _named(got, ids) == _want("o'q")  # an id with a quote: bound, not spliced
    assert engine.kg_KNN_VEC(Q, k=5, graph=graph, node_ids=[]) == []


def test_a_long_allow_list_is_one_bound_parameter_and_answers_the_same(world):
    """700 ids, more than the 999 parameters IRIS takes in a statement would allow as an IN list."""
    engine, _, graph, ids = world
    allow = [ids["t"]] + [f"absent{i}" for i in range(700)] + [ids["u"], ids["n4"]]
    got = engine.kg_KNN_VEC(Q, k=2, graph=graph, node_ids=allow)
    assert _named(got, ids) == _want("n4", "t")


def test_the_allow_list_and_the_property_filter_both_hold(world):
    engine, _, graph, ids = world
    got = engine.kg_KNN_VEC(Q, k=5, graph=graph, node_ids=[ids["n1"], ids["t"], ids["u"]],
                            property_filters={"lang": "fr"})
    assert _named(got, ids) == _want("t", "u")


class _Recording:
    """The engine's connection, recording every statement its cursors execute."""

    def __init__(self, conn):
        self._conn = conn
        self.sent = []

    def cursor(self):
        real, sent = self._conn.cursor(), self.sent

        class _Cur:
            def execute(self, sql, params=None):
                sent.append((sql, list(params or [])))
                return real.execute(sql, params or [])

            def __getattr__(self, name):
                return getattr(real, name)

        return _Cur()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _statement(engine, conn, **kwargs):
    """The scoring statement ``kg_KNN_VEC(**kwargs)`` sent, with its parameters, and the call's answer."""
    rec = _Recording(conn)
    engine.conn = rec
    try:
        got = engine.kg_KNN_VEC(Q, **kwargs)
    finally:
        engine.conn = conn
    scoring = [(s, p) for s, p in rec.sent if "VECTOR_COSINE" in s]
    assert len(scoring) == 1, scoring
    return scoring[0], got


def test_the_statement_alone_gives_the_answer(world):
    """AGENTS.md hard rule 1: the filtered statement, run on a cursor of its own, answers exactly what the call
    answered; nothing is removed or reordered in Python."""
    engine, conn, graph, ids = world
    (sql, params), got = _statement(engine, conn, k=2, graph=graph, property_filters={"lang": "fr"},
                                    node_ids=[ids["t"], ids["u"], ids["n1"]])
    assert ids["t"] not in sql and "fr" not in sql  # every value bound
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        alone = [(str(r[0]), float(r[1])) for r in cur.fetchall()]
    finally:
        cur.close()
    assert alone == got
    assert _named(got, ids) == _want("t", "u")


# ------------------------------------------------------------------------------------------------ the plan


@pytest.fixture(scope="module")
def big(world):
    """A route of 5,000 rows, half of them lang a, tuned: the size at which IRIS's optimizer reads the HNSW index."""
    engine, conn, _, _ = world
    tag = "kb" + uuid.uuid4().hex[:6]
    graph = "g490knnbig" + tag
    rnd = random.Random(490)
    nodes = [{"id": f"{tag}{i:05d}", "labels": ["Doc"], "properties": {"lang": "a" if i % 2 else "b"}, "graph": graph}
             for i in range(5000)]
    engine.bulk_create_nodes(nodes)
    engine.store_embeddings(
        [{"node_id": n["id"], "embedding": [rnd.random() for _ in range(4)]} for n in nodes], graph=graph
    )
    table, route = engine._route_for_read(graph, None)
    assert route is not None and route.index_state == "present", (table, route)
    cur = conn.cursor()
    try:
        for t in (table, "rdf_props", "rdf_labels", "nodes"):
            cur.execute(f"TUNE TABLE Graph_KG.{t}")
    finally:
        cur.close()
    conn.commit()
    yield engine, conn, graph, table, [n["id"] for n in nodes]
    engine.erase_graph(graph)
    conn.commit()


def _literal(value) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _plan(conn, sql, params) -> str:
    """EXPLAIN's text for ``sql`` with ``params`` written in as literals (the driver takes no parameters with
    EXPLAIN: "Incorrect number of parameters"; IRIS makes each literal a parameter of the cached query again, so the
    plan is the bound statement's), the XML tags removed."""
    parts = sql.split("?")
    assert len(parts) == len(params) + 1, (sql, params)
    text_sql = parts[0] + "".join(_literal(p) + rest for p, rest in zip(params, parts[1:]))
    cur = conn.cursor()
    try:
        cur.execute("EXPLAIN " + text_sql)
        text = " ".join(str(r[0]) for r in cur.fetchall())
    finally:
        cur.close()
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))


def test_a_property_filtered_search_reads_the_hnsw_index(big):
    engine, conn, graph, table, _ = big
    (sql, params), got = _statement(engine, conn, k=5, graph=graph, property_filters={"lang": "a"})
    plan = _plan(conn, sql, params)
    print("\nproperty filter plan:", plan[:900])
    assert f"{table}(N).idx_{table}_ann" in plan, plan
    assert len(got) == 5


def test_the_unfiltered_and_the_label_filtered_search_read_it_too(big):
    engine, conn, graph, table, _ = big
    for kwargs in ({}, {"label_filter": "Doc"}):
        (sql, params), _ = _statement(engine, conn, k=5, graph=graph, **kwargs)
        assert f"{table}(N).idx_{table}_ann" in _plan(conn, sql, params), kwargs


def test_a_short_allow_list_is_read_by_node_id_and_scored_exactly(big):
    """Three ids: IRIS reads them through the route's unique key and scores those three, which is exact."""
    engine, conn, graph, table, names = big
    (sql, params), got = _statement(engine, conn, k=2, graph=graph, node_ids=names[:3])
    plan = _plan(conn, sql, params)
    print("\nshort allow-list plan:", plan[:900])
    assert f"{table}(N).uq_{table}" in plan, plan
    assert {g for g, _ in got} <= set(names[:3]) and len(got) == 2
