"""4.8.0: an engine built without ``embedding_dimension`` sets up a namespace at another width, read back live.

A LlamaIndex property-graph store on IVG found it: a second store in one namespace, for a model of another width,
raised ``EmbeddingIdentityConflict`` at ``initialize_schema()``. Its named graph's vectors go to a table of their own
at their own width (spec 227); the refusal was setup's check (``_refuse_width_change``) of the namespace's default
vector tables, which hold none of them. With no width, setup keeps those tables' width and checks nothing; with one,
it refuses as in 4.7.0.

The file's own namespace, made anew and set up at width 3 (the default tables empty, so a width-4 engine is refused),
and dropped at the end:

    IVG_NS_IVG470LXW=IVG470LXW1 pytest tests/e2e/test_480_setup_keeps_width_e2e.py
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import ns262, scratch_vars

NS = os.environ.get("IVG_NS_IVG470LXW", "")

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470LXW")]

A = 3  # the namespace's width
B = 4  # the named graph's
DEFAULT_TABLES = ("kg_NodeEmbeddings", "kg_NodeEmbeddings_optimized", "kg_EdgeEmbeddings")


def _widths(conn) -> dict:
    from iris_vector_graph.schema import GraphSchema

    cur = conn.cursor()
    out = {t: GraphSchema.get_embedding_dimension(cur, f"Graph_KG.{t}") for t in DEFAULT_TABLES}
    cur.close()
    return out


def _count(conn, table: str) -> int:
    cur = conn.cursor()
    cur.execute(f"SELECT COUNT(*) FROM Graph_KG.{table}")
    n = int(cur.fetchone()[0])
    cur.close()
    return n


@pytest.fixture(scope="module")
def namespace():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    from iris_vector_graph import IRISGraphEngine

    ns262.recreate(NS)
    conn = ns262.connect(NS)
    try:
        IRISGraphEngine(conn, embedding_dimension=A, namespace=NS).initialize_schema()
        yield conn
    finally:
        conn.close()
        make_scratch_namespace.drop(NS)


def test_the_namespace_is_at_width_a_with_empty_default_tables(namespace):
    assert _widths(namespace) == {t: A for t in DEFAULT_TABLES}
    assert [_count(namespace, t) for t in DEFAULT_TABLES] == [0, 0, 0]


def test_an_engine_at_another_width_is_still_refused(namespace):
    from iris_vector_graph import IRISGraphEngine
    from iris_vector_graph.exceptions import EmbeddingIdentityConflict

    with pytest.raises(EmbeddingIdentityConflict, match=f"embedding_dimension is {B}"):
        IRISGraphEngine(namespace, embedding_dimension=B, namespace=NS).initialize_schema()
    assert _widths(namespace) == {t: A for t in DEFAULT_TABLES}


def test_an_engine_with_no_width_sets_up_and_its_named_graph_holds_width_b(namespace):
    from iris_vector_graph import IRISGraphEngine

    eng = IRISGraphEngine(namespace, namespace=NS)  # embedding_dimension=None: keep the namespace's
    status = eng.initialize_schema()
    assert status["embedding_dimension"] == A
    assert eng.embedding_dimension is None
    assert _widths(namespace) == {t: A for t in DEFAULT_TABLES}

    graph = "g480wide"
    vectors = {"east": [1.0, 0.0, 0.0, 0.0], "north": [0.0, 1.0, 0.0, 0.0], "up": [0.0, 0.0, 0.0, 1.0]}
    eng.bulk_create_nodes([{"id": n, "labels": ["Dir"]} for n in vectors], graph=graph)
    eng.store_embeddings([{"node_id": n, "embedding": v} for n, v in vectors.items()], graph=graph)

    hits = eng.kg_KNN_VEC("[0.1, 0.9, 0.0, 0.2]", k=2, graph=graph)
    assert [n for n, _ in hits] == ["north", "up"]
    route = eng.resolve_route(graph)
    assert route is not None and route.dimension == B
    assert _widths(namespace) == {t: A for t in DEFAULT_TABLES}  # the default tables are as they were
    assert [_count(namespace, t) for t in DEFAULT_TABLES] == [0, 0, 0]


def test_setup_again_with_no_width_changes_nothing(namespace):
    from iris_vector_graph import IRISGraphEngine

    status = IRISGraphEngine(namespace, namespace=NS).initialize_schema()
    assert status["embedding_dimension"] == A
    assert _widths(namespace) == {t: A for t in DEFAULT_TABLES}
