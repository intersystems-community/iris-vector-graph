"""The Q1-Q6 benchmark loader (tests/benchmarks/bench_utils.py) writes IVG's tables, not SQLUser's.

4.6.0 moved IVG's tables out of SQLUser into the IVG Schema (Graph_KG by default); the loader kept deleting from and
inserting into `SQLUser.rdf_edges`, so in a namespace set up by 4.6.0 or later the benchmark failed before it measured
anything (SQLCODE -30), and a `--skip-load` run timed an empty graph. The loader now clears the IVG Schema's tables
and writes through the engine's bulk calls. No IRIS.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import bench_utils  # noqa: E402


def test_the_loader_clears_the_ivg_schema_and_writes_through_the_engine():
    conn = MagicMock()
    engine = MagicMock()
    engine._schema_prefix = "Graph_KG"
    iris_obj = MagicMock()

    info = bench_utils.load_graph_to_iris(conn, iris_obj, 3, [(0, 1), (1, 2)], "S", engine=engine)

    sql = [c.args[0] for c in conn.cursor.return_value.execute.call_args_list]
    assert sql == [f"DELETE FROM Graph_KG.{t}" for t in ("rdf_edges", "rdf_props", "rdf_labels", "nodes")]
    assert not any("SQLUser" in s for s in sql)
    nodes = engine.bulk_create_nodes.call_args.args[0]
    assert [n["id"] for n in nodes] == ["node_0", "node_1", "node_2"]
    edges = engine.bulk_create_edges.call_args.args[0]
    assert edges == [
        {"source_id": "node_0", "predicate": "R", "target_id": "node_1"},
        {"source_id": "node_1", "predicate": "R", "target_id": "node_2"},
    ]
    assert info["nodes"] == 3 and info["edges"] == 2


def test_the_loader_follows_another_schema():
    conn, engine = MagicMock(), MagicMock()
    engine._schema_prefix = "RAG"
    bench_utils.load_graph_to_iris(conn, MagicMock(), 1, [], "S", engine=engine)
    sql = [c.args[0] for c in conn.cursor.return_value.execute.call_args_list]
    assert sql[0] == "DELETE FROM RAG.rdf_edges"
