"""4.8.0: a node an edge write creates implicitly gets the ``id`` property ``create_node`` gives every node.

Found by a LlamaIndex property-graph store built on IVG: ``create_edge`` on endpoints nobody had created registered
each one in ``nodes`` (``_ensure_edge_endpoints``, spec 227's composite foreign keys) and wrote nothing else, while
``create_node``, ``bulk_create_nodes`` and ``store_node`` also write ``rdf_props (s, 'id', s)``. So ``MATCH (n {id:
'x'})`` missed the implicit endpoint and ``properties(n)`` had no ``id``.

The ``id`` row is written for a node the call creates, in the edge's graph, and only for one: an endpoint that was
there already is left as it is, whatever properties it holds. A temporal edge's endpoints stay bare (``with_id=False``):
``purge_raw_before(retire_bare_nodes=True)`` retires a node with no label and no property once its edges are gone, and
an ``id`` would keep it forever. These pin the statements; the E2E
(tests/e2e/test_480_llx_engine_e2e.py) reads the rows back on every write path.
"""

from unittest.mock import MagicMock

import pytest

from iris_vector_graph.engine import IRISGraphEngine


class _Cursor:
    """Answers the endpoint read with ``present`` (``(graph_id, node_id)`` rows) and records every statement."""

    def __init__(self, present=()):
        self.present = list(present)
        self.sent = []
        self._last = []
        self.rowcount = 1

    def execute(self, sql, params=None):
        self.sent.append((" ".join(sql.split()), list(params or [])))
        if sql.lstrip().upper().startswith("SELECT"):
            ids = set(params or [])
            self._last = [r for r in self.present if r[-1] in ids]
        else:
            self._last = []

    def fetchall(self):
        return list(self._last)

    def close(self):
        pass


def _engine(scoped=True, children_scoped=True):
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    eng.conn = MagicMock()
    eng._schema_prefix = "Graph_KG"
    eng._nodes_has_graph_id = scoped
    eng._children_have_graph_id = children_scoped
    return eng


def _props(cur):
    return [p for sql, p in cur.sent if sql.startswith("INSERT INTO Graph_KG.rdf_props")]


def _nodes(cur):
    return [p for sql, p in cur.sent if sql.startswith("INSERT INTO Graph_KG.nodes")]


def test_a_new_endpoint_gets_its_id_property_in_the_edges_graph():
    eng, cur = _engine(), _Cursor()
    eng._ensure_edge_endpoints(cur, (("proj", "a"), ("proj", "b")))
    assert [p[:2] for p in _nodes(cur)] == [["a", "proj"], ["b", "proj"]]
    assert [p[:4] for p in _props(cur)] == [["proj", "a", "id", "a"], ["proj", "b", "id", "b"]]


def test_the_default_graph_is_spelled_empty():
    eng, cur = _engine(), _Cursor()
    eng._ensure_edge_endpoints(cur, ((None, "a"),))
    assert [p[:4] for p in _props(cur)] == [["", "a", "id", "a"]]


def test_an_endpoint_that_is_there_is_left_alone():
    eng, cur = _engine(), _Cursor(present=[("proj", "a")])
    eng._ensure_edge_endpoints(cur, (("proj", "a"), ("proj", "b")))
    assert [p[0] for p in _nodes(cur)] == ["b"]
    assert [p[:4] for p in _props(cur)] == [["proj", "b", "id", "b"]]


def test_a_node_of_that_id_in_another_graph_does_not_count():
    eng, cur = _engine(), _Cursor(present=[("", "a")])
    eng._ensure_edge_endpoints(cur, (("proj", "a"),))
    assert [p[:4] for p in _props(cur)] == [["proj", "a", "id", "a"]]


def test_the_id_row_is_guarded_on_the_graph_the_node_and_the_key():
    eng, cur = _engine(), _Cursor()
    eng._ensure_edge_endpoints(cur, (("proj", "a"),))
    [(sql, params)] = [(s, p) for s, p in cur.sent if s.startswith("INSERT INTO Graph_KG.rdf_props")]
    assert "WHERE NOT EXISTS" in sql
    assert params == ["proj", "a", "id", "a", "proj", "a", "id"]


def test_duplicates_in_one_call_are_written_once():
    eng, cur = _engine(), _Cursor()
    eng._ensure_edge_endpoints(cur, (("g", "a"), ("g", "a"), ("g", "b"), ("g", "a")))
    assert [p[1] for p in _props(cur)] == ["a", "b"]


def test_a_node_another_writer_registered_first_is_not_an_error_and_gets_no_id_row_from_here():
    eng = _engine()

    class _Raced(_Cursor):
        def execute(self, sql, params=None):
            if sql.lstrip().startswith("INSERT INTO Graph_KG.nodes"):
                self.sent.append((sql, list(params or [])))
                raise RuntimeError("[SQLCODE: <-119>:<UNIQUE or PRIMARY KEY Constraint failed uniqueness check>]")
            super().execute(sql, params)

    cur = _Raced()
    eng._ensure_edge_endpoints(cur, (("g", "a"),))
    assert _props(cur) == []


def test_another_failure_raises():
    eng = _engine()

    class _Refused(_Cursor):
        def execute(self, sql, params=None):
            if sql.lstrip().startswith("INSERT INTO Graph_KG.rdf_props"):
                raise RuntimeError("[SQLCODE: <-99>:<Privilege Violation>]")
            super().execute(sql, params)

    with pytest.raises(RuntimeError, match="-99"):
        eng._ensure_edge_endpoints(_Refused(), (("g", "a"),))


def test_a_214_era_schema_writes_the_id_row_without_graph_id():
    """`nodes` has graph_id and the child tables do not (spec 227 FR-034): naming the column there is SQLCODE -29."""
    eng, cur = _engine(scoped=True, children_scoped=False), _Cursor()
    eng._ensure_edge_endpoints(cur, (("g", "a"),))
    [(sql, params)] = [(s, p) for s, p in cur.sent if s.startswith("INSERT INTO Graph_KG.rdf_props")]
    assert "graph_id" not in sql
    assert params == ["a", "id", "a", "a", "id"]


def test_a_pre_214_schema_reads_and_writes_without_graph_id():
    eng, cur = _engine(scoped=False, children_scoped=False), _Cursor(present=[("a",)])
    eng._ensure_edge_endpoints(cur, ((None, "a"), (None, "b")))
    reads = [s for s, _ in cur.sent if s.startswith("SELECT")]
    assert reads and all("graph_id" not in s for s in reads)
    assert [p[0] for p in _nodes(cur)] == ["b"]
    assert [p[:3] for p in _props(cur)] == [["b", "id", "b"]]


def test_one_read_per_chunk_of_endpoints():
    eng, cur = _engine(), _Cursor()
    eng._ensure_edge_endpoints(cur, (("g", f"n{i}") for i in range(1200)))
    reads = [s for s, _ in cur.sent if s.startswith("SELECT")]
    assert len(reads) == 3  # 500 ids a statement (IRIS fails to prepare IN lists near 2000 parameters)
    assert len(_props(cur)) == 1200


def test_with_id_false_leaves_a_new_node_bare():
    """The temporal writers' endpoints (tests/e2e/test_temporal_bare_nodes_e2e.py): a purge retires them when bare."""
    eng, cur = _engine(), _Cursor()
    eng._ensure_edge_endpoints(cur, (("g", "a"),), with_id=False)
    assert [p[:2] for p in _nodes(cur)] == [["a", "g"]]
    assert _props(cur) == []


def test_a_temporal_structural_row_registers_its_endpoints_bare_before_create_edge():
    from iris_vector_graph._engine.temporal import _own_structural_row

    eng = _engine()
    calls = []
    eng._ensure_edge_endpoints = lambda cursor, pairs, with_id=True: calls.append(("ensure", list(pairs), with_id))
    eng.create_edge = lambda *a, **kw: calls.append(("create_edge", a, kw.get("graph")))
    cur = eng.conn.cursor.return_value
    cur.fetchone.return_value = (0,)  # the triple has no structural row yet
    _own_structural_row(eng, "a", "R", "b", None, "g")
    assert calls[0] == ("ensure", [("g", "a"), ("g", "b")], False)
    assert calls[1][0] == "create_edge"


# ------------------------------------------------- the server path: Graph.KG.EdgeScan.RegisterDefaultNode(pWithId=1)


def _register_default_node() -> str:
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "EdgeScan.cls").read_text()
    start = src.index("ClassMethod RegisterDefaultNode(")
    return src[start : src.index("\n}\n", start)]


def test_the_server_paths_id_row_reads_no_rdf_props_row_first():
    """BulkIngestEdgesSQL's endpoints. The node is the call's own (its INSERT succeeded), so the id row goes in with a
    plain INSERT and pk_props refuses an orphan's (-119, left as it is). A NOT EXISTS read of rdf_props without the
    guard_from hints read idx_props_key, every node's id row, in a new namespace: the load grew quadratically
    (tests/e2e/test_480_bulk_ingest_endpoint_id_cost_e2e.py)."""
    body = _register_default_node()
    statements = [line.strip() for line in body.splitlines() if line.strip().startswith("&sql(")]
    assert [s for s in statements if "rdf_props" in s] == [
        "&sql(INSERT INTO Graph_KG.rdf_props (graph_id, s, \"key\", val) VALUES ('', :pNodeId, 'id', :pNodeId))"
    ]
    after = body[body.index("&sql(INSERT INTO Graph_KG.rdf_props"):]
    assert "If (SQLCODE < 0) && (SQLCODE '= -119) { Return SQLCODE }" in after
