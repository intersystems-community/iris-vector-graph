"""Spec 266 SC-001 (T010): the writers, readers and value kinds of the writer x reader x kind matrix.

Every case of ``tests/fixtures/typed_values.py`` is written through every writer below, one node (or relationship)
per writer, case and graph, as property ``p`` (``weight`` for the two weight writers); then every reader reads every
entity. The answer is compared with the case's openCypher answer (``tests/fixtures/typed_values_oracle.json``).

The ids are inventory 1a (``N*``) and 1b (``E*``) route ids, with a letter where one route has several shapes. A
writer or reader of the inventory that is not here is in :data:`WRITERS_ELSEWHERE` / :data:`READERS_ELSEWHERE` with
the task whose tests cover it and why it is not a matrix row.

Outcomes of one cell, each its own exception so a strict xfail can name exactly one:

* :class:`~tests.fixtures.typed_values.TypeMismatch`: the reader answered another value or kind than openCypher;
* :class:`WriteRefused`: the writer raised for this value;
* :class:`ReadFailed`: the reader raised or answered an error for this entity;
* :class:`EntityMissing`: the reader answered no row for an entity the writer reported written (a harness fault).
"""

from __future__ import annotations

import json
import math
import os
import re
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from tests.fixtures.typed_values import CASES, ORACLE, Oracle, TypeMismatch, mismatch

LABEL = "T266"
REL = "T266R"
LINK = "T266P"
GRAPHS: Tuple[Optional[str], ...] = (None, "g266")
WORK_DIR = Path.home() / ".cache" / "ivg-bench" / "spec-266" / "matrix"

#: The property a read is about is absent (``properties(x)`` has no key ``p``).
ABSENT = object()
#: The reader answered no row (no node, no relationship) for the entity: a harness fault, never a value.
NO_ROW = object()


class WriteRefused(Exception):
    """The writer raised for this case."""


class ReadFailed(Exception):
    """The reader raised, or answered an error, for this entity."""


class EntityMissing(Exception):
    """The reader answered no row for an entity that was written: the harness, not the value."""


# ------------------------------------------------------------------------------------------------------- writers


@dataclass
class Ctx:
    engine: Any
    conn: Any
    ns: str
    tag: str  # unique per run, so a rerun never meets an earlier run's rows

    def use(self, graph: Optional[str]) -> str:
        return f"USE GRAPH '{graph}' " if graph else ""

    def cy(self, graph, query: str, params: dict) -> None:
        self.engine.execute_cypher(self.use(graph) + query, params, raise_on_error=True)


NUMERIC = ("int_1", "float_1_0", "float_0_95", "float_1e20", "float_1e_07", "float_neg0", "float_nan", "float_inf",
           "float_ninf")
STRINGS = tuple(c.id for c in CASES if c.id.startswith("str_"))
ALL = tuple(c.id for c in CASES)


@dataclass
class Writer:
    id: str
    store: str  # "node" | "edge"
    what: str
    fn: Callable
    graphs: Tuple[Optional[str], ...] = GRAPHS
    cases: Tuple[str, ...] = ALL
    key: str = "p"
    #: whether the written node has label LABEL (the native reader matches on it)
    labelled: bool = True
    why_cases: str = ""
    #: the answer a reader owes when the writer's input format defines it, from openCypher's (oracle_for)
    reading: Optional[Callable[[Oracle], Oracle]] = None


def _nodes(ctx: Ctx, graph, *ids: str) -> None:
    for nid in ids:
        if not ctx.engine.create_node(nid, labels=[LABEL], graph=graph):
            raise RuntimeError(f"create_node({nid!r}) answered False")


def _write_file(ctx: Ctx, name: str, text: str) -> str:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    path = WORK_DIR / f"{ctx.tag}_{name}"
    path.write_text(text, encoding="utf-8")
    return str(path)


# --- node writers: fn(ctx, graph, entity_id, value)


def n1(ctx, g, nid, v):
    if not ctx.engine.create_node(nid, labels=[LABEL], properties={"p": v}, graph=g):
        raise RuntimeError("create_node answered False")


def n2(ctx, g, nid, v):
    ctx.engine.store_node(nid, properties={"p": v}, labels=[LABEL], graph=g)


def n3(ctx, g, nid, v):  # no graph key on the node: the server loader (Graph.KG.EdgeScan.BulkIngestNodesSQL)
    ctx.engine.bulk_create_nodes([{"id": nid, "labels": [LABEL], "properties": {"p": v}}], graph=g)


def n4(ctx, g, nid, v):  # a graph key on the node: the batch SQL path
    ctx.engine.bulk_create_nodes([{"id": nid, "labels": [LABEL], "properties": {"p": v}, "graph": g or ""}])


def n6(ctx, g, nid, v):
    from iris_vector_graph.bulk_loader import BulkLoader

    loader = BulkLoader(ctx.conn, graph=g)
    loader.load_nodes([(nid, {"namespace": LABEL, "p": v})])
    loader.rebuild_all_indices()  # the load is %NOINDEX; its docstring says to rebuild after it


def n7(ctx, g, nid, v):
    a, b = nid + "_ra", nid + "_rb"
    _nodes(ctx, g, a, b)
    ctx.engine.create_edge(a, REL + "X", b, graph=g)
    cur = ctx.conn.cursor()
    cur.execute("SELECT edge_id FROM Graph_KG.rdf_edges WHERE s = ? AND p = ? AND o_id = ?", [a, REL + "X", b])
    edge_id = cur.fetchone()[0]
    cur.close()
    if ctx.engine.reify_edge(edge_id, reifier_id=nid, label=LABEL, props={"p": v}) is None:
        raise RuntimeError("reify_edge answered None")


def n8(ctx, g, nid, v):
    import networkx as nx

    G = nx.DiGraph()
    G.add_node(nid, type=LABEL, p=v)
    ctx.engine.load_networkx(G)


def n9(ctx, g, nid, v):
    import rdflib

    rg = rdflib.Graph()
    s = rdflib.URIRef(nid)
    rg.add((s, rdflib.RDF.type, rdflib.URIRef("http://example.org/t266#" + LABEL)))
    rg.add((s, rdflib.URIRef("http://example.org/t266#p"), rdflib.Literal(v)))
    path = _write_file(ctx, uuid.uuid4().hex + ".nt", rg.serialize(format="nt"))
    ctx.engine.import_rdf(path, graph=g)


def n10(ctx, g, nid, v):
    line = json.dumps({"kind": "node", "id": nid, "labels": [LABEL], "properties": {"p": v}})
    ctx.engine.import_graph_ndjson(_write_file(ctx, uuid.uuid4().hex + ".ndjson", line + "\n"), graph=g)


def n12(ctx, g, nid, v):
    from iris_vector_graph.stores.iris_sql_store import IRISGraphStore

    IRISGraphStore(ctx.conn).write_nodes([{"id": nid, "labels": [LABEL], "properties": {"p": v}}])


def n16(ctx, g, nid, v):
    ctx.cy(g, "CREATE (:T266 {id: $id, p: $v})", {"id": nid, "v": v})


def n17a(ctx, g, nid, v):
    ctx.cy(g, "CREATE (:T266 {id: $id})", {"id": nid})
    ctx.cy(g, "MATCH (n:T266 {id: $id}) SET n.p = $v", {"id": nid, "v": v})


def n17b(ctx, g, nid, v):
    ctx.cy(g, "CREATE (:T266 {id: $id})", {"id": nid})
    ctx.cy(g, "MATCH (n:T266 {id: $id}) SET n += {p: $v}", {"id": nid, "v": v})


def n17c(ctx, g, nid, v):
    ctx.cy(g, "CREATE (:T266 {id: $id})", {"id": nid})
    ctx.cy(g, "MATCH (n:T266 {id: $id}) SET n = {id: $id, p: $v}", {"id": nid, "v": v})


def n17x(ctx, g, nid, v):  # a value known only when the statement runs: the row's missing key, then $v
    ctx.cy(g, "CREATE (:T266 {id: $id})", {"id": nid})
    ctx.cy(g, "MATCH (n:T266 {id: $id}) SET n.p = coalesce(n.nokey, $v)", {"id": nid, "v": v})


def n17m(ctx, g, nid, v):  # copied from another node of the row; the source (not a T266 node) holds $v
    ctx.cy(g, "CREATE (:T266 {id: $id}), (:T266X {id: $src, p: $v})", {"id": nid, "src": nid + "_src", "v": v})
    ctx.cy(g, "MATCH (n:T266 {id: $id}), (m:T266X {id: $src}) SET n.p = m.p", {"id": nid, "src": nid + "_src"})


def n17r(ctx, g, nid, v):  # copied from a relationship of the row, whose q holds $v
    ctx.cy(g, "CREATE (:T266 {id: $id})-[:T266X {q: $v}]->(:T266X {id: $o})", {"id": nid, "o": nid + "_o", "v": v})
    ctx.cy(g, "MATCH (n:T266 {id: $id})-[r:T266X]->() SET n.p = r.q", {"id": nid})


def n18a(ctx, g, nid, v):
    ctx.cy(g, "MERGE (n:T266 {id: $id}) ON CREATE SET n.p = $v", {"id": nid, "v": v})


def n18b(ctx, g, nid, v):
    ctx.cy(g, "CREATE (:T266 {id: $id})", {"id": nid})
    ctx.cy(g, "MERGE (n:T266 {id: $id}) ON MATCH SET n.p = $v", {"id": nid, "v": v})


def n19(ctx, g, nid, v):
    ctx.cy(g, "CREATE (:T266 {id: $id})", {"id": nid})
    ctx.cy(g, "MATCH (n:T266 {id: $id}) FOREACH (x IN [1] | SET n.p = $v)", {"id": nid, "v": v})


def n20(ctx, g, nid, v):  # an UPDATE of a stored value: the Prop_Set / PropWrite.SetVal path
    ctx.cy(g, "CREATE (:T266 {id: $id, p: 'seed'})", {"id": nid})
    ctx.cy(g, "MATCH (n:T266 {id: $id}) SET n.p = $v", {"id": nid, "v": v})


# --- edge writers: fn(ctx, graph, source_id, target_id, value)


def _edge(ctx, g, a, b, **kw):
    if not ctx.engine.create_edge(a, REL, b, graph=g, **kw):
        raise RuntimeError("create_edge answered False")


def e1(ctx, g, a, b, v):
    _nodes(ctx, g, a, b)
    _edge(ctx, g, a, b, qualifiers={"p": v})


def e1w(ctx, g, a, b, v):
    _nodes(ctx, g, a, b)
    _edge(ctx, g, a, b, weight=v)


def _update_edge(ctx, g, a, b, v, mode):
    _nodes(ctx, g, a, b)
    _edge(ctx, g, a, b, qualifiers={"p": "seed"})
    # create_edge answers False when on_exists updated the edge that was there
    if ctx.engine.create_edge(a, REL, b, graph=g, qualifiers={"p": v}, on_exists=mode) is not False:
        raise RuntimeError(f"create_edge(on_exists={mode!r}) over an existing edge did not answer False")


def e2m(ctx, g, a, b, v):
    _update_edge(ctx, g, a, b, v, "merge")


def e2r(ctx, g, a, b, v):
    _update_edge(ctx, g, a, b, v, "replace")


def e4(ctx, g, a, b, v):
    _nodes(ctx, g, a, b)
    _edge(ctx, g, a, b)
    if not ctx.engine.set_edge_weight(a, REL, b, v):
        raise RuntimeError("set_edge_weight answered False")


def e5(ctx, g, a, b, v):
    ctx.engine.bulk_create_edges([{"source_id": a, "predicate": REL, "target_id": b, "qualifiers": {"p": v}}],
                                 graph=g)


def e7(ctx, g, a, b, v):
    ctx.engine.store_edge(a, REL, b, qualifiers={"p": v}, graph=g)


def e8(ctx, g, a, b, v):
    from iris_vector_graph.bulk_loader import BulkLoader

    _nodes(ctx, g, a, b)
    loader = BulkLoader(ctx.conn, graph=g)
    loader.load_edges([(a, REL, b, {"p": v})])
    loader.rebuild_all_indices()  # the load is %NOINDEX; its docstring says to rebuild after it


def _cy_nodes(ctx, g, a, b):
    ctx.cy(g, "CREATE (:T266 {id: $a}), (:T266 {id: $b})", {"a": a, "b": b})


def e9(ctx, g, a, b, v):
    ctx.cy(g, "CREATE (:T266 {id: $a})-[:T266R {p: $v}]->(:T266 {id: $b})", {"a": a, "b": b, "v": v})


def e10(ctx, g, a, b, v):
    _cy_nodes(ctx, g, a, b)
    ctx.cy(g, "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) CREATE (x)-[:T266R {p: $v}]->(y)", {"a": a, "b": b, "v": v})


def e10m(ctx, g, a, b, v):
    _cy_nodes(ctx, g, a, b)
    ctx.cy(g, "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) MERGE (x)-[:T266R {p: $v}]->(y)", {"a": a, "b": b, "v": v})


def e11(ctx, g, a, b, v):
    _cy_nodes(ctx, g, a, b)
    ctx.cy(g, "WITH $v AS w MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) CREATE (x)-[:T266R {p: w}]->(y)",
           {"a": a, "b": b, "v": v})


def _cy_rel(ctx, g, a, b):
    ctx.cy(g, "CREATE (:T266 {id: $a})-[:T266R]->(:T266 {id: $b})", {"a": a, "b": b})


_MATCH_R = "MATCH (:T266 {id: $a})-[r:T266R]->(:T266 {id: $b}) "


def e13(ctx, g, a, b, v):
    _cy_rel(ctx, g, a, b)
    ctx.cy(g, _MATCH_R + "SET r.p = $v", {"a": a, "b": b, "v": v})


def e14(ctx, g, a, b, v):
    _cy_rel(ctx, g, a, b)
    ctx.cy(g, _MATCH_R + "SET r.p = head([$v])", {"a": a, "b": b, "v": v})


def e14r(ctx, g, a, b, v):  # a value known only when the statement runs: the row's missing key, then $v
    _cy_rel(ctx, g, a, b)
    ctx.cy(g, _MATCH_R + "SET r.p = coalesce(r.nokey, $v)", {"a": a, "b": b, "v": v})


def e15(ctx, g, a, b, v):
    _nodes(ctx, g, a, b)
    _edge(ctx, g, a, b, qualifiers={"q": v})
    ctx.cy(g, _MATCH_R + "SET r.p = r.q", {"a": a, "b": b})


def e15n(ctx, g, a, b, v):  # copied from a node of the row, whose q holds $v
    ctx.cy(g, "CREATE (:T266 {id: $a, q: $v})-[:T266R]->(:T266 {id: $b})", {"a": a, "b": b, "v": v})
    ctx.cy(g, "MATCH (x:T266 {id: $a})-[r:T266R]->(:T266 {id: $b}) SET r.p = x.q", {"a": a, "b": b})


def e16a(ctx, g, a, b, v):
    _cy_rel(ctx, g, a, b)
    ctx.cy(g, _MATCH_R + "SET r = {p: $v}", {"a": a, "b": b, "v": v})


def e16b(ctx, g, a, b, v):
    _cy_rel(ctx, g, a, b)
    ctx.cy(g, _MATCH_R + "SET r += {p: $v}", {"a": a, "b": b, "v": v})


_MERGE_R = "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) MERGE (x)-[r:T266R]->(y) "


def e17a(ctx, g, a, b, v):
    _cy_nodes(ctx, g, a, b)
    ctx.cy(g, _MERGE_R + "ON CREATE SET r.p = $v", {"a": a, "b": b, "v": v})


def e17b(ctx, g, a, b, v):
    _cy_rel(ctx, g, a, b)
    ctx.cy(g, _MERGE_R + "ON MATCH SET r.p = $v", {"a": a, "b": b, "v": v})


def e18(ctx, g, a, b, v):
    _cy_rel(ctx, g, a, b)
    ctx.cy(g, _MERGE_R + "ON MATCH SET r += {p: $v}", {"a": a, "b": b, "v": v})


def e23n(ctx, g, a, b, v):
    lines = [{"kind": "node", "id": a, "labels": [LABEL]}, {"kind": "node", "id": b, "labels": [LABEL]},
             {"kind": "edge", "source": a, "predicate": REL, "target": b, "qualifiers": {"p": v}}]
    text = "".join(json.dumps(x) + "\n" for x in lines)
    ctx.engine.import_graph_ndjson(_write_file(ctx, uuid.uuid4().hex + ".ndjson", text), graph=g)


def e23x(ctx, g, a, b, v):
    import networkx as nx

    G = nx.DiGraph()
    G.add_node(a, type=LABEL)
    G.add_node(b, type=LABEL)
    G.add_edge(a, b, predicate=REL, p=v)
    ctx.engine.load_networkx(G)


DEFAULT_ONLY = (None,)
_RDF_WHY = "import_rdf stores a literal's lexical form; the kind of an XSD datatype is no openCypher answer"
WRITERS: Tuple[Writer, ...] = (
    Writer("N1", "node", "create_node", n1),
    Writer("N2", "node", "store_node", n2),
    Writer("N3", "node", "bulk_create_nodes, server loader", n3),
    Writer("N4", "node", "bulk_create_nodes, batch SQL", n4),
    Writer("N6", "node", "BulkLoader.load_nodes", n6),
    Writer("N7", "node", "reify_edge properties", n7, graphs=DEFAULT_ONLY),
    Writer("N8", "node", "load_networkx", n8, graphs=DEFAULT_ONLY),
    # import_rdf keeps rdf:type as an edge, so the node has no label for the native reader's MATCH (n:T266 ...)
    Writer("N9", "node", "import_rdf (string literals)", n9, cases=STRINGS, why_cases=_RDF_WHY, labelled=False),
    Writer("N10", "node", "import_graph_ndjson", n10),
    Writer("N12", "node", "IRISGraphStore.write_nodes", n12, graphs=DEFAULT_ONLY),
    Writer("N16", "node", "Cypher CREATE", n16),
    Writer("N17a", "node", "Cypher SET n.p", n17a),
    Writer("N17b", "node", "Cypher SET n += map", n17b),
    Writer("N17c", "node", "Cypher SET n = map", n17c),
    Writer("N17x", "node", "Cypher SET n.p = expression over the row", n17x),
    Writer("N17m", "node", "Cypher SET n.p = m.p (another node)", n17m),
    Writer("N17r", "node", "Cypher SET n.p = r.q (a relationship)", n17r),
    Writer("N18a", "node", "Cypher MERGE ON CREATE SET", n18a),
    Writer("N18b", "node", "Cypher MERGE ON MATCH SET", n18b),
    Writer("N19", "node", "Cypher FOREACH SET", n19),
    Writer("N20", "node", "Cypher SET over a stored value (Prop_Set UPDATE)", n20),
    Writer("E1", "edge", "create_edge qualifiers", e1),
    Writer("E1w", "edge", "create_edge weight=", e1w, cases=NUMERIC, key="weight",
           why_cases="weight= takes a number"),
    Writer("E2m", "edge", "create_edge on_exists='merge'", e2m),
    Writer("E2r", "edge", "create_edge on_exists='replace'", e2r),
    Writer("E4", "edge", "set_edge_weight", e4, graphs=DEFAULT_ONLY, cases=NUMERIC, key="weight",
           why_cases="set_edge_weight takes a number and has no graph"),
    Writer("E5", "edge", "bulk_create_edges qualifiers", e5),
    Writer("E7", "edge", "store_edge", e7),
    Writer("E8", "edge", "BulkLoader.load_edges", e8),
    Writer("E9", "edge", "Cypher CREATE, endpoints created", e9),
    Writer("E10", "edge", "Cypher CREATE, endpoints matched", e10),
    Writer("E10m", "edge", "Cypher MERGE pattern with properties", e10m),
    Writer("E11", "edge", "Cypher CREATE from a stage column", e11),
    Writer("E13", "edge", "Cypher SET r.p = $param", e13),
    Writer("E14", "edge", "Cypher SET r.p = expression", e14),
    Writer("E14r", "edge", "Cypher SET r.p = expression over the row", e14r),
    Writer("E15", "edge", "Cypher SET r.p = r.q", e15),
    Writer("E15n", "edge", "Cypher SET r.p = n.q (a node)", e15n),
    Writer("E16a", "edge", "Cypher SET r = map", e16a),
    Writer("E16b", "edge", "Cypher SET r += map", e16b),
    Writer("E17a", "edge", "Cypher MERGE ON CREATE SET r.p", e17a),
    Writer("E17b", "edge", "Cypher MERGE ON MATCH SET r.p", e17b),
    Writer("E18", "edge", "Cypher MERGE ON MATCH SET r += map", e18),
    Writer("E23n", "edge", "import_graph_ndjson edge line", e23n, reading=lambda o: plain_qualifier_reading(o)),
    Writer("E23x", "edge", "load_networkx edge attribute", e23x, graphs=DEFAULT_ONLY),
)
WRITER_BY_ID = {w.id: w for w in WRITERS}

#: Inventory writers that are not matrix rows: {route id: (task, why)}.
WRITERS_ELSEWHERE: Dict[str, Tuple[str, str]] = {
    "N5": ("T021", "an endpoint's id row stores the node id, a string, never a case value"),
    "N11": ("T062", "restore_snapshot replaces the namespace's rows; the snapshot round trips have their own file"),
    "N13": ("T050", "a ledger changeset needs the ledger on, which the ledger files own"),
    "N14": ("T051", "post_commit_properties is a ledger route"),
    "N15": ("T051", "the as-of scratch namespace is a ledger route with a namespace of its own"),
    "N21": ("T021", "the FHIR graph writes the JSON of FHIR resources, not a caller's value"),
    "N22": ("T012c", "the val_key backfill rewrites stored values in place"),
    "N23": ("T063", "a graph move rewrites stored values in place"),
    "N24": ("T021", "a delete writes no value"),
    "N25": ("T021", "the native plans write nothing (read-only)"),
    "E3": ("T032", "the temporal marker row's adoption needs a temporal edge first"),
    "E6": ("T032", "bulk edges without qualifiers write no value"),
    "E12": ("T032", "multigraph mode is a namespace setting the relationship writer tests own"),
    "E19": ("T032", "REMOVE writes no value"),
    "E20": ("T050", "ledger relationship ops need the ledger on"),
    "E21": ("T032", "the FHIR graph writes the JSON of FHIR resources"),
    "E22": ("T062", "restore_snapshot replaces the namespace's rows"),
    "E24": ("T051", "the as-of scratch namespace is a ledger route"),
    "i1": ("T032", "inference edges carry a constant"),
    "i2": ("T032", "temporal structural marker rows carry a constant"),
    "i3": ("T063", "the 4.0.0 rescue copies rows byte for byte"),
    "i4": ("T032", "the ekey backfill writes no value"),
    "i5": ("T037", "temporal edge attributes live in ^KG(\"edgeprop\") and are read through temporal windows"),
}


def entity(tag: str, writer: Writer, graph: Optional[str], case_id: str) -> str:
    gtag = "n" if graph else "d"
    base = f"{tag}{gtag}_{writer.id}_{case_id}"
    if writer.id == "N9":
        return f"http://example.org/t266/{base}"
    return base


# ------------------------------------------------------------------------------------------------------- readers


@dataclass
class Reader:
    id: str
    store: str
    what: str
    #: fn(world, writer, graph, ids) -> {id: answer | ABSENT | ReadFailed}
    fn: Callable
    graphs: Tuple[Optional[str], ...] = GRAPHS
    #: "value" (the case's answer) | "collect" ([answer], or [] for null) | "export" (the answer, wrapped when the
    #: stored form carries a marker: export_marked)
    expect: str = "value"
    needs_label: bool = False


@dataclass
class World:
    """What the readers share: the engines, the connection, the REST client and Bolt driver, made once."""

    ns: str
    conn: Any
    engine: Any  # native executor on (the default)
    sql_engine: Any  # native_cypher=False
    tag: str
    _rest: Any = None
    _bolt: Any = None
    _exports: Dict[Optional[str], dict] = field(default_factory=dict)
    bolt_factory: Optional[Callable] = None
    #: () -> (conn, engine, ...): the export's own connection (see _export); None exports on `engine`
    connect: Optional[Callable] = None

    def rest(self):
        if self._rest is None:
            from fastapi.testclient import TestClient

            from api.main import create_app

            self._rest = TestClient(create_app(engine=self.sql_engine))
        return self._rest

    def bolt(self):
        if self._bolt is None:
            self._bolt = self.bolt_factory()
        return self._bolt


def _rows_by_first(result) -> Dict[str, list]:
    if result.error:
        raise ReadFailed(result.error)
    out: Dict[str, list] = {}
    for row in result.rows:
        out.setdefault(row[0], []).append(list(row[1:]))
    return out


def _cypher_batch(engine, use: str, query: str, ids: List[str], pick: Callable[[list], Any]) -> Dict[str, Any]:
    """Run `query` (``$ids``) once; on an error run it per entity, so one failing value does not hide the others."""
    try:
        rows = _rows_by_first(engine.execute_cypher(use + query, {"ids": ids}))
    except Exception as ex:  # one value breaking the statement: isolate it
        out = {}
        for i in ids:
            try:
                rows = _rows_by_first(engine.execute_cypher(use + query, {"ids": [i]}))
                out[i] = pick(rows[i]) if i in rows else NO_ROW
            except Exception as ex2:
                out[i] = ReadFailed(f"{type(ex2).__name__}: {ex2}"[:300])
        del ex
        return out
    return {i: (pick(rows[i]) if i in rows else NO_ROW) for i in ids}


def _one(rows: list) -> Any:
    if len(rows) != 1:
        raise EntityMissing(f"{len(rows)} rows")
    return rows[0][0]


def _prop_of_map(m: Any, key: str) -> Any:
    if not isinstance(m, dict):
        return ReadFailed(f"not a map: {m!r}"[:200])
    return m[key] if key in m else ABSENT


def _node_q(ret: str, key: str) -> str:
    return f"MATCH (n) WHERE n.node_id IN $ids RETURN n.node_id, {ret.replace('KEY', key)}"


def _edge_q(ret: str, key: str) -> str:
    return f"MATCH (a)-[r:{REL}]->(b) WHERE a.node_id IN $ids RETURN a.node_id, {ret.replace('KEY', key)}"


def _simple(store: str, ret: str, post: Callable = lambda v, key: v, sql: bool = True) -> Callable:
    q = _node_q if store == "node" else _edge_q

    def fn(world: World, writer: Writer, graph, ids):
        eng = world.sql_engine if sql else world.engine
        use = f"USE GRAPH '{graph}' " if graph else ""
        got = _cypher_batch(eng, use, q(ret, writer.key), ids, lambda rows: rows)
        out = {}
        for i, rows in got.items():
            if rows is NO_ROW or isinstance(rows, Exception):
                out[i] = rows
                continue
            try:
                out[i] = post(_one(rows), writer.key)
            except EntityMissing as ex:
                out[i] = ex
        return out

    return fn


def _whole_node(world: World, writer: Writer, graph, ids):
    """``RETURN n``: execute_cypher hands a node back as its id, labels and a JSON list of {"key", "value"} texts."""
    use = f"USE GRAPH '{graph}' " if graph else ""
    res = world.sql_engine.execute_cypher(use + "MATCH (n) WHERE n.node_id IN $ids RETURN n.node_id, n", {"ids": ids})
    if res.error:
        return {i: ReadFailed(res.error) for i in ids}
    try:
        col = res.columns.index("n_props")
    except ValueError:
        return {i: ReadFailed(f"no n_props column in {res.columns}") for i in ids}
    out: Dict[str, Any] = {i: NO_ROW for i in ids}
    for row in res.rows:
        props = {}
        for item in json.loads(row[col] or "[]"):
            kv = json.loads(item) if isinstance(item, str) else item
            props[kv["key"]] = kv["value"]
        out[row[0]] = props.get(writer.key, ABSENT)
    return out


def _native_node(world: World, writer: Writer, graph, ids):
    """``MATCH (n:T266 {node_id: $id}) RETURN n.p`` per node, which the native executor answers
    (``Graph.KG.Cypher.Props.Get``, the marker read beside it on a typed namespace, and the inline map compared
    through Graph.KG.Cypher.TypedCmp). The engine counts its native answers (``_native_answers``); a statement it
    handed to SQL is a harness fault, not an answer of this reader."""
    use = f"USE GRAPH '{graph}' " if graph else ""
    eng = world.engine
    out = {}
    for i in ids:
        before = getattr(eng, "_native_answers", 0)
        res = eng.execute_cypher(use + f"MATCH (n:{LABEL} {{node_id: $id}}) RETURN n.{writer.key}", {"id": i})
        if res.error:
            out[i] = ReadFailed(res.error)
        elif getattr(eng, "_native_answers", 0) == before:
            out[i] = EntityMissing("the statement ran as SQL, not on the native executor")
        elif len(res.rows) != 1:
            out[i] = EntityMissing(f"{len(res.rows)} rows")
        else:
            out[i] = res.rows[0][0]
    return out


def _get_node(world: World, writer: Writer, graph, ids):
    out = {}
    for i in ids:
        try:
            node = world.engine.get_node(i, graph=graph)
        except Exception as ex:
            out[i] = ReadFailed(f"{type(ex).__name__}: {ex}"[:300])
            continue
        out[i] = NO_ROW if node is None else node.get(writer.key, ABSENT)
    return out


def _get_nodes(world: World, writer: Writer, graph, ids):
    try:
        nodes = world.engine.get_nodes(ids, graph=graph)
    except Exception as ex:
        return {i: ReadFailed(f"{type(ex).__name__}: {ex}"[:300]) for i in ids}
    by_id = {n["id"]: n for n in nodes}
    return {i: (by_id[i].get(writer.key, ABSENT) if i in by_id else NO_ROW) for i in ids}


def _property_scan(world: World, writer: Writer, graph, ids):
    """``get_property_pairs(key)``: every (node, value) of the key, in every graph; the ids are unique per graph."""
    try:
        pairs = world.engine.get_property_pairs(writer.key)
    except Exception as ex:
        return {i: ReadFailed(f"{type(ex).__name__}: {ex}"[:300]) for i in ids}
    wanted = set(ids)
    out: Dict[str, Any] = {i: ABSENT for i in ids}
    for nid, val in pairs:
        if nid in wanted:
            out[nid] = val
    return out


def _store_get_nodes(world: World, writer: Writer, graph, ids):
    from iris_vector_graph.stores.iris_sql_store import IRISGraphStore

    try:
        res = IRISGraphStore(world.conn).get_nodes(ids, properties=[writer.key], graph=graph)
    except Exception as ex:
        return {i: ReadFailed(f"{type(ex).__name__}: {ex}"[:300]) for i in ids}
    col = res.columns.index(writer.key) if writer.key in res.columns else None
    out: Dict[str, Any] = {i: NO_ROW for i in ids}
    for row in res.rows:
        out[row[0]] = ABSENT if col is None else row[col]
    return out


def _rest(store: str) -> Callable:
    q = _node_q if store == "node" else _edge_q

    def fn(world: World, writer: Writer, graph, ids):
        use = f"USE GRAPH '{graph}' " if graph else ""
        query = use + q(("n." if store == "node" else "r.") + "KEY", writer.key)
        out = {}
        for i in ids:  # one request per entity: a value JSON cannot carry fails its own request only
            try:
                resp = world.rest().post("/api/cypher", json={"query": query, "parameters": {"ids": [i]}})
                body = resp.json()
            except Exception as ex:
                out[i] = ReadFailed(f"{type(ex).__name__}: {ex}"[:300])
                continue
            if resp.status_code != 200 or "rows" not in body:
                out[i] = ReadFailed(f"HTTP {resp.status_code}: {str(body)[:200]}")
            elif len(body["rows"]) != 1:
                out[i] = EntityMissing(f"{len(body['rows'])} rows")
            else:
                out[i] = body["rows"][0][1]
        return out

    return fn


def _bolt(store: str) -> Callable:
    def fn(world: World, writer: Writer, graph, ids):
        use = f"USE GRAPH '{graph}' " if graph else ""
        var = "n" if store == "node" else "r"
        query = use + (_node_q if store == "node" else _edge_q)(f"{var}.KEY", writer.key)
        out = {}
        try:
            with world.bolt().session() as s:
                recs = list(s.run(query, ids=ids))
            got = {}
            for rec in recs:
                got.setdefault(rec[0], []).append(rec[1])
            for i in ids:
                vals = got.get(i)
                out[i] = NO_ROW if vals is None else (vals[0] if len(vals) == 1 else EntityMissing(f"{len(vals)} rows"))
        except Exception as ex:
            for i in ids:
                try:
                    with world.bolt().session() as s:
                        recs = list(s.run(query, ids=[i]))
                    out[i] = recs[0][1] if len(recs) == 1 else EntityMissing(f"{len(recs)} rows")
                except Exception as ex2:
                    out[i] = ReadFailed(f"{type(ex2).__name__}: {ex2}"[:300])
            del ex
        return out

    return fn


def _export(world: World) -> dict:
    """``export_graph_ndjson`` of the default graph, once: {"node": {id: props}, "edge": {source: qualifiers}}."""
    if None not in world._exports:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        path = WORK_DIR / f"{world.tag}_export.ndjson"
        # on a connection of its own: on the shared one, an export after some writers' calls lost its message
        # sequence (<COMMUNICATION ERROR> Message out of order) in calibration, at a different writer each run, and
        # never on a fresh connection
        if world.connect is None:
            world.engine.export_graph_ndjson(str(path))
        else:
            conn, engine = world.connect()[:2]
            try:
                engine.export_graph_ndjson(str(path))
            finally:
                conn.close()
        nodes, edges = {}, {}
        for line in path.read_text(encoding="utf-8").splitlines():
            ev = json.loads(line)
            if ev.get("kind") == "node":
                nodes[ev.get("id")] = ev.get("properties") or {}
            elif ev.get("kind") == "edge" and ev.get("predicate") == REL:
                edges[ev.get("source")] = ev.get("qualifiers") or {}
        world._exports[None] = {"node": nodes, "edge": edges}
    return world._exports[None]


def _export_reader(store: str) -> Callable:
    def fn(world: World, writer: Writer, graph, ids):
        try:
            exp = _export(world)[store]
        except Exception as ex:
            return {i: ReadFailed(f"{type(ex).__name__}: {ex}"[:300]) for i in ids}
        return {i: (exp[i].get(writer.key, ABSENT) if i in exp else NO_ROW) for i in ids}

    return fn


def _props_post(v, key):
    return _prop_of_map(v, key)


def _rel_whole(v, key):
    if not isinstance(v, dict) or "props" not in v:
        return ReadFailed(f"not a relationship: {v!r}"[:200])
    return _prop_of_map(v["props"], key)


def _map_v(v, key):
    return _prop_of_map(v, "v")


_PATH_NODE = (f"MATCH p = (n)-[:{LINK}]->() WHERE n.node_id IN $ids RETURN n.node_id, nodes(p)[0].KEY")
_PATH_REL = (f"MATCH p = (a)-[r:{REL}]->(b) WHERE a.node_id IN $ids RETURN a.node_id, relationships(p)[0].KEY")


def _path(store: str) -> Callable:
    template = _PATH_NODE if store == "node" else _PATH_REL

    def fn(world: World, writer: Writer, graph, ids):
        use = f"USE GRAPH '{graph}' " if graph else ""
        got = _cypher_batch(world.sql_engine, use, template.replace("KEY", writer.key), ids, lambda rows: rows)
        out = {}
        for i, rows in got.items():
            if rows is NO_ROW or isinstance(rows, Exception):
                out[i] = rows
            else:
                try:
                    out[i] = _one(rows)
                except EntityMissing as ex:
                    out[i] = ex
        return out

    return fn


NODE_READERS: Tuple[Reader, ...] = (
    Reader("return_prop", "node", "RETURN n.p (SQL)", _simple("node", "n.KEY")),
    Reader("return_prop_native", "node", "RETURN n.p on the native executor (Props.Get)", _native_node,
           needs_label=True),
    Reader("properties", "node", "properties(n)", _simple("node", "properties(n)", _props_post)),
    Reader("whole_node", "node", "RETURN n", _whole_node),
    Reader("collect", "node", "collect(n.p)", _simple("node", "collect(n.KEY)"), expect="collect"),
    Reader("with_column", "node", "WITH n.p AS x RETURN x", lambda w, wr, g, ids: _with(w, wr, g, ids, "n")),
    Reader("list_element", "node", "[n.p][0]", _simple("node", "[n.KEY][0]")),
    Reader("map_element", "node", "{v: n.p}", _simple("node", "{v: n.KEY}", _map_v)),
    Reader("path_element", "node", "nodes(p)[0].p", _path("node")),
    Reader("get_node", "node", "engine.get_node", _get_node),
    Reader("get_nodes", "node", "engine.get_nodes", _get_nodes),
    Reader("property_scan", "node", "engine.get_property_pairs", _property_scan),
    Reader("store_get_nodes", "node", "IRISGraphStore.get_nodes", _store_get_nodes),
    Reader("rest", "node", "REST POST /api/cypher, RETURN n.p", _rest("node")),
    Reader("bolt", "node", "Bolt, RETURN n.p", _bolt("node")),
    Reader("export_ndjson", "node", "export_graph_ndjson (default graph only)", _export_reader("node"),
           graphs=DEFAULT_ONLY, expect="export"),
)


def _with(world, writer, graph, ids, var):
    use = f"USE GRAPH '{graph}' " if graph else ""
    if var == "n":
        q = (f"MATCH (n) WHERE n.node_id IN $ids WITH n.node_id AS i, n.{writer.key} AS x RETURN i, x")
    else:
        q = (f"MATCH (a)-[r:{REL}]->(b) WHERE a.node_id IN $ids WITH a.node_id AS i, r.{writer.key} AS x RETURN i, x")
    got = _cypher_batch(world.sql_engine, use, q, ids, lambda rows: rows)
    out = {}
    for i, rows in got.items():
        if rows is NO_ROW or isinstance(rows, Exception):
            out[i] = rows
        else:
            try:
                out[i] = _one(rows)
            except EntityMissing as ex:
                out[i] = ex
    return out


EDGE_READERS: Tuple[Reader, ...] = (
    Reader("return_prop", "edge", "RETURN r.p", _simple("edge", "r.KEY")),
    Reader("properties", "edge", "properties(r)", _simple("edge", "properties(r)", _props_post)),
    Reader("whole_rel", "edge", "RETURN r", _simple("edge", "r", _rel_whole)),
    Reader("collect", "edge", "collect(r.p)", _simple("edge", "collect(r.KEY)"), expect="collect"),
    Reader("with_column", "edge", "WITH r.p AS x RETURN x", lambda w, wr, g, ids: _with(w, wr, g, ids, "r")),
    Reader("list_element", "edge", "[r.p][0]", _simple("edge", "[r.KEY][0]")),
    Reader("map_element", "edge", "{v: r.p}", _simple("edge", "{v: r.KEY}", _map_v)),
    Reader("path_element", "edge", "relationships(p)[0].p", _path("edge")),
    Reader("rest", "edge", "REST POST /api/cypher, RETURN r.p", _rest("edge")),
    Reader("bolt", "edge", "Bolt, RETURN r.p", _bolt("edge")),
    Reader("export_ndjson", "edge", "export_graph_ndjson (default graph only)", _export_reader("edge"),
           graphs=DEFAULT_ONLY, expect="export"),
)
READERS = {"node": NODE_READERS, "edge": EDGE_READERS}

#: Inventory 1c readers that are not matrix columns: {reader: (task, why)}.
READERS_ELSEWHERE: Dict[str, Tuple[str, str]] = {
    "filters (equality, number_spellings, bool_spellings_sql)": ("T010 SC-002",
                                                                 "a filter's answer is rows, the filter matrix's"),
    "CY_JCMP, CY_CMP, CY_SORT_KEY": ("T010 SC-002", "comparison and order: the filter matrix"),
    "_filter_edges_by_properties": ("T043", "a variable-length walk's relationship filter"),
    "CY_TOSTRING, CY_STR_SIZE, CY_ARITH": ("T040", "functions of a stored value (toString, size, +)"),
    "embeddings text": ("T022", "the text embed_nodes sends a model is no typed answer"),
    "db.schema / APOC meta": ("T022", "a kind per label and key, over every node of the label"),
    "CALL yields": ("T022", "a procedure's yielded properties"),
    "GraphQL": ("T022", "the GraphQL schema is generated per label"),
    "IVG.CypherEngine.QueryJson": ("T070", "the ObjectScript run of this matrix (SC-008)"),
    "ledger reads of live values": ("T050", "the ledger's prior values"),
    "snapshot (SELECT *)": ("T062", "the snapshot round trips"),
}


# ------------------------------------------------------------------------------------------------------- cells


def cells() -> List[Tuple[str, str, Optional[str], str, str]]:
    """Every (store, writer id, graph, case id, reader id) of the matrix."""
    out = []
    for w in WRITERS:
        for g in w.graphs:
            for c in w.cases:
                for r in READERS[w.store]:
                    if g in r.graphs and not (r.needs_label and not w.labelled):
                        out.append((w.store, w.id, g, c, r.id))
    return out


def cell_id(store, writer_id, graph, case_id, reader_id) -> str:
    return f"{store}-{writer_id}-{reader_id}-{case_id}-{'named' if graph else 'default'}"


#: data-model.md: a relationship string that spells a number reads as one in 4.8.0 ("0.95", "1"; not ".95", "1e20")
_SPELLS_NUMBER = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")
#: contracts/python-api.md: JSON has no NaN or infinity, so a wrapper holds them as these strings
_WIRE_FLOATS = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}


def _spells_list_or_map(text: str) -> bool:
    if (text[:1], text[-1:]) not in (("[", "]"), ("{", "}")):
        return False
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def _holds_nonfinite(v: Any) -> bool:
    if isinstance(v, float):
        return not math.isfinite(v)
    items = v.values() if isinstance(v, dict) else v if isinstance(v, list) else ()
    return any(_holds_nonfinite(x) for x in items)


def plain_qualifier_reading(o: Oracle) -> Oracle:
    """What a plain qualifier string in a "kind"-line NDJSON file reads as: import_graph_ndjson reads the file as a 4.8.0
    export (the format has no header; only a $ivg_type wrapper keeps a string a string), so its plain strings read as
    4.8.0 read a relationship leaf that is a JSON string (research.md R4, live check 4, measured on
    v4.8.0): one that spells a number (``0.95``, ``1``; not ``.95`` or ``1e20``) as the number, ``true``/``false`` as
    the boolean, text that parses as a JSON list or map as it, ``$Char(0)`` and ``''`` as ``''``, any other as the
    string. A value that is no string reads as itself."""
    v = o.value
    if not isinstance(v, str):
        return o
    if _SPELLS_NUMBER.match(v):
        kind, got = ("float", float(v)) if "." in v else ("integer", int(v))
    elif v in ("true", "false"):
        kind, got = "boolean", v == "true"
    elif _spells_list_or_map(v):
        got = json.loads(v)
        kind = "list" if isinstance(got, list) else "map"
    elif v == "\x00":
        kind, got = "string", ""
    else:
        return o
    return replace(o, kind=kind, value=got, source="research.md R4: 4.8.0's reading of a JSON string leaf")


def oracle_for(writer: Writer, case_id: str) -> Oracle:
    """The answer a cell owes: openCypher's, or what the writer's input format defines (Writer.reading)."""
    o = ORACLE[case_id]
    return writer.reading(o) if writer.reading else o


def export_marked(store: str, value: Any) -> bool:
    """Whether a typed writer stores ``value`` with a type marker, so export_graph_ndjson wraps it: data-model.md's
    marker table, restated from its words. A string 4.8.0 would read as another kind (node and relationship: ``true``,
    ``false``, ``$Char(0)``, text that parses as a JSON list or map, text starting with ``$Char(1)``; a relationship
    string that spells a number too); NaN and the infinities; a node list or map holding one."""
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, (list, dict)):
        return store == "node" and _holds_nonfinite(value)
    if not isinstance(value, str):
        return False
    if value in ("true", "false", "\x00") or value.startswith("\x01") or _spells_list_or_map(value):
        return True
    return store == "edge" and bool(_SPELLS_NUMBER.match(value))


def _unwrap_export(answer: Any, oracle: Oracle, store: str, where: str) -> Any:
    """The value an export line holds for the case: the wrapper's value when the case is marked, else the answer."""
    if not export_marked(store, oracle.value):
        if isinstance(answer, dict) and set(answer) == {"$ivg_type", "value"}:
            raise TypeMismatch(f"{where}: wrapped {answer!r}, 4.8.0's bytes say the kind")
        return answer
    if not (isinstance(answer, dict) and set(answer) == {"$ivg_type", "value"}):
        raise TypeMismatch(f"{where}: {answer!r} is no wrapper, the stored form carries a marker")
    if answer["$ivg_type"] != oracle.kind:
        raise TypeMismatch(f"{where}: wrapped as {answer['$ivg_type']}, openCypher answers {oracle.kind}")
    v = answer["value"]
    if oracle.kind == "float" and isinstance(v, str) and v in _WIRE_FLOATS:
        return _WIRE_FLOATS[v]
    if oracle.kind in ("list", "map") and _holds_nonfinite(oracle.value):
        # data-model.md: a list or map holding NaN or an infinity is its JSON text as Python's json writes it
        if not isinstance(v, str):
            raise TypeMismatch(f"{where}: the wrapper holds {v!r}, not the JSON text of a {oracle.kind} holding NaN")
        try:
            return json.loads(v)
        except ValueError:
            raise TypeMismatch(f"{where}: the wrapper holds {v!r}, which is no JSON text") from None
    return v


def judge(answer: Any, oracle: Oracle, reader: Reader, where: str) -> None:
    """Raise the cell's outcome: nothing when the answer is openCypher's."""
    if answer is NO_ROW:
        raise EntityMissing(f"{where}: no row for the entity")
    if isinstance(answer, ReadFailed):
        raise answer
    if isinstance(answer, EntityMissing):
        raise answer
    if reader.expect == "collect":
        # collect() of one value is the list of it; of a null, [] (TCK expressions/aggregation/Aggregation5.feature
        # [1], `collect()` filtering nulls)
        want_list = [] if oracle.kind == "null" else [oracle.value]
        o = Oracle(id=oracle.id, kind="list", value=want_list, present=True, neo4j_property=oracle.neo4j_property,
              source=oracle.source)
        if answer is ABSENT or answer is None:
            raise TypeMismatch(f"{where}: collect answered {answer!r}, openCypher answers {want_list!r}")
        why = mismatch(answer, o)
        if why:
            raise TypeMismatch(f"{where}: {why}")
        return
    if answer is ABSENT:
        if oracle.present:
            raise TypeMismatch(f"{where}: the property is absent, openCypher answers {oracle.value!r}")
        return
    if not oracle.present and reader.id in ("properties", "whole_node", "whole_rel", "get_node", "get_nodes",
                                            "export_ndjson", "property_scan", "store_get_nodes"):
        # a null is no property (TCK Create1 [11]): a map or row that holds the key at all is wrong
        if answer is not None:
            raise TypeMismatch(f"{where}: holds {answer!r} for a null, openCypher stores no property")
        return
    if reader.expect == "export":
        answer = _unwrap_export(answer, oracle, reader.store, where)
    why = mismatch(answer, oracle)
    if why:
        raise TypeMismatch(f"{where}: {why}")


def run_id() -> str:
    return os.environ.get("IVG_266_RUN_TAG") or ("t266" + uuid.uuid4().hex[:6])


__all__ = ["ABSENT", "NO_ROW", "CASES", "ORACLE", "WRITERS", "READERS", "World", "Ctx", "cells", "cell_id", "judge",
           "oracle_for",
           "WriteRefused", "ReadFailed", "EntityMissing", "TypeMismatch"]
