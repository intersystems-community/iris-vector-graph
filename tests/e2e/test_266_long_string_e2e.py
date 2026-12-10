"""Spec 266: a string of 255 bytes or more keeps its type through every writer and reader.

The typed classes tell a stored string from a stored number by ``$ASCII($ListBuild(x), 2)``, the type byte of a
one-element list. That byte is the second only while the element is short. IRIS writes an 8-bit string of 255 bytes
or more as ``$Char(0)``, a two-byte little-endian length of len+1, then the type byte, so the second byte is
(len+1) mod 256; text of two-byte characters counts bytes, so it goes long at 128 characters (measured on the
enterprise container). A long string then reads as whatever type its length happens to spell (4 and 5 are integers,
6 to 9 numbers: 259 characters an integer, 263 a $DOUBLE, 132 wide characters 9), and is read, sorted, grouped or
compared as one.

Each writer here stores a set of long strings, each on an entity of its own, beside short controls: lengths 254 to
265 (254 still short) sweep the second byte through every type code, then text of 300 characters, digits that spell an integer or a
float, text that parses as a JSON list or map, and wide (two-byte) characters. Every reader must answer each value as
the string it is. The expected answers are the values written and openCypher's comparison, ordering and equivalence
(tests/fixtures/cypher_compare.py), never IVG output.

    IVG_NS_IVG470TUS=IVG470TUS pytest tests/e2e/test_266_long_string_e2e.py
"""

from __future__ import annotations

import json
import os
import uuid
from collections import Counter
from typing import Any, Callable, Dict, List, Tuple

import pytest

from iris_vector_graph.typed_export import import_node_value, import_rel_value
from tests.e2e import ns262, scratch_vars
from tests.e2e.typed266_long import ENTITIES, LONG, VALUES
from tests.fixtures import cypher_compare as cc

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TUS")]

NS = os.environ.get("IVG_NS_IVG470TUS", "")
PORT = int(os.environ.get("IVG_PORT", "31972"))
TAG = uuid.uuid4().hex[:8]




def connect():
    import iris

    return iris.connect("localhost", PORT, NS, os.environ.get("IRIS_USERNAME", "_SYSTEM"),
                        os.environ.get("IRIS_PASSWORD", "SYS"))


def _lit(v: Any) -> str:
    """`v` as a Cypher literal."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"


# --- writers: fn(world, label, rel, entity id, value)


def n1(w, lab, rel, eid, v):
    assert w.sql.create_node(eid, labels=[lab], properties={"p": v}) is not False


def n3(w, lab, rel, eid, v):
    w.sql.bulk_create_nodes([{"id": eid, "labels": [lab], "properties": {"p": v}}])


def n16(w, lab, rel, eid, v):
    w.cy(f"CREATE (:{lab} {{id: $id, p: $v}})", {"id": eid, "v": v})


def n16lit(w, lab, rel, eid, v):
    w.cy(f"CREATE (:{lab} {{id: $id, p: {_lit(v)}}})", {"id": eid})


def n17a(w, lab, rel, eid, v):
    w.cy(f"CREATE (:{lab} {{id: $id}})", {"id": eid})
    w.cy(f"MATCH (n:{lab} {{id: $id}}) SET n.p = $v", {"id": eid, "v": v})


def _ends(w, lab, eid):
    a, b = eid, eid + "_o"
    for nid in (a, b):
        assert w.sql.create_node(nid, labels=[lab]) is not False
    return a, b


def e1(w, lab, rel, eid, v):
    a, b = _ends(w, lab, eid)
    assert w.sql.create_edge(a, rel, b, qualifiers={"p": v}) is not False


def e5(w, lab, rel, eid, v):
    w.sql.bulk_create_edges([{"source_id": eid, "predicate": rel, "target_id": eid + "_o", "qualifiers": {"p": v}}])
    w.cy(f"MATCH (n) WHERE n.id IN [$a, $b] SET n:{lab}", {"a": eid, "b": eid + "_o"})


def e9(w, lab, rel, eid, v):
    w.cy(f"CREATE (:{lab} {{id: $a}})-[:{rel} {{p: $v}}]->(:{lab} {{id: $b}})", {"a": eid, "b": eid + "_o", "v": v})


def e9lit(w, lab, rel, eid, v):
    w.cy(f"CREATE (:{lab} {{id: $a}})-[:{rel} {{p: {_lit(v)}}}]->(:{lab} {{id: $b}})", {"a": eid, "b": eid + "_o"})


def e13(w, lab, rel, eid, v):
    w.cy(f"CREATE (:{lab} {{id: $a}})-[:{rel}]->(:{lab} {{id: $b}})", {"a": eid, "b": eid + "_o"})
    w.cy(f"MATCH (:{lab} {{id: $a}})-[r:{rel}]->() SET r.p = $v", {"a": eid, "v": v})


WRITERS: Dict[str, Tuple[str, Callable]] = {
    "N1": ("node", n1),  # create_node
    "N3": ("node", n3),  # bulk_create_nodes
    "N16": ("node", n16),  # Cypher CREATE, a parameter
    "N16lit": ("node", n16lit),  # Cypher CREATE, a literal
    "N17a": ("node", n17a),  # Cypher SET n.p = $v
    "E1": ("edge", e1),  # create_edge qualifiers
    "E5": ("edge", e5),  # bulk_create_edges qualifiers
    "E9": ("edge", e9),  # Cypher CREATE, a parameter
    "E9lit": ("edge", e9lit),  # Cypher CREATE, a literal
    "E13": ("edge", e13),  # Cypher SET r.p = $v
}


class World:
    def __init__(self):
        from iris_vector_graph import IRISGraphEngine

        self.conn = connect()
        self.sql = IRISGraphEngine(self.conn, embedding_dimension=768, namespace=NS, native_cypher=False)
        # native_route_ms=0: no adaptive router, so every read the native executor can answer runs there
        self.native = IRISGraphEngine(self.conn, embedding_dimension=768, namespace=NS, native_route_ms=0,
                                      native_cypher=True)
        self.written: Dict[str, str] = {}  # writer id -> the error that stopped it, if one did

    def cy(self, query: str, params: dict, eng=None) -> List[list]:
        res = (eng or self.sql).execute_cypher(query, params, raise_on_error=True)
        return [list(r) for r in res["rows"]]


def label(wid: str) -> str:
    return f"T266LS{TAG}{wid}"


def rel(wid: str) -> str:
    return f"T266LSR{TAG}{wid}"


def ident(wid: str, eid: str) -> str:
    return f"t266ls-{TAG}-{wid}-{eid}"


@pytest.fixture(scope="module")
def world():
    w = World()
    for wid, (_store, fn) in WRITERS.items():
        try:
            for eid, cid in ENTITIES:
                fn(w, label(wid), rel(wid), ident(wid, eid), VALUES[cid])
        except Exception as e:  # noqa: BLE001 - a writer that refuses a value fails its own cells, not the module
            w.written[wid] = f"{type(e).__name__}: {e}"
    yield w
    w.conn.close()


def _written(world, wid):
    if wid in world.written:
        pytest.fail(f"writer {wid} raised: {world.written[wid]}")


def _match(wid: str) -> str:
    store = WRITERS[wid][0]
    lab = label(wid)
    if store == "node":
        return f"MATCH (x:{lab})"
    return f"MATCH (a:{lab})-[x:{rel(wid)}]->()"


def _key(wid: str) -> str:
    return "x.id" if WRITERS[wid][0] == "node" else "a.id"


def _case_of(wid: str) -> Dict[str, str]:
    return {ident(wid, eid): cid for eid, cid in ENTITIES}


def _short(v: Any) -> str:
    s = repr(v)
    return s if len(s) < 40 else f"{s[:20]}...({len(v)} chars)"


def _report(bad: List[str]) -> None:
    assert not bad, f"{len(bad)} wrong: " + "; ".join(bad[:12])


NODE_W = [w for w, (s, _) in WRITERS.items() if s == "node"]
EDGE_W = [w for w, (s, _) in WRITERS.items() if s == "edge"]
ALL_W = list(WRITERS)


# --- readers


def _one(world, wid, eid, ret, eng=None):
    store = WRITERS[wid][0]
    if store == "node":
        q = f"MATCH (x:{label(wid)} {{id: $id}}) RETURN {ret}"
    else:
        q = f"MATCH (a:{label(wid)} {{id: $id}})-[x:{rel(wid)}]->() RETURN {ret}"
    rows = world.cy(q, {"id": ident(wid, eid)}, eng)
    assert len(rows) == 1, (eid, rows)
    return rows[0][0]


@pytest.mark.parametrize("wid", ALL_W)
def test_return_reads_each_long_string_as_written(world, wid):
    _written(world, wid)
    bad = []
    for eid, cid in ENTITIES:
        got = _one(world, wid, eid, "x.p")
        if not cc.equivalent(got, VALUES[cid]) or type(got) is not type(VALUES[cid]):
            bad.append(f"{cid}: {_short(got)}")
    _report(bad)


@pytest.mark.parametrize("wid", ALL_W)
def test_the_native_executor_reads_each_long_string_as_written(world, wid):
    _written(world, wid)
    store = WRITERS[wid][0]
    bad = []
    before = getattr(world.native, "_native_answers", 0)
    for eid, cid in ENTITIES:
        if store == "node":
            q = f"MATCH (x:{label(wid)} {{node_id: $id}}) RETURN x.p"
        else:
            q = f"MATCH (a {{node_id: $id}})-[x:{rel(wid)}]->() RETURN x.p"
        rows = world.cy(q, {"id": ident(wid, eid)}, world.native)
        got = rows[0][0] if len(rows) == 1 else rows
        if not cc.equivalent(got, VALUES[cid]) or type(got) is not type(VALUES[cid]):
            bad.append(f"{cid}: {_short(got)}")
    if store == "node":
        assert getattr(world.native, "_native_answers", 0) == before + len(ENTITIES), "the reads ran on the native executor"
    _report(bad)


@pytest.mark.parametrize("wid", ALL_W)
def test_properties_reads_each_long_string_as_written(world, wid):
    _written(world, wid)
    bad = []
    for eid, cid in ENTITIES:
        props = _one(world, wid, eid, "properties(x)")
        got = props.get("p") if isinstance(props, dict) else props
        if not cc.equivalent(got, VALUES[cid]) or type(got) is not type(VALUES[cid]):
            bad.append(f"{cid}: {_short(got)}")
    _report(bad)


@pytest.mark.parametrize("wid", ALL_W)
def test_an_equality_with_the_string_finds_exactly_its_entities(world, wid):
    _written(world, wid)
    case_of = _case_of(wid)
    bad = []
    for cid, v in LONG:
        rows = world.cy(f"{_match(wid)} WHERE x.p = $v RETURN {_key(wid)}", {"v": v})
        got = sorted(case_of.get(r[0], r[0]) for r in rows)
        want = sorted(c for _e, c in ENTITIES if cc.equals(VALUES[c], v) is True)
        if got != want:
            bad.append(f"{cid}: {got}")
    _report(bad)


@pytest.mark.parametrize("wid", NODE_W)
def test_an_inline_map_with_the_string_finds_exactly_its_nodes(world, wid):
    _written(world, wid)
    case_of = _case_of(wid)
    bad = []
    for cid, v in LONG:
        rows = world.cy(f"MATCH (x:{label(wid)} {{p: $v}}) RETURN x.id", {"v": v})
        got = sorted(case_of.get(r[0], r[0]) for r in rows)
        want = sorted(c for _e, c in ENTITIES if cc.equals(VALUES[c], v) is True)
        if got != want:
            bad.append(f"{cid}: {got}")
    _report(bad)


@pytest.mark.parametrize("op", ["<", ">="])
@pytest.mark.parametrize("wid", ALL_W)
def test_a_string_comparison_selects_by_code_point(world, wid, op):
    _written(world, wid)
    case_of = _case_of(wid)
    bad = []
    for probe in ("b", "c", "1", "Ā"):
        rows = world.cy(f"{_match(wid)} WHERE x.p {op} $v RETURN {_key(wid)}", {"v": probe})
        got = sorted(case_of.get(r[0], r[0]) for r in rows)
        want = sorted(c for _e, c in ENTITIES if cc.compare(op, VALUES[c], probe) is True)
        if got != want:
            bad.append(f"x.p {op} {probe!r}: extra {sorted(set(got) - set(want))}, missing {sorted(set(want) - set(got))}")
    _report(bad)


@pytest.mark.parametrize("direction", ["", " DESC"])
@pytest.mark.parametrize("wid", ALL_W)
def test_order_by_sorts_long_strings_among_the_strings(world, wid, direction):
    _written(world, wid)
    case_of = _case_of(wid)
    rows = world.cy(f"{_match(wid)} RETURN {_key(wid)} ORDER BY x.p{direction}", {})
    got = [case_of.get(r[0], r[0]) for r in rows]
    keys = [cc.order_key(VALUES[c]) for c in got if c in VALUES]
    want = sorted(keys, reverse=bool(direction))
    assert sorted(got) == sorted(c for _e, c in ENTITIES), got
    at = next((k for k, (a, b) in enumerate(zip(keys, want)) if a != b), None)
    assert at is None, f"the order leaves openCypher's at {at}: {got[max(at - 1, 0):at + 3]}; order {got}"


@pytest.mark.parametrize("wid", ALL_W)
def test_group_by_keeps_each_long_string_its_own_group(world, wid):
    _written(world, wid)
    rows = world.cy(f"{_match(wid)} RETURN x.p AS v, count(*) AS c", {})
    got = sorted((json.dumps(v, sort_keys=True), type(v).__name__, c) for v, c in rows)
    counts = Counter(cid for _e, cid in ENTITIES)
    want = sorted((json.dumps(VALUES[cid], sort_keys=True), type(VALUES[cid]).__name__, n) for cid, n in counts.items())
    assert got == want, [g for g in got if g not in want][:6]


@pytest.mark.parametrize("wid", ALL_W)
def test_distinct_answers_each_long_string_once(world, wid):
    _written(world, wid)
    rows = world.cy(f"{_match(wid)} RETURN DISTINCT x.p", {})
    got = Counter(json.dumps(r[0], sort_keys=True) + type(r[0]).__name__ for r in rows)
    want = Counter(json.dumps(v, sort_keys=True) + type(v).__name__ for v in VALUES.values())
    assert got == want, (sorted((got - want).keys())[:6], sorted((want - got).keys())[:6])


@pytest.fixture(scope="module")
def exported(world, tmp_path_factory):
    path = tmp_path_factory.mktemp("t266ls") / "export.ndjson"
    world.sql.export_graph_ndjson(str(path))
    prefix = f"t266ls-{TAG}-"
    mine = []
    for line in path.read_text(encoding="utf-8").splitlines():
        obj = json.loads(line, parse_constant=lambda c: pytest.fail(f"bare {c} in an exported line"))
        ident_ = obj.get("id") or obj.get("source") or ""
        if str(ident_).startswith(prefix):
            mine.append(obj)
    out = path.with_name("mine.ndjson")
    out.write_text("".join(json.dumps(o) + "\n" for o in mine), encoding="utf-8")
    return mine, out


def _exported_p(obj: dict) -> Any:
    props = obj.get("properties") if obj.get("kind") == "node" else obj.get("qualifiers")
    return (props or {}).get("p", "<absent>")


def test_export_writes_each_long_string_as_the_string(world, exported):
    mine, _ = exported
    by_id = {}
    for obj in mine:
        if obj.get("kind") == "node":
            by_id[("node", obj.get("id"))] = obj
        elif obj.get("kind") == "edge":
            by_id[("edge", obj.get("source"))] = obj
    bad = []
    for wid, (store, _) in WRITERS.items():
        if wid in world.written:
            continue
        for eid, cid in ENTITIES:
            obj = by_id.get((store, ident(wid, eid)))
            if obj is None:
                bad.append(f"{wid}/{cid}: no line")
                continue
            raw = _exported_p(obj)
            got = (import_node_value if store == "node" else import_rel_value)(raw)
            if not cc.equivalent(got, VALUES[cid]) or type(got) is not type(VALUES[cid]):
                bad.append(f"{wid}/{cid}: {_short(raw)}")
    _report(bad)


def test_an_import_of_the_export_reads_each_long_string_back(world, exported):
    _mine, path = exported
    graph = f"g266ls{TAG}"
    world.sql.import_graph_ndjson(str(path), graph=graph)
    bad = []
    for wid, (store, _) in WRITERS.items():
        if wid in world.written:
            continue
        for eid, cid in ENTITIES:
            if store == "node":
                q = f"USE GRAPH '{graph}' MATCH (x {{id: $id}}) RETURN x.p"
            else:
                q = f"USE GRAPH '{graph}' MATCH (a {{id: $id}})-[x:{rel(wid)}]->() RETURN x.p"
            rows = world.cy(q, {"id": ident(wid, eid)})
            got = rows[0][0] if len(rows) == 1 else rows
            if not cc.equivalent(got, VALUES[cid]) or type(got) is not type(VALUES[cid]):
                bad.append(f"{wid}/{cid}: {_short(got)}")
    _report(bad)
