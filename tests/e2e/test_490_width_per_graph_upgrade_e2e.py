"""4.9.0 item 4 on a namespace 4.8.0 built: a named graph's width is checked against its own tables after the upgrade.

4.8.0 itself, run in a child interpreter from the v4.8.0 sources, sets the namespace up at width 3, then sets it up
again with an engine that has no width (4.8.0's way to keep it) and stores a named graph's vectors at width 4. 4.9.0
then sets up for that graph at width 4 (``initialize_schema(graph=...)``), which 4.8.0 refused with a width; finds its
routes unchanged; answers its known nearest neighbour; and still refuses the same engine for the default graph, and
keeps every width for an engine with none, as 4.8.0 did.

The 4.8.0 sources: the tag's worktree in ``~/.cache/ivg-bench/releases/v4.8.0``, made on first use
(scripts/fixtures/build_release_namespace.py ``release_worktree``, as the other upgrade tests take a release). The
file's own namespace, made anew and dropped at the end:

    IVG_NS_IVG470WPU=IVG470E2 pytest tests/e2e/test_490_width_per_graph_upgrade_e2e.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.e2e import ns262, scratch_vars

NS = os.environ.get("IVG_NS_IVG470WPU", "")

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470WPU")]

G = "wpu_b"
DEFAULT_TABLES = ("kg_NodeEmbeddings", "kg_NodeEmbeddings_optimized", "kg_EdgeEmbeddings")
VECTORS = {"east": [1.0, 0.0, 0.0, 0.0], "north": [0.0, 1.0, 0.0, 0.0], "up": [0.0, 0.0, 0.0, 1.0]}
QUERY, NEAREST = [0.1, 0.9, 0.0, 0.2], ["north", "up"]

#: Run by the 4.8.0 child: argv = sources, namespace, port, graph, vectors (JSON). Refuses any other package.
_AS_480 = """
import json, sys
from pathlib import Path

import iris
import iris_vector_graph
from iris_vector_graph import IRISGraphEngine

src = Path(sys.argv[1]).resolve()
origin = Path(iris_vector_graph.__file__).resolve()
if src not in origin.parents:
    sys.exit(f"iris_vector_graph imported from {origin}, not from {src}")
ns, port, graph, vectors = sys.argv[2], int(sys.argv[3]), sys.argv[4], json.loads(sys.argv[5])
conn = iris.connect("localhost", port, ns, "_SYSTEM", "SYS")
IRISGraphEngine(conn, embedding_dimension=3, namespace=ns).initialize_schema()
eng = IRISGraphEngine(conn, namespace=ns)
eng.initialize_schema()  # 4.8.0: no width keeps the namespace's
eng.bulk_create_nodes([{"id": n, "labels": ["Dir"]} for n in vectors], graph=graph)
eng.store_embeddings([{"node_id": n, "embedding": v} for n, v in vectors.items()], graph=graph)
print(json.dumps({"route": eng.resolve_route(graph).table_name}))
conn.close()
"""


def _sources_480() -> Path:
    """v4.8.0's worktree; its pyproject says 4.8.0 (``__version__`` reads the installed distribution's metadata, so
    it cannot say which sources were imported)."""
    from build_release_namespace import release_worktree  # scripts/fixtures, on the path through ns262

    tree = release_worktree("v4.8.0")
    assert 'version = "4.8.0"' in (tree / "pyproject.toml").read_text()
    return tree


def _default_widths(conn) -> dict:
    from iris_vector_graph.schema import GraphSchema

    cur = conn.cursor()
    try:
        return {t: GraphSchema.get_embedding_dimension(cur, f"Graph_KG.{t}") for t in DEFAULT_TABLES}
    finally:
        cur.close()


@pytest.fixture(scope="module")
def namespace():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    src = _sources_480()
    ns262.recreate(NS)
    try:
        env = dict(os.environ, PYTHONPATH=str(src), IVG_FORCE_CLASS_DEPLOY="1")
        child = subprocess.run([sys.executable, "-c", _AS_480, str(src), NS, str(ns262.PORT), G, json.dumps(VECTORS)],
                               capture_output=True, text=True, env=env, cwd=str(src), timeout=1800)
        assert child.returncode == 0, child.stderr[-3000:]
        built = json.loads(child.stdout.strip().splitlines()[-1])
        conn = ns262.connect(NS)
        try:
            yield conn, built["route"]
        finally:
            conn.close()
    finally:
        make_scratch_namespace.drop(NS)


def _engine(conn, width):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=width, namespace=NS)


def test_4_8_0_left_the_default_tables_at_3_and_the_graph_at_4(namespace):
    from iris_vector_graph.schema import GraphSchema

    conn, route = namespace
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}
    cur = conn.cursor()
    assert GraphSchema.get_embedding_dimension(cur, f"Graph_KG.{route}") == 4
    cur.close()


def test_4_9_0_sets_up_for_the_graph_at_its_width_and_finds_its_route_unchanged(namespace):
    conn, route = namespace
    eng = _engine(conn, 4)
    status = eng.initialize_schema(graph=G)
    assert status["graph_width"]["unchanged"] == [f"Graph_KG.{route}"]
    assert status["graph_width"]["altered"] == [] and status["graph_width"]["needs_manual_migration"] == []
    assert status["embedding_dimension"] == 3
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}
    assert [n for n, _ in eng.kg_KNN_VEC(str(QUERY), k=2, graph=G)] == NEAREST
    assert eng.resolve_route(G).table_name == route  # the 4.8.0 route, not a second one


def test_after_the_upgrade_the_graph_takes_its_width_and_refuses_another(namespace):
    conn, _ = namespace
    eng = _engine(conn, 4)
    eng.create_node("west", labels=["Dir"], graph=G)
    eng.store_embedding("west", [-1.0, 0.0, 0.0, 0.0], graph=G)
    with pytest.raises(ValueError):
        eng.store_embedding("west", [0.0, 0.0, 1.0], graph=G)
    assert eng.get_embedding("west", graph=G)["embedding"] == [-1.0, 0.0, 0.0, 0.0]
    assert [n for n, _ in eng.kg_KNN_VEC(str([-0.9, 0.1, 0.0, 0.0]), k=1, graph=G)] == ["west"]


def test_the_default_graph_is_still_refused_a_width_4_engine_as_in_4_8_0(namespace):
    from iris_vector_graph.exceptions import EmbeddingIdentityConflict

    conn, _ = namespace
    with pytest.raises(EmbeddingIdentityConflict, match="embedding_dimension is 4"):
        _engine(conn, 4).initialize_schema()
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}


def test_an_engine_with_no_width_still_keeps_every_width(namespace):
    conn, route = namespace
    status = _engine(conn, None).initialize_schema()
    assert status["embedding_dimension"] == 3
    assert _default_widths(conn) == {t: 3 for t in DEFAULT_TABLES}
    assert [n for n, _ in _engine(conn, None).kg_KNN_VEC(str(QUERY), k=2, graph=G)] == NEAREST
