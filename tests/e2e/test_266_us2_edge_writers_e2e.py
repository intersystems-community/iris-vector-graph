"""Spec 266 T032: every relationship writer (inventory 1b, E1-E24 and i1-i5) stores native JSON leaves and the row's
marker, and a write that only changes a value's kind (same text, FR-003) is a write.

One cell is one (writer, value case, graph). It writes the case through the writer as property ``p`` (``weight`` for
the weight writers) and reads the row's qualifiers and ``^IVG.QualType`` straight from IRIS
(tests/e2e/typed266_us2.py): the leaf is ``typed_kinds.rel_stored``'s, the marker ``typed_kinds.rel_marker``'s. The
writers are the SC-001 matrix's (tests/e2e/typed266_matrix.py) plus the routes it leaves out; a route this file does
not write is in :data:`ELSEWHERE` with the task whose tests cover it.

Cells that fail on this branch before the writers change are in tests/e2e/typed266_us2_known_failures.json, each with
the task whose change makes it pass, and run as strict xfails: a listed cell that passes fails as XPASS(strict), and
comes off the list in the change that fixed it. ``IVG_266_US2_CALIBRATE=1`` runs every cell without the list.

    IVG_NS_IVG470U2=IVG470U2 pytest tests/e2e/test_266_us2_edge_writers_e2e.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_matrix as mx
from tests.e2e import typed266_us2 as u2
from tests.fixtures.typed_values import CASE_BY_ID, CASES

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U2")]

KNOWN_PATH = Path(__file__).with_name("typed266_us2_known_failures.json")
KNOWN = {} if os.environ.get("IVG_266_US2_CALIBRATE") else (
    json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {})

REL = mx.REL
G = "g266u2"
#: A list holding NaN has no relationship encoding: the marker types a leaf, not an element inside one (spec 266
#: leaves it open), and JSON cannot spell NaN, so every writer refuses it (tested in test_list_nan_is_refused).
CASE_IDS = tuple(c.id for c in CASES if c.id != "list_nan")

#: Inventory routes that are no row here: {route: (task, why)}.
ELSEWHERE = {
    "E20": ("T050", "a ledger relationship create needs the ledger's typed ops (Phase 6); set_qual's marker is below"),
    "E21": ("T021", "the FHIR graph writes the JSON of FHIR resources, not a caller's value"),
    "E22": ("T062", "restore_snapshot replaces the namespace's rows; the snapshot round trips have their own file"),
    "E24": ("T051", "the as-of scratch namespace is a ledger route with a namespace of its own"),
    "i3": ("T063", "the 4.0.0 rescue copies rows byte for byte"),
    "i4": ("T012c", "the ekey backfill writes no qualifier"),
}

#: The matrix's relationship writers, by the task whose change makes their cells pass.
PYTHON_WRITERS = ("E1", "E1w", "E2m", "E2r", "E4", "E5", "E7", "E8", "E23n", "E23x")
CYPHER_WRITERS = ("E9", "E10", "E10m", "E11", "E13", "E14", "E15", "E16a", "E16b", "E17a", "E17b", "E18")


class World:
    """A connection and engine per writer and graph (a long-shared connection lost its message order in the T010
    calibration runs), the Native API on it, and a tag that makes every run's ids its own."""

    def __init__(self):
        self.tag = mx.run_id() + "u2"
        self.conn = self.engine = self.native = None
        self.key = None

    def use(self, key) -> "World":
        if key != self.key:
            self.close()
            import iris

            self.conn = u2.connect()
            self.engine = u2.engine(self.conn)
            self.native = iris.createIRIS(self.conn)
            self.key = key
        return self

    def ctx(self) -> mx.Ctx:
        return mx.Ctx(engine=self.engine, conn=self.conn, ns=u2.NS, tag=self.tag)

    def ids(self, *parts) -> tuple:
        base = "_".join([self.tag, *[str(p) for p in parts]])
        return base + "_a", base + "_b"

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None


@pytest.fixture(scope="module")
def world():
    w = World()
    yield w
    w.close()


def _mark(cid: str, raises=AssertionError):
    task = KNOWN.get(cid)
    return [pytest.mark.xfail(strict=True, raises=raises, reason=u2.WHY[task])] if task else []


def _graph_id(graph) -> str:
    return "named" if graph else "default"


# ------------------------------------------------------------------------------------------- the matrix's writers


def _writer_params():
    out = []
    for wid in PYTHON_WRITERS + CYPHER_WRITERS:
        writer = mx.WRITER_BY_ID[wid]
        for graph in writer.graphs:
            for case_id in writer.cases:
                if case_id not in CASE_IDS:
                    continue
                cid = f"{wid}-{case_id}-{_graph_id(graph)}"
                out.append(pytest.param(wid, graph, case_id, id=cid, marks=_mark(cid)))
    return out


@pytest.mark.parametrize("writer_id,graph,case_id", _writer_params())
def test_writer_stores_native_leaves_and_the_marker(world, writer_id, graph, case_id):
    writer = mx.WRITER_BY_ID[writer_id]
    w = world.use((writer_id, graph))
    a, b = w.ids(writer_id, _graph_id(graph), case_id)
    value = CASE_BY_ID[case_id].value
    try:
        writer.fn(w.ctx(), graph, a, b, value)
    except Exception as ex:  # noqa: BLE001 - the cell's answer: the writer refused a value openCypher stores
        w.conn.rollback()
        raise AssertionError(f"{writer_id} refused {value!r}: {type(ex).__name__}: {ex}") from ex
    want = {writer.key: value}
    if writer_id == "E15":  # SET r.p = r.q over q written by create_edge: both leaves hold the value
        want = {"q": value, "p": value}
    u2.assert_row(w.conn, w.native, graph, a, REL, b, want, where=f"{writer_id} {case_id}")


@pytest.mark.parametrize("writer_id", [pytest.param(w, id=f"listnan-{w}", marks=_mark(f"listnan-{w}"))
                                       for w in ("E1", "E5", "E7", "E8")])
def test_list_nan_is_refused(world, writer_id):
    """No relationship writer stores a list holding NaN: JSON cannot spell it and a marker types whole leaves."""
    w = world.use((writer_id, "list_nan"))
    a, b = w.ids(writer_id, "list_nan")
    try:
        mx.WRITER_BY_ID[writer_id].fn(w.ctx(), None, a, b, [1.0, float("nan")])
    except ValueError as ex:
        assert "NaN" in str(ex), ex
    else:
        raise AssertionError(f"{writer_id} stored a list holding NaN")
    finally:
        w.conn.rollback()


# ------------------------------------------------------------------------------- routes the matrix does not write


def _cases(*ids):
    return [c for c in CASE_IDS if c in ids] if ids else list(CASE_IDS)


def _route_params(route, graphs=(None, G), cases=None):
    out = []
    for graph in graphs:
        for case_id in cases or CASE_IDS:
            cid = f"{route}-{case_id}-{_graph_id(graph)}"
            out.append(pytest.param(graph, case_id, id=cid, marks=_mark(cid)))
    return out


@pytest.mark.parametrize("graph,case_id", _route_params("E3"))
def test_e3_adopting_a_temporal_row_stores_native_leaves_and_the_marker(world, graph, case_id):
    """create_edge over a triple whose only row is a temporal edge's marked row adopts it (ADR-0009)."""
    w = world.use(("E3", graph))
    a, b = w.ids("E3", _graph_id(graph), case_id)
    value = CASE_BY_ID[case_id].value
    for n in (a, b):
        w.engine.create_node(n, labels=[mx.LABEL], graph=graph)
    w.engine.create_edge_temporal(a, REL, b, timestamp=1_700_000_000_000, graph=graph or "")
    u2.assert_row(w.conn, w.native, graph, a, REL, b, {"temporal": True}, where="E3 marked row")
    try:
        adopted = w.engine.create_edge(a, REL, b, qualifiers={"p": value}, graph=graph)
    except Exception as ex:  # noqa: BLE001 - the cell's answer: the writer refused a value openCypher stores
        w.conn.rollback()
        raise AssertionError(f"E3 refused {value!r}: {type(ex).__name__}: {ex}") from ex
    assert adopted is True
    u2.assert_row(w.conn, w.native, graph, a, REL, b, {"p": value}, where=f"E3 {case_id}")


@pytest.mark.parametrize("graph", [None, G], ids=["default", "named"])
def test_e6_edges_without_properties_store_no_leaf_and_no_marker(world, graph):
    w = world.use(("E6", graph))
    a, b = w.ids("E6", _graph_id(graph))
    c, d = w.ids("E6i", _graph_id(graph))
    for n in (a, b, c, d):
        w.engine.create_node(n, labels=[mx.LABEL], graph=graph)
    w.engine.bulk_create_edges([{"source_id": a, "predicate": REL, "target_id": b}], graph=graph)
    u2.assert_row(w.conn, w.native, graph, a, REL, b, {}, where="E6 bulk_create_edges")
    if graph is None:  # bulk_ingest_edges writes the default graph only
        w.engine.bulk_ingest_edges([(c, d, REL)])
        u2.assert_row(w.conn, w.native, graph, c, REL, d, {}, where="E6 bulk_ingest_edges")


@pytest.mark.parametrize("graph,case_id", _route_params("E12", graphs=("g266u2m",)))
def test_e12_a_keyed_multigraph_create_stores_native_leaves_and_the_marker(world, graph, case_id):
    """In a multigraph a second Cypher CREATE of the triple is a parallel edge at ekey 1 (spec 234)."""
    w = world.use(("E12", graph))
    a, b = w.ids("E12", case_id)
    value = CASE_BY_ID[case_id].value
    if not w.engine.is_multigraph(graph):
        w.engine.set_multigraph(graph, True)
    w.engine.execute_cypher(f"USE GRAPH '{graph}' CREATE (:T266 {{id: $a}})-[:T266R {{p: 0}}]->(:T266 {{id: $b}})",
                            {"a": a, "b": b}, raise_on_error=True)
    w.engine.execute_cypher(f"USE GRAPH '{graph}' MATCH (x:T266 {{id: $a}}), (y:T266 {{id: $b}}) "
                            "CREATE (x)-[:T266R {p: $v}]->(y)", {"a": a, "b": b, "v": value}, raise_on_error=True)
    u2.assert_row(w.conn, w.native, graph, a, REL, b, {"p": value}, ekey=1, where=f"E12 {case_id}")


RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
SUBCLASS = "http://www.w3.org/2000/01/rdf-schema#subClassOf"


def test_i1_an_inference_edge_carries_its_constant_and_no_marker(world):
    graph = "g266u2i"
    w = world.use(("i1", graph))
    x, a = w.ids("i1x")
    _b, b = w.ids("i1b")
    for n in (x, a, b):
        w.engine.create_node(n, graph=graph)
    w.engine.create_edge(x, RDF_TYPE, a, graph=graph)
    w.engine.create_edge(a, SUBCLASS, b, graph=graph)
    assert w.engine.materialize_inference(graph=graph)["inferred"] >= 1
    u2.assert_row(w.conn, w.native, graph, x, RDF_TYPE, b, {"inferred": True}, where="i1")


@pytest.mark.parametrize("graph", [None, G], ids=["default", "named"])
@pytest.mark.parametrize("weight", [1.0, 2.5], ids=["w1", "w2_5"])
def test_i2_a_temporal_structural_row_carries_its_constant_and_no_marker(world, graph, weight):
    w = world.use(("i2", graph))
    a, b = w.ids("i2", _graph_id(graph), weight)
    w.engine.create_edge_temporal(a, REL, b, timestamp=1_700_000_000_000, weight=weight, graph=graph or "")
    want = {"temporal": True, **({"weight": weight} if weight != 1.0 else {})}
    u2.assert_row(w.conn, w.native, graph, a, REL, b, want, where="i2")


#: i5, the attribute a typed edge's ^KG("edgeprop") would hold for each case (T037): ``(ObjectScript value, marker)``.
#: A number stays a number and a string a string, as 4.8.0 reads them; the marker ``$LB(kind, text)`` types a value
#: whose 4.8.0 reading is another kind (a float with an integral value, a boolean, a list or map stored as its JSON
#: text). Storing null removes the attribute. NaN and the infinities reach the class as JSON, which cannot spell them.
#: T037 is deferred past 4.9.0 (spec 266 clarification 2026-12-08): these cells stay strict xfails, and
#: test_a_temporal_attribute_reads_as_4_8_0_reads_it pins what 4.9.0 does instead.
EDGEPROP_CASES = tuple(c for c in CASE_IDS if c not in ("float_nan", "float_inf", "float_ninf"))


def edgeprop_expected(value):
    from iris_vector_graph.typed_kinds import _kind_of

    kind = _kind_of(value)
    if kind == "null":
        return None, None
    if kind == "boolean":
        return int(value), ("B", str(int(value)))
    if kind in ("list", "map"):
        text = json.dumps(value, separators=(",", ":"))
        return text, ("L" if kind == "list" else "M", text)
    if kind == "float" and float(value).is_integer():
        text = str(int(value))
        return int(value), ("F", text)
    return value, None


@pytest.mark.parametrize("graph,case_id", _route_params("i5", cases=EDGEPROP_CASES))
def test_i5_a_temporal_attribute_keeps_its_kind(world, graph, case_id):
    from tests.e2e.helpers.typed_markers import edgeprop_marker

    w = world.use(("i5", graph))
    a, b = w.ids("i5", _graph_id(graph), case_id)
    value = CASE_BY_ID[case_id].value
    ts = 1_700_000_000_000
    w.engine.create_edge_temporal(a, REL, b, timestamp=ts, attrs={"k": value}, graph=graph or None)
    gkey = w.native.classMethodValue("Graph.KG.GraphKey", "ForIndex", graph or "")
    stored_value, marker = edgeprop_expected(value)
    defined = int(w.native.isDefined("^KG", "edgeprop", gkey, ts, a, REL, b, "k") or 0)
    if stored_value is None:
        assert defined == 0, "a null attribute is no attribute"
    else:
        got = w.native.get("^KG", "edgeprop", gkey, ts, a, REL, b, "k")
        got = "" if got is None else got
        if isinstance(stored_value, str):
            assert got == stored_value, (got, stored_value)
        else:  # an ObjectScript number: the marker, not the value, says integer or float
            assert not isinstance(got, str) and float(got) == float(stored_value), (got, stored_value)
    assert edgeprop_marker(w.native, gkey, ts, a, REL, b, "k") == marker


#: The 4.8.0 child's half of the pin: it writes each case's twin edge with 4.8.0's create_edge_temporal, then reads
#: both twins with 4.8.0's get_edge_attrs. A refusal is recorded as its class name, not raised.
_PIN_480 = """
from iris_vector_graph import IRISGraphEngine
import iris
conn = iris.connect("localhost", payload["port"], payload["ns"], "_SYSTEM", "SYS")
eng = IRISGraphEngine(conn, embedding_dimension=768)
graph, ts, rel = payload["graph"], payload["ts"], payload["rel"]
out = {}
for cid, e in payload["edges"].items():
    try:
        eng.create_edge_temporal(e["a480"], rel, e["b480"], timestamp=ts, attrs={"k": decode(e["value"])},
                                 graph=graph)
        error = None
    except Exception as exc:
        error = type(exc).__name__
    out[cid] = {"error": error, **{"read" + side: json.dumps(eng.get_edge_attrs(ts, e["a" + side], rel, e["b" + side],
                                                                            graph=graph))
                                   for side in ("480", "490")}}
conn.close()
print(json.dumps(out))
"""


def _raw_edgeprop(native, gkey, ts, a, b):
    """``(type, value)`` of the stored ^KG("edgeprop") attribute ``k``, None when it is not stored."""
    if not int(native.isDefined("^KG", "edgeprop", gkey, ts, a, REL, b, "k") or 0):
        return None
    got = native.get("^KG", "edgeprop", gkey, ts, a, REL, b, "k")
    return ("text", got) if isinstance(got, str) else ("number", float(got))


@pytest.mark.parametrize("graph", [None, G], ids=["default", "named"])
def test_a_temporal_attribute_reads_as_4_8_0_reads_it(world, graph):
    """Spec 266 clarification 2026-12-08: temporal edge attributes keep 4.8.0's typing in 4.9.0 (T037 deferred).

    Each case is written twice, by this checkout and by the released 4.8.0 wheel, and each edge is read by both. The
    four reads, the stored ^KG("edgeprop") values and any refusal agree, and no attribute carries a marker. The
    oracle is 4.8.0 itself, never this checkout's output.
    """
    from tests.e2e.helpers import legacy_480
    from tests.e2e.helpers.typed_markers import edgeprop_marker

    w = world.use(("pin480", graph))
    ts = 1_700_000_000_000
    edges, errors490 = {}, {}
    for cid in EDGEPROP_CASES:
        a480, b480 = w.ids("pin", _graph_id(graph), cid, "480")
        a490, b490 = w.ids("pin", _graph_id(graph), cid, "490")
        value = CASE_BY_ID[cid].value
        try:
            w.engine.create_edge_temporal(a490, REL, b490, timestamp=ts, attrs={"k": value}, graph=graph)
            errors490[cid] = None
        except Exception as exc:  # recorded: a refusal is compared with 4.8.0's, not hidden
            errors490[cid] = type(exc).__name__
        edges[cid] = {"a480": a480, "b480": b480, "a490": a490, "b490": b490, "value": legacy_480.encode(value)}
    got480 = legacy_480._run(_PIN_480, {"ns": u2.NS, "port": u2.PORT, "graph": graph, "ts": ts, "rel": REL,
                                        "edges": edges})
    gkey = w.native.classMethodValue("Graph.KG.GraphKey", "ForIndex", graph or "")
    wrong = []
    for cid, e in edges.items():
        old = got480[cid]
        reads = {
            "4.8.0 reads 4.8.0's": u2._tokens(old["read480"]),
            "4.8.0 reads 4.9.0's": u2._tokens(old["read490"]),
            "4.9.0 reads 4.8.0's": u2._tokens(json.dumps(
                w.engine.get_edge_attrs(ts, e["a480"], REL, e["b480"], graph=graph))),
            "4.9.0 reads 4.9.0's": u2._tokens(json.dumps(
                w.engine.get_edge_attrs(ts, e["a490"], REL, e["b490"], graph=graph))),
        }
        oracle = reads["4.8.0 reads 4.8.0's"]
        for who, read in reads.items():
            if read != oracle:
                wrong.append(f"{cid}: {who} {read!r}, 4.8.0 reads its own {oracle!r}")
        if errors490[cid] != old["error"]:
            wrong.append(f"{cid}: 4.9.0 refusal {errors490[cid]}, 4.8.0 refusal {old['error']}")
        raw480 = _raw_edgeprop(w.native, gkey, ts, e["a480"], e["b480"])
        raw490 = _raw_edgeprop(w.native, gkey, ts, e["a490"], e["b490"])
        if raw490 != raw480:
            wrong.append(f"{cid}: 4.9.0 stores {raw490!r}, 4.8.0 stores {raw480!r}")
        for side in ("480", "490"):
            marker = edgeprop_marker(w.native, gkey, ts, e["a" + side], REL, e["b" + side], "k")
            if marker is not None:
                wrong.append(f"{cid}: the {side} edge's attribute has marker {marker!r}")
    assert not wrong, "\n".join(wrong)
    # the reads are of real attributes: every value 4.8.0 accepted, null aside, is one it reads back
    empty = [cid for cid in edges if CASE_BY_ID[cid].value is not None and got480[cid]["error"] is None
             and got480[cid]["read480"] == "{}"]
    assert not empty, empty


# ----------------------------------------------------------------------------------- same text, other kind (FR-003)

#: (first, then): the second write has the first's text and another kind.
SAME_TEXT = [("str_0_95", "float_0_95"), ("float_0_95", "str_0_95"), ("str_1", "int_1"), ("int_1", "str_1"),
             ("str_true", "bool_true"), ("bool_true", "str_true"), ("str_list", "list_12"), ("list_12", "str_list")]


def _over_create_edge(mode):
    def write(w, graph, a, b, value):
        assert w.engine.create_edge(a, REL, b, qualifiers={"p": value}, graph=graph, on_exists=mode) is False
    return write


def _over_cypher(clause, match=mx._MATCH_R):
    def write(w, graph, a, b, value):
        use = f"USE GRAPH '{graph}' " if graph else ""
        w.engine.execute_cypher(use + match + clause, {"a": a, "b": b, "v": value}, raise_on_error=True)
    return write


#: route -> (write over the row create_edge made, task)
OVER = {
    "E2m": (_over_create_edge("merge"), "T036"),
    "E2r": (_over_create_edge("replace"), "T036"),
    "E5m": (lambda w, g, a, b, v: w.engine.bulk_create_edges(
        [{"source_id": a, "predicate": REL, "target_id": b, "qualifiers": {"p": v}}], graph=g, on_exists="merge"),
        "T036"),
    "E13": (_over_cypher("SET r.p = $v"), "T035"),
    "E16a": (_over_cypher("SET r = {p: $v}"), "T035"),
    "E16b": (_over_cypher("SET r += {p: $v}"), "T035"),
    "E17b": (_over_cypher("SET r.p = $v", match="MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) "
                          "MERGE (x)-[r:T266R]->(y) ON MATCH "), "T035"),
}


def _same_text_params():
    out = []
    for route in OVER:
        for graph in (None, G):
            for first, then in SAME_TEXT:
                cid = f"FR003-{route}-{first}-then-{then}-{_graph_id(graph)}"
                out.append(pytest.param(route, graph, first, then, id=cid, marks=_mark(cid)))
    return out


@pytest.mark.parametrize("route,graph,first,then", _same_text_params())
def test_a_write_of_the_same_text_as_another_kind_is_a_write(world, route, graph, first, then):
    w = world.use(("FR003", route, graph))
    a, b = w.ids("fr3", route, _graph_id(graph), first, then)
    for n in (a, b):
        w.engine.create_node(n, labels=[mx.LABEL], graph=graph)
    assert w.engine.create_edge(a, REL, b, qualifiers={"p": CASE_BY_ID[first].value}, graph=graph) is True
    OVER[route][0](w, graph, a, b, CASE_BY_ID[then].value)
    u2.assert_row(w.conn, w.native, graph, a, REL, b, {"p": CASE_BY_ID[then].value}, where=f"{route} {first}->{then}")


def test_set_edge_weight_over_a_weight_string_is_a_write(world):
    """FR-003 for set_edge_weight (default graph only): a weight stored as the string '0.95' becomes the float."""
    w = world.use(("FR003", "E4"))
    a, b = w.ids("fr3", "E4")
    for n in (a, b):
        w.engine.create_node(n, labels=[mx.LABEL])
    assert w.engine.create_edge(a, REL, b, qualifiers={"weight": "0.95"}) is True
    assert w.engine.set_edge_weight(a, REL, b, 0.95) is True
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"weight": 0.95}, where="E4 '0.95' -> 0.95")


# ------------------------------------------------------------------- a one-leaf write keeps the other leaves' markers

#: route -> (a write of leaf ``b`` alone, what b holds after it, task)
ONE_LEAF = {
    "create_edge-merge": (lambda w, g, a, b: w.engine.create_edge(a, REL, b, qualifiers={"b": 2}, graph=g,
                                                                 on_exists="merge"), 2, "T036"),
    "set_edge_weight": (lambda w, g, a, b: w.engine.set_edge_weight(a, REL, b, 2.5), 2.5, "T036"),
    "SET r.b": (lambda w, g, a, b: _over_cypher("SET r.b = 2")(w, g, a, b, None), 2, "T035"),
    "SET r.b = null": (lambda w, g, a, b: _over_cypher("SET r.b = null")(w, g, a, b, None), None, "T035"),
    "REMOVE r.b": (lambda w, g, a, b: _over_cypher("REMOVE r.b")(w, g, a, b, None), None, "T035"),
}


def _one_leaf_params():
    out = []
    for route in ONE_LEAF:
        graphs = (None,) if route == "set_edge_weight" else (None, G)
        for graph in graphs:
            cid = f"oneleaf-{route}-{_graph_id(graph)}"
            out.append(pytest.param(route, graph, id=cid, marks=_mark(cid)))
    return out


@pytest.mark.parametrize("route,graph", _one_leaf_params())
def test_a_one_leaf_write_keeps_the_other_leaves_markers(world, route, graph):
    """A row whose leaves a ('0.95') and c ('true') carry marker S keeps both after a write of leaf b alone."""
    w = world.use(("oneleaf", route, graph))
    a, b = w.ids("one", route.replace(" ", "_").replace("=", ""), _graph_id(graph))
    for n in (a, b):
        w.engine.create_node(n, labels=[mx.LABEL], graph=graph)
    key = "weight" if route == "set_edge_weight" else "b"
    assert w.engine.create_edge(a, REL, b, qualifiers={"a": "0.95", key: 1, "c": "true"}, graph=graph) is True
    u2.assert_row(w.conn, w.native, graph, a, REL, b, {"a": "0.95", key: 1, "c": "true"}, where=f"{route} before")
    fn, after, _task = ONE_LEAF[route]
    fn(w, graph, a, b)
    u2.assert_row(w.conn, w.native, graph, a, REL, b, {"a": "0.95", key: after, "c": "true"}, where=f"{route} after")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=u2.WHY["T050"])
def test_a_ledger_set_qualifier_keeps_the_other_leaves_markers(world):
    from iris_vector_graph.ledger.changeset import Changeset

    w = world.use(("oneleaf", "ledger"))
    a, b = w.ids("one", "ledger")
    for n in (a, b):
        w.engine.create_node(n, labels=[mx.LABEL])
    assert w.engine.create_edge(a, REL, b, qualifiers={"a": "0.95", "b": 1}) is True
    w.engine.ledger.enable()
    try:
        w.engine.ledger.commit(Changeset(actor="t266", actor_type="test").set_qualifier((a, REL, b), "b", "2"))
    finally:
        w.engine.ledger.disable()
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"a": "0.95", "b": "2"}, where="ledger set_qual")


def test_every_route_is_a_cell_here_or_covered_elsewhere():
    """Inventory 1b: E1-E24 and i1-i5 are each written here or listed in ELSEWHERE with their task."""
    here = {"E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10", "E11", "E12", "E13", "E14", "E15", "E16",
            "E17", "E18", "E19", "E23", "i1", "i2", "i5"}
    routes = {f"E{i}" for i in range(1, 25)} | {f"i{i}" for i in range(1, 6)}
    assert routes - here == set(ELSEWHERE), sorted(routes - here - set(ELSEWHERE))
    assert {w.rstrip("abmnrwx") for w in PYTHON_WRITERS + CYPHER_WRITERS} <= here
