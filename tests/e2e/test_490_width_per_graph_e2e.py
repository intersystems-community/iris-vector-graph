"""4.9.0 item 4: the embedding width belongs to each graph, read back live.

One namespace holds the default graph at width 3 and two named graphs at widths 4 and 5. Each is set up by an engine at
its own width: ``initialize_schema()`` for the default graph, ``initialize_schema(graph=...)`` for a named one, which
checks the engine's width only against that graph's routed tables (spec 227) and leaves the default vector tables as
they are. Each graph answers a nearest-neighbour query with its own known node, and every write path that stores an
embedding refuses a vector of another width in every graph, leaving the graph's stored vector as it was.

The file's own namespace, made anew and dropped at the end:

    IVG_NS_IVG470WPG=IVG470E1 pytest tests/e2e/test_490_width_per_graph_e2e.py
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import ns262, scratch_vars

NS = os.environ.get("IVG_NS_IVG470WPG", "")

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470WPG")]

DEFAULT = ""
GB = "wpg_b"
GC = "wpg_c"
GE = "wpg_e"  # emptied, then re-declared with rewidth
WIDTH = {DEFAULT: 3, GB: 4, GC: 5}
DEFAULT_TABLES = ("kg_NodeEmbeddings", "kg_NodeEmbeddings_optimized", "kg_EdgeEmbeddings")
NODES = ("p", "q", "r")
#: Per graph: the query and the node it is nearest to. One node id in three graphs, three different answers.
QUERY = {
    DEFAULT: ([0.9, 0.1, 0.2], "p"),
    GB: ([0.1, 0.9, 0.0, 0.3], "q"),
    GC: ([0.0, 0.2, 0.95, 0.0, 0.1], "r"),
}
#: Per graph: an edge query and the edge it is nearest to.
EDGE_QUERY = {
    DEFAULT: ([0.1, 0.0, 0.95], ("q", "NEAR", "r")),
    GB: ([0.9, 0.0, 0.1, 0.0], ("p", "NEAR", "q")),
    GC: ([0.0, 0.1, 0.0, 0.0, 0.9], ("q", "NEAR", "r")),
}


def _basis(width: int, i: int) -> list:
    return [1.0 if j == i else 0.0 for j in range(width)]


def _node_vectors(graph: str) -> dict:
    w = WIDTH[graph]
    return {n: _basis(w, i) for i, n in enumerate(NODES)}


def _edge_vectors(graph: str) -> dict:
    """p->q and q->r: the first on the graph's first axis, the second on its last."""
    w = WIDTH[graph]
    return {("p", "NEAR", "q"): _basis(w, 0), ("q", "NEAR", "r"): _basis(w, w - 1)}


def _default_widths(conn) -> dict:
    from iris_vector_graph.schema import GraphSchema

    cur = conn.cursor()
    try:
        return {t: GraphSchema.get_embedding_dimension(cur, f"Graph_KG.{t}") for t in DEFAULT_TABLES}
    finally:
        cur.close()


def _column_width(conn, table: str):
    from iris_vector_graph.schema import GraphSchema

    cur = conn.cursor()
    try:
        return GraphSchema.get_embedding_dimension(cur, f"Graph_KG.{table}")
    finally:
        cur.close()


def _count(conn, table: str) -> int:
    cur = conn.cursor()
    try:
        cur.execute(f"SELECT COUNT(*) FROM Graph_KG.{table}")
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def _engine(conn, graph: str, **kwargs):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=kwargs.pop("width", WIDTH.get(graph)), namespace=NS, **kwargs)


def _setup(conn, graph: str, **kwargs):
    eng = _engine(conn, graph, width=kwargs.pop("width", WIDTH.get(graph)))
    status = eng.initialize_schema(**({} if graph == DEFAULT else {"graph": graph}), **kwargs)
    return eng, status


def _close(a, b) -> bool:
    return len(a) == len(b) and all(abs(x - y) < 1e-9 for x, y in zip(a, b))


@pytest.fixture(scope="module")
def namespace():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    ns262.recreate(NS)
    conn = ns262.connect(NS)
    try:
        engines = {}
        for graph in (DEFAULT, GB, GC):
            eng, status = _setup(conn, graph)
            engines[graph] = eng
            g = None if graph == DEFAULT else graph
            eng.bulk_create_nodes([{"id": n, "labels": ["Dir"]} for n in NODES], graph=g)
            eng.bulk_create_edges([{"source_id": s, "predicate": p, "target_id": o}
                                   for s, p, o in _edge_vectors(graph)], graph=g)
            eng.store_embeddings([{"node_id": n, "embedding": v} for n, v in _node_vectors(graph).items()], graph=g)
            eng.store_edge_embeddings([{"s": s, "p": p, "o_id": o, "embedding": v}
                                       for (s, p, o), v in _edge_vectors(graph).items()], graph=g)
        yield conn, engines
    finally:
        conn.close()
        make_scratch_namespace.drop(NS)


def test_the_default_tables_keep_the_default_graphs_width(namespace):
    conn, _ = namespace
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}
    assert _count(conn, "kg_NodeEmbeddings") == 3  # the default graph's three, and no named graph's
    assert _count(conn, "kg_EdgeEmbeddings") == 2


@pytest.mark.parametrize("graph", [GB, GC])
def test_each_named_graphs_routes_are_declared_at_its_width(namespace, graph):
    conn, engines = namespace
    eng = engines[graph]
    for kind in ("node", "edge"):
        route = eng.resolve_route(graph, kind=kind)
        assert route is not None, kind
        assert route.dimension == WIDTH[graph]
        assert _column_width(conn, route.table_name) == WIDTH[graph]


@pytest.mark.parametrize("graph", [DEFAULT, GB, GC])
def test_each_graph_answers_its_own_nearest_neighbour(namespace, graph):
    _, engines = namespace
    query, nearest = QUERY[graph]
    hits = engines[graph].kg_KNN_VEC(str(query), k=1, graph=None if graph == DEFAULT else graph)
    assert [n for n, _ in hits] == [nearest]


@pytest.mark.parametrize("graph", [DEFAULT, GB, GC])
def test_each_graph_answers_its_own_nearest_edge(namespace, graph):
    _, engines = namespace
    query, nearest = EDGE_QUERY[graph]
    hits = engines[graph].edge_vector_search(query, top_k=1, graph=None if graph == DEFAULT else graph)
    assert [(h["s"], h["p"], h["o_id"]) for h in hits] == [nearest]


@pytest.mark.parametrize("graph", [GB, GC])
def test_setup_again_for_a_named_graph_finds_its_routes_unchanged(namespace, graph):
    conn, _ = namespace
    eng, status = _setup(conn, graph)
    routes = {eng.resolve_route(graph, kind=k).table_name for k in ("node", "edge")}
    assert {t.rsplit(".", 1)[-1] for t in status["graph_width"]["unchanged"]} == routes
    assert status["graph_width"]["altered"] == [] and status["graph_width"]["needs_manual_migration"] == []
    assert status["embedding_dimension"] == 3  # the default graph's, kept
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}


def test_an_engine_at_a_named_graphs_width_is_still_refused_for_the_default_graph(namespace):
    from iris_vector_graph.exceptions import EmbeddingIdentityConflict

    conn, _ = namespace
    with pytest.raises(EmbeddingIdentityConflict, match="embedding_dimension is 4"):
        _engine(conn, GB).initialize_schema()
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}


def test_setup_at_another_width_for_a_graph_holding_vectors_lists_it_and_changes_nothing(namespace):
    conn, engines = namespace
    route = engines[GB].resolve_route(GB)
    eng, status = _setup(conn, GB, width=5)
    assert f"Graph_KG.{route.table_name}" in status["graph_width"]["needs_manual_migration"]
    assert _column_width(conn, route.table_name) == 4
    assert eng.get_embedding("q", graph=GB)["embedding"] == _basis(4, 1)


def test_an_emptied_route_at_another_width_is_refused_then_re_declared_with_rewidth(namespace):
    from iris_vector_graph.exceptions import EmbeddingIdentityConflict

    conn, engines = namespace
    eng = _engine(conn, GB)  # width 4
    eng.bulk_create_nodes([{"id": n, "labels": ["Dir"]} for n in NODES], graph=GE)
    eng.store_embedding("p", _basis(4, 0), graph=GE)
    table = eng.resolve_route(GE).table_name
    cur = conn.cursor()
    cur.execute(f"DELETE FROM Graph_KG.{table}")
    conn.commit()
    cur.close()

    with pytest.raises(EmbeddingIdentityConflict) as info:
        _setup(conn, GE, width=6)
    assert info.value.table_name == table and info.value.graph_id == GE
    assert _column_width(conn, table) == 4

    six, status = _setup(conn, GE, width=6, rewidth=True)
    assert status["graph_width"]["altered"] == [f"Graph_KG.{table}"]
    assert _column_width(conn, table) == 6
    assert six.resolve_route(GE).dimension == 6
    six.store_embeddings([{"node_id": n, "embedding": _basis(6, i + 3)} for i, n in enumerate(NODES)], graph=GE)
    assert [n for n, _ in six.kg_KNN_VEC(str([0, 0, 0, 0.1, 0.2, 0.9]), k=1, graph=GE)] == ["r"]
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}
    for graph in (DEFAULT, GB, GC):  # nobody else's vectors moved
        assert engines[graph].get_embedding("q", graph=graph or None)["embedding"] == _node_vectors(graph)["q"]


# ---------------------------------------------------------------- every write path, every graph, the wrong width


def _wrong(graph: str) -> list:
    return [0.5] * (WIDTH[graph] + 1)


def _right(graph: str) -> list:
    w = WIDTH[graph]
    return [0.5] * w


def _assert_node_vector_kept(eng, graph):
    got = eng.get_embedding("p", graph=graph or None)
    assert got is not None and _close(got["embedding"], _node_vectors(graph)["p"])


def _assert_edge_vector_kept(eng, graph):
    query, nearest = EDGE_QUERY[graph]
    hits = eng.edge_vector_search(query, top_k=1, graph=graph or None)
    assert [(h["s"], h["p"], h["o_id"]) for h in hits] == [nearest]
    assert hits[0]["score"] > 0.89


GRAPHS = [DEFAULT, GB, GC]


@pytest.mark.parametrize("graph", GRAPHS)
def test_store_embedding_refuses_another_width(namespace, graph):
    _, engines = namespace
    eng = engines[graph]
    with pytest.raises(ValueError):
        eng.store_embedding("p", _wrong(graph), graph=graph or None)
    _assert_node_vector_kept(eng, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_store_embedding_from_an_engine_at_another_graphs_width_is_refused(namespace, graph):
    """The width is the graph's, not the writing engine's: the default graph's engine (width 3) writing a 3-wide
    vector into a named graph is refused there, and a named graph's engine into the default graph."""
    _, engines = namespace
    other = GB if graph == DEFAULT else DEFAULT
    with pytest.raises(ValueError):
        engines[other].store_embedding("p", _right(other), graph=graph or None)
    _assert_node_vector_kept(engines[graph], graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_store_embeddings_refuses_another_width(namespace, graph):
    _, engines = namespace
    eng = engines[graph]
    with pytest.raises(ValueError):
        eng.store_embeddings([{"node_id": "p", "embedding": _wrong(graph)}], graph=graph or None)
    _assert_node_vector_kept(eng, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_store_edge_embedding_refuses_another_width(namespace, graph):
    _, engines = namespace
    eng = engines[graph]
    with pytest.raises(ValueError):
        eng.store_edge_embedding("p", "NEAR", "q", _wrong(graph), graph=graph or None)
    _assert_edge_vector_kept(eng, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_store_edge_embeddings_refuses_another_width(namespace, graph):
    _, engines = namespace
    eng = engines[graph]
    with pytest.raises(ValueError):
        eng.store_edge_embeddings([{"s": "p", "p": "NEAR", "o_id": "q", "embedding": _wrong(graph)}],
                                  graph=graph or None)
    _assert_edge_vector_kept(eng, graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_embed_nodes_refuses_another_width(namespace, graph):
    conn, engines = namespace
    eng = _engine(conn, graph, embedder=lambda text: _wrong(graph))
    out = eng.embed_nodes(node_ids=["p"], force=True, graph=graph or None)
    assert out["embedded"] == 0 and out["errors"] == 1
    _assert_node_vector_kept(engines[graph], graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_embed_edges_refuses_another_width(namespace, graph):
    conn, engines = namespace
    eng = _engine(conn, graph, embedder=lambda text: _wrong(graph))
    out = eng.embed_edges(predicate="NEAR", force=True, graph=graph or None)
    assert out["embedded"] == 0 and out["errors"] == 2
    _assert_edge_vector_kept(engines[graph], graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_the_embed_queue_refuses_another_width(namespace, graph):
    conn, engines = namespace
    eng = _engine(conn, graph, embedder=lambda text: _wrong(graph))
    assert eng.enqueue_for_embedding(node_ids=["p"], graph=graph or None) == 1
    out = eng.process_embed_queue(batch_size=10)
    assert out == {"processed": 0, "errors": 1}
    _assert_node_vector_kept(engines[graph], graph)


@pytest.mark.parametrize("graph", GRAPHS)
def test_each_write_path_stores_the_graphs_width(namespace, graph):
    """The right width lands, through every path, in the graph it names: the stored vector reads back."""
    conn, engines = namespace
    eng = engines[graph]
    g = graph or None
    w = WIDTH[graph]
    eng.create_node("s1", labels=["Dir"], graph=g)
    eng.create_node("s2", labels=["Dir"], graph=g)
    eng.create_node("s3", labels=["Dir"], graph=g)
    eng.create_edge("s1", "PATH", "s2", graph=g)
    ones, half = [1.0] * w, [0.5] * (w - 1) + [-1.0]  # neither near any NEAR edge's basis vector

    def edge():
        return eng.edge_vector_search(ones, top_k=1, graph=g)[0]

    eng.store_embedding("s1", _basis(w, 0), graph=g)
    assert eng.get_embedding("s1", graph=g)["embedding"] == _basis(w, 0)
    eng.store_embeddings([{"node_id": "s2", "embedding": _basis(w, 1)}], graph=g)
    assert eng.get_embedding("s2", graph=g)["embedding"] == _basis(w, 1)
    eng.store_edge_embedding("s1", "PATH", "s2", ones, graph=g)
    assert (edge()["s"], edge()["o_id"], round(edge()["score"], 6)) == ("s1", "s2", 1.0)
    eng.store_edge_embeddings([{"s": "s1", "p": "PATH", "o_id": "s2", "embedding": half}], graph=g)
    assert eng.edge_vector_search(half, top_k=1, graph=g)[0]["o_id"] == "s2"
    embedder = _engine(conn, graph, embedder=lambda text: ones)
    assert embedder.embed_nodes(node_ids=["s3"], force=True, graph=g)["embedded"] == 1
    assert eng.get_embedding("s3", graph=g)["embedding"] == ones
    assert embedder.embed_edges(predicate="PATH", force=True, graph=g)["embedded"] == 1
    assert (edge()["s"], edge()["o_id"], round(edge()["score"], 6)) == ("s1", "s2", 1.0)
    assert embedder.enqueue_for_embedding(node_ids=["s2"], graph=g) == 1
    assert embedder.process_embed_queue(batch_size=10) == {"processed": 1, "errors": 0}
    assert eng.get_embedding("s2", graph=g)["embedding"] == ones  # the queue's
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}
