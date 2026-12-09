"""Spec 266 T037 (FR-002): a temporal edge attribute (``^KG("edgeprop")``) reads back as the kind it was written as.

Every write route of ``Graph.KG.TemporalIndex`` (``create_edge_temporal``, ``bulk_create_edges_temporal``, an NDJSON
``temporal_edge`` line through ``import_graph_ndjson``, a ledger changeset's ``create_temporal_edge``) writes each value
case as attribute ``k``, and every reader that returns attributes (``get_edge_attrs``, ``iter_edges_in_window``,
``get_latest_edges``, ``export_temporal_edges_ndjson``) answers openCypher's value and kind for it
(tests/fixtures/typed_values.py's oracle, from the TCK and Neo4j, never from IVG). A null is no attribute.

The stored form is tests/e2e/test_266_us2_edge_writers_e2e.py's (route i5): a value whose 4.8.0 reading is another
kind carries ``^IVG.EdgePropType(gkey, ts, s, p, o, key) = $LB(kind, text)``, honoured only while the stored text is
``text``. So a value written before the upgrade (no marker) reads as 4.8.0 read it (FR-017): an ObjectScript number as
a JSON number, anything else as its text. A write of the same text as another kind (FR-003) and every removal of an
edge take the marker with them.

No temporal reader filters on an attribute value, so none needs the typed comparison; temporal Cypher reads no
attribute (``RETURN r.k`` of a window match reads only ``ts`` and ``weight``).

    IVG_NS_IVG470T7=IVG470T7 pytest tests/e2e/test_266_t037_temporal_attrs_e2e.py
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Callable, Dict

import pytest

from iris_vector_graph.typed_kinds import _kind_of
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_matrix as mx
from tests.e2e.helpers.typed_markers import edgeprop_marker
from tests.fixtures.typed_values import CASE_BY_ID, CASES, ORACLE

NS = os.environ.get("IVG_NS_IVG470T7", "")
PORT = int(os.environ.get("IVG_PORT", "31972"))

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470T7")]

REL = "T037REL"
G = "g266t7"
TS = 1_700_000_000
GRAPHS = pytest.mark.parametrize("graph", [None, G], ids=["default", "named"])
#: JSON cannot spell NaN or an infinity, and a list holding NaN has no encoding: no route can send them.
ATTR_CASES = tuple(c.id for c in CASES if c.id not in ("float_nan", "float_inf", "float_ninf", "list_nan"))
#: Where a route's NDJSON files go (never /tmp)
SCRATCH = Path.home() / ".cache" / "ivg-bench" / "spec-266" / "t037"


class World:
    """One connection, engine and Native API handle, and a tag that makes this run's ids its own."""

    def __init__(self):
        import iris

        from iris_vector_graph import IRISGraphEngine

        self.tag = mx.run_id() + "t7"
        self.conn = iris.connect("localhost", PORT, NS, "_SYSTEM", "SYS")
        self.engine = IRISGraphEngine(self.conn, embedding_dimension=768, namespace=NS)
        self.native = iris.createIRIS(self.conn)

    def ids(self, *parts) -> tuple:
        base = "_".join([self.tag, *[str(p) for p in parts]])
        return base + "_a", base + "_b"

    def gkey(self, graph) -> Any:
        return self.native.classMethodValue("Graph.KG.GraphKey", "ForIndex", graph or "")

    def close(self):
        self.conn.close()


@pytest.fixture(scope="module")
def world():
    w = World()
    yield w
    w.close()


def _gid(graph) -> str:
    return "named" if graph else "default"


# ----------------------------------------------------------------------------------------------- write routes


def _w_single(w: World, graph, a, b, attrs, ts=TS, mode=""):
    w.engine.create_edge_temporal(a, REL, b, timestamp=ts, attrs=attrs, graph=graph, mode=mode or "")


def _w_bulk(w: World, graph, a, b, attrs, ts=TS):
    n = w.engine.bulk_create_edges_temporal([{"s": a, "p": REL, "o": b, "ts": ts, "attrs": attrs}], graph=graph)
    assert int(n) == 1, n


def _w_ndjson(w: World, graph, a, b, attrs, ts=TS):
    assert graph is None, "import_graph_ndjson writes temporal edges to the default graph"
    SCRATCH.mkdir(parents=True, exist_ok=True)
    path = SCRATCH / f"{a}.ndjson"
    line = {"kind": "temporal_edge", "source": a, "predicate": REL, "target": b, "timestamp": ts, "weight": 1.0,
            "attrs": attrs}
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    try:
        w.engine.import_graph_ndjson(str(path), upsert_nodes=False)
    finally:
        path.unlink()


def _w_ledger(w: World, graph, a, b, attrs, ts=TS):
    from iris_vector_graph.ledger.changeset import Changeset

    cs = Changeset(actor="t037", actor_type="test", message="typed temporal edge attribute")
    cs.create_temporal_edge(a, REL, b, ts=ts, graph=graph, attrs=attrs)
    w.engine.ledger.commit(cs)


WRITERS: Dict[str, Callable] = {"single": _w_single, "bulk": _w_bulk, "ndjson": _w_ndjson, "ledger": _w_ledger}
#: import_graph_ndjson writes temporal edges to the default graph whatever ``graph`` says (its docstring).
DEFAULT_ONLY = {"ndjson"}


@pytest.fixture(scope="module")
def ledger_on(world):
    """The ledger route needs the ledger enabled; this namespace is this file's own (gate group t037266)."""
    world.engine.ledger.enable()
    yield
    world.engine.ledger.disable()


# ----------------------------------------------------------------------------------------------- readers


def _r_attrs(w: World, graph, a, b) -> dict:
    return w.engine.get_edge_attrs(TS, a, REL, b, graph=graph)


def _r_window(w: World, graph, a, b) -> dict:
    with w.engine.iter_edges_in_window(TS, TS, source=a, predicates=[REL], graph=graph) as cur:
        events = [e for e in cur if e["o"] == b]
    assert len(events) == 1, events
    return events[0]["attrs"]


def _r_latest(w: World, graph, a, b) -> dict:
    events = [e for e in w.engine.get_latest_edges([a], predicate=REL, graph=graph) if e["o"] == b]
    assert len(events) == 1, events
    return events[0]["attrs"]


def _r_export(w: World, graph, a, b) -> dict:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    path = SCRATCH / f"{a}.export.ndjson"
    try:
        w.engine.export_temporal_edges_ndjson(str(path), start=TS, end=TS, predicate=REL, graph=graph)
        lines = [json.loads(t) for t in path.read_text(encoding="utf-8").splitlines() if t.strip()]
    finally:
        if path.exists():
            path.unlink()
    events = [e for e in lines if e.get("source") == a and e.get("target") == b]
    assert len(events) == 1, events
    return events[0]["attrs"]


READERS: Dict[str, Callable] = {"attrs": _r_attrs, "window": _r_window, "latest": _r_latest, "export": _r_export}


def same(got: Any, want: Any) -> bool:
    """``got`` is ``want``, kind for kind: 1 is not 1.0 nor True, '1' is not 1, element by element in a list or map."""
    if _kind_of(got) != _kind_of(want):
        return False
    if isinstance(want, list):
        return len(got) == len(want) and all(same(g, x) for g, x in zip(got, want))
    if isinstance(want, dict):
        return got.keys() == want.keys() and all(same(got[k], want[k]) for k in want)
    if isinstance(want, float):
        return got == want or (math.isnan(got) and math.isnan(want))
    return got == want


def assert_answer(attrs: dict, case_id: str, where: str) -> None:
    oracle = ORACLE[case_id]
    if not oracle.present:
        assert "k" not in attrs, f"{where}: a null attribute is no attribute, read {attrs!r}"
        return
    assert "k" in attrs, f"{where}: attribute k is missing from {attrs!r}"
    assert same(attrs["k"], oracle.value), (
        f"{where}: read {attrs['k']!r} ({_kind_of(attrs['k'])}), openCypher answers {oracle.value!r} ({oracle.kind})")


# ----------------------------------------------------------------------------------------- every route x reader


def _cells():
    out = []
    for wid in WRITERS:
        for graph in (None,) if wid in DEFAULT_ONLY else (None, G):
            for case_id in ATTR_CASES:
                out.append(pytest.param(wid, graph, case_id, id=f"{wid}-{case_id}-{_gid(graph)}"))
    return out


@pytest.mark.parametrize("writer_id,graph,case_id", _cells())
def test_every_reader_answers_the_kind_written(world, ledger_on, writer_id, graph, case_id):
    a, b = world.ids(writer_id, _gid(graph), case_id)
    WRITERS[writer_id](world, graph, a, b, {"k": CASE_BY_ID[case_id].value})
    wrong = []
    for rid, read in READERS.items():
        try:
            assert_answer(read(world, graph, a, b), case_id, f"{writer_id} via {rid}")
        except AssertionError as ex:
            wrong.append(str(ex))
    assert not wrong, "\n".join(wrong)


@GRAPHS
def test_one_edge_holds_every_kind_at_once(world, graph):
    """Several attributes of one edge, each its own kind: the markers are per key."""
    a, b = world.ids("many", _gid(graph))
    values = {f"k_{c}": CASE_BY_ID[c].value for c in ATTR_CASES}
    world.engine.create_edge_temporal(a, REL, b, timestamp=TS, attrs=values, graph=graph)
    for rid, read in READERS.items():
        got = read(world, graph, a, b)
        for c in ATTR_CASES:
            key = f"k_{c}"
            if not ORACLE[c].present:
                assert key not in got, (rid, key)
            else:
                assert same(got.get(key, "<missing>"), ORACLE[c].value), (rid, key, got.get(key, "<missing>"))


# ------------------------------------------------------------------------------- same text, other kind (FR-003)

#: (first, then): an update of the edge writes the second over the first; the second's text is the first's.
KIND_CHANGES = {
    "float-then-int": (1.0, 1),
    "int-then-float": (1, 1.0),
    "bool-then-int": (True, 1),
    "int-then-bool": (1, True),
    "list-then-text": ([1, 2], "[1,2]"),
    "text-then-list": ("[1,2]", [1, 2]),
    "map-then-text": ({"a": 1}, '{"a":1}'),
}


@pytest.mark.parametrize("first,then", list(KIND_CHANGES.values()), ids=list(KIND_CHANGES))
@GRAPHS
def test_an_update_to_the_same_text_as_another_kind_is_a_write(world, graph, first, then):
    a, b = world.ids("fr003", _gid(graph), json.dumps(first), json.dumps(then))
    _w_single(world, graph, a, b, {"k": first})
    assert same(_r_attrs(world, graph, a, b)["k"], first)
    _w_single(world, graph, a, b, {"k": then}, mode="update")
    for rid, read in READERS.items():
        got = read(world, graph, a, b)["k"]
        assert same(got, then), (rid, got, then)


@GRAPHS
def test_an_insert_that_collides_keeps_the_first_value_and_its_kind(world, graph):
    a, b = world.ids("collide", _gid(graph))
    _w_single(world, graph, a, b, {"k": 1.0})
    _w_single(world, graph, a, b, {"k": 1})  # an insert at occupied coordinates changes no store (spec 254)
    got = _r_attrs(world, graph, a, b)["k"]
    assert same(got, 1.0), got


@GRAPHS
def test_an_update_that_drops_a_key_takes_its_marker(world, graph):
    a, b = world.ids("dropkey", _gid(graph))
    _w_single(world, graph, a, b, {"k": True, "j": 2})
    _w_single(world, graph, a, b, {"j": 3}, mode="update")
    gkey = world.gkey(graph)
    assert edgeprop_marker(world.native, gkey, TS, a, REL, b, "k") is None
    assert _r_attrs(world, graph, a, b) == {"j": 3}


# ----------------------------------------------------------------------------------- a removal takes the markers


def _marked_edge(world, graph, tag, ts=TS):
    a, b = world.ids(tag, _gid(graph))
    _w_single(world, graph, a, b, {"k": True}, ts=ts)
    gkey = world.gkey(graph)
    assert edgeprop_marker(world.native, gkey, ts, a, REL, b, "k") == ("B", "1")
    return a, b, gkey


@GRAPHS
def test_delete_edge_temporal_takes_the_marker(world, graph):
    a, b, gkey = _marked_edge(world, graph, "del")
    assert world.engine.delete_edge_temporal(a, REL, b, TS, graph=graph)
    assert edgeprop_marker(world.native, gkey, TS, a, REL, b, "k") is None


@GRAPHS
def test_purge_raw_before_takes_the_marker(world, graph):
    ts = 1_000
    a, b, gkey = _marked_edge(world, graph, "purge", ts=ts)
    world.engine.purge_raw_before(ts + 1, ts_start=ts, graph=graph, retire_bare_nodes=False)
    assert edgeprop_marker(world.native, gkey, ts, a, REL, b, "k") is None


def test_erasing_a_graph_takes_its_markers(world):
    graph = G + "erase"
    a, b, gkey = _marked_edge(world, graph, "erase")
    world.engine.erase_graph(graph)
    assert edgeprop_marker(world.native, gkey, TS, a, REL, b, "k") is None


def test_erasing_a_node_takes_the_markers_of_its_edges(world):
    a, b, gkey = _marked_edge(world, None, "erasenode")
    world.engine.delete_node(a)
    assert edgeprop_marker(world.native, gkey, TS, a, REL, b, "k") is None


# --------------------------------------------------------------------------- written before the upgrade (FR-017)

#: What 4.8.0's TemporalIndex stored for an attribute, as the Native API sets it: the value of ``%GetNext``, which is
#: an ObjectScript number for a JSON number, the text '1' or '0' for a boolean, a string's text, and the text of an
#: object reference for a list or map (each measured on 0ea6d924's TemporalIndex, the 4.8.0 body). 4.8.0 read it back
#: as a JSON number when it is a number and as a string otherwise.
LEGACY = {
    "int": (1, 1),
    "double": (0.95, 0.95),  # a $DOUBLE, as the Native API sets a Python float: a number
    "decimal": ("0.95", "0.95"),  # set as text, as %GetNext of a JSON string gives it: it stays text
    "bool_text": ("1", "1"),
    "number_0": (0, 0),
    "oref_text": ("5@%Library.DynamicArray", "5@%Library.DynamicArray"),
    "text_true": ("true", "true"),
    "text_list": ("[1,2]", "[1,2]"),
}


@GRAPHS
def test_a_value_written_before_the_upgrade_reads_as_4_8_0_read_it(world, graph):
    a, b = world.ids("legacy", _gid(graph))
    _w_single(world, graph, a, b, {"seed": 1})
    gkey = world.gkey(graph)
    for key, (raw, _) in LEGACY.items():
        world.native.set(raw, "^KG", "edgeprop", gkey, TS, a, REL, b, key)
        assert edgeprop_marker(world.native, gkey, TS, a, REL, b, key) is None
    for rid, read in READERS.items():
        got = read(world, graph, a, b)
        for key, (_, want) in LEGACY.items():
            assert same(got[key], want), (rid, key, got[key], want)


@GRAPHS
def test_a_marker_whose_text_is_not_the_stored_value_is_not_honoured(world, graph):
    """A marker counts only while the stored text is the one it was set with: a value rewritten without it (a raw
    global write) reads by its bytes."""
    a, b, gkey = _marked_edge(world, graph, "stale")
    world.native.set(2, "^KG", "edgeprop", gkey, TS, a, REL, b, "k")
    for rid, read in READERS.items():
        got = read(world, graph, a, b)["k"]
        assert same(got, 2), (rid, got)
