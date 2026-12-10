"""Spec 266 T062, live: NDJSON exports and snapshots carry each value's kind (contracts/python-api.md, "Exports and
snapshots"; data-model.md "Lifecycle").

4.8.0's side is the released wheel's (tests/e2e/helpers/legacy_480.py): it sets a namespace up, the value fixture is
written by 4.8.0's own ``create_node`` and ``create_edge`` (tests/e2e/helpers/typed_upgrade.py), 4.8.0 reads every
value, writes ``export_graph_ndjson`` and ``save_snapshot``, restores that archive itself and reads and exports again
(a restore writes each value as the archive holds it, so the oracle for a restore is 4.8.0's own restore). Then:

* the namespace upgraded in place, 4.9.0's ``export_graph_ndjson`` of that 4.8.0-era data writes every value as 4.8.0's
  did;
* 4.8.0's NDJSON file imported into a 4.9.0 namespace reads as 4.8.0 read it;
* 4.8.0's archive restored into a 4.9.0 namespace reads as 4.8.0 read it after its own restore, and leaves no
  marker;
* values 4.9.0 wrote (each case, on a node and a relationship) survive 4.9.0's NDJSON export into an empty namespace
  and 4.9.0's snapshot restore: every value reads as before, and by hand from tests/fixtures/typed_values.py: the
  node strings ``'true'`` and ``'[1, 2]'`` stay strings, the relationship string ``'1'`` stays a string, the
  relationship NaN stays a float NaN. A value whose kind 4.8.0 would read otherwise is written
  ``{"$ivg_type": kind, "value": ...}``, and a map whose keys are exactly ``$ivg_type`` and ``value`` is always wrapped
  so it reads back as that map;

Namespaces: IVG_NS_IVG470U5L (a name only: made, upgraded and emptied here, dropped at the end) and IVG_NS_IVG470U5
(the shared 4.9.0 one, for the import into a named graph).
"""

from __future__ import annotations

import json
import math
import os

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us5 as u5
from tests.e2e.helpers import legacy_480
from tests.e2e.helpers import typed_upgrade as tu

pytestmark = [pytest.mark.e2e, ns262.requires_container,
              scratch_vars.requires("IVG_NS_IVG470U5L", "IVG_NS_IVG470U5")]

NS = os.environ.get("IVG_NS_IVG470U5L", "")
P8 = "u5x8"
P9 = "u5x9"
G = "g266u5x"
#: the user map that looks like a wrapper (contracts/python-api.md)
LOOKALIKE = {"$ivg_type": "integer", "value": "7"}

_EXPORT_480 = legacy_480._CONNECT + """
eng = IRISGraphEngine(conn, embedding_dimension=payload["dim"])
if payload.get("restore"):
    eng.restore_snapshot(payload["zip"])
    eng.export_graph_ndjson(payload["ndjson"])
else:
    eng.export_graph_ndjson(payload["ndjson"])
    eng.save_snapshot(payload["zip"])
conn.close()
print(json.dumps({"ok": True}))
"""


def _engine(conn):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=tu.DIM, namespace=NS, native_cypher=False)


def _same_reads(got, want):
    wrong = {(store, case): (got[store].get(case), want[store][case]) for store in want for case in want[store]
             if not ("rows" in got[store].get(case, {}) and "rows" in want[store][case]
                     and tu.same_as_480(store, case, got[store][case]["rows"], want[store][case]["rows"]))}
    assert not wrong, wrong


def _value(read, store, case):
    rows = read[store][case]["rows"]
    assert len(rows) == 1, (store, case, rows)
    return rows[0][0]


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    d = tmp_path_factory.mktemp("u5x")
    paths = {k: str(d / v) for k, v in (("ndjson480", "v480.ndjson"), ("zip480", "v480.zip"),
                                         ("ndjson480_restored", "v480-restored.ndjson"),
                                         ("ndjson490_old", "v490-old.ndjson"), ("ndjson490", "v490.ndjson"),
                                         ("zip490", "v490.zip"))}
    ns262.recreate(NS)
    try:
        legacy_480.initialize_schema(NS, dim=tu.DIM)
        tu.write_values("v4.8.0", NS, P8)
        before480 = tu.read_480(NS, P8)
        legacy_480._run(_EXPORT_480, {"ns": NS, "port": legacy_480.PORT, "dim": tu.DIM,
                                      "ndjson": paths["ndjson480"], "zip": paths["zip480"]})
        legacy_480._run(_EXPORT_480, {"ns": NS, "port": legacy_480.PORT, "dim": tu.DIM, "restore": True,
                                      "ndjson": paths["ndjson480_restored"], "zip": paths["zip480"]})
        restored480 = tu.read_480(NS, P8)
        conn = ns262.connect(NS)
        try:
            engine = _engine(conn)
            engine.initialize_schema()
            engine.export_graph_ndjson(paths["ndjson490_old"])
            yield {"paths": paths, "before480": before480, "restored480": restored480, "conn": conn,
                   "engine": engine}
        finally:
            conn.close()
    finally:
        make_scratch_namespace.drop(NS)


def test_4_9_0_exports_4_8_0_era_data_value_for_value_as_4_8_0_did(files):
    with open(files["paths"]["ndjson480_restored"], "rb") as a, open(files["paths"]["ndjson490_old"], "rb") as b:
        want, got = _by_entity(a.read()), _by_entity(b.read())
    # each line's JSON value for value, kinds and all (no wrapper, the same spellings); the order of the lines and of a
    # line's properties is the order the rows come back in, which the query plan chooses
    assert got.keys() == want.keys()
    wrong = {k: (got[k], want[k]) for k in want if not tu.same(got[k], want[k])}
    assert not wrong, list(wrong.items())[:5]


def _by_entity(data: bytes) -> dict:
    lines = [json.loads(ln) for ln in data.splitlines() if ln.strip()]
    return {(ln["kind"], ln.get("id") or (ln.get("source"), ln.get("predicate"), ln.get("target"))): ln
            for ln in lines}


def test_a_4_8_0_file_imported_into_4_9_0_reads_as_4_8_0_read_it(files):
    conn = u5.connect()
    try:
        u5.wipe(conn, P8)
        eng = u5.engine(conn)
        eng.import_graph_ndjson(files["paths"]["ndjson480"], graph=G)
        got = tu.read_490(_InGraph(eng, G), P8)
        _same_reads(got, files["before480"])
    finally:
        u5.wipe(conn, P8)
        conn.close()


class _InGraph:
    """An engine whose Cypher runs in one named graph (``USE GRAPH``), for typed_upgrade.read_490."""

    def __init__(self, engine, graph):
        self._e, self._g, self.conn = engine, graph, engine.conn

    def execute_cypher(self, q, params=None, **kw):
        return self._e.execute_cypher(f"USE GRAPH '{self._g}' " + q, params, **kw)


def test_a_4_8_0_archive_restores_into_4_9_0_as_4_8_0_read_it_with_no_marker(files):
    eng = files["engine"]
    eng.restore_snapshot(files["paths"]["zip480"])
    _same_reads(tu.read_490(eng, P8), files["restored480"])
    assert sum(eng.status().typed_storage["markers"].values()) == 0


#: the relationship cases 4.9.0's create_edge refuses, written by a Cypher SET instead
_CYPHER_NON_FINITE = {"float_nan": "0.0 / 0.0", "float_inf": "1.0 / 0.0", "float_ninf": "-1.0 / 0.0"}


@pytest.fixture(scope="module")
def written490(files):
    """Each case written by 4.9.0 into the emptied namespace, read, exported and archived; then a typed revision."""
    eng = files["engine"]
    eng.erase_all()
    values = dict(tu.cases(), lookalike=LOOKALIKE)
    refused = []
    for case, v in values.items():
        eng.create_node(tu.node_id(P9, case), labels=[tu.LABEL], properties={"p": v})
        a, b = tu.rel_ids(P9, case)
        eng.create_node(a, labels=[tu.LABEL])
        eng.create_node(b, labels=[tu.LABEL])
        if case in _CYPHER_NON_FINITE:  # create_edge refuses a NaN or an infinity (R9, as 4.8.0); Cypher stores it
            eng.create_edge(a, tu.REL, b)
            eng.execute_cypher(f"MATCH (x {{node_id: $a}})-[r:{tu.REL}]->() SET r.p = {_CYPHER_NON_FINITE[case]}",
                               {"a": a}, raise_on_error=True)
            continue
        try:
            eng.create_edge(a, tu.REL, b, qualifiers={"p": v})
        except ValueError as exc:  # the qualifiers are JSON, which cannot spell NaN inside a list
            assert "NaN" in str(exc), exc
            refused.append(case)
    assert refused == ["list_nan"], refused
    before = tu.read_490(eng, P9, values)
    eng.export_graph_ndjson(files["paths"]["ndjson490"])
    eng.save_snapshot(files["paths"]["zip490"])
    return {"values": values, "before": before}


def _pins(read):
    assert _value(read, "node", "str_true") == "true"
    assert _value(read, "node", "str_list") == "[1, 2]"
    assert _value(read, "node", "bool_true") is True
    assert _value(read, "node", "lookalike") == LOOKALIKE
    rel_1 = _value(read, "rel", "str_1")
    assert (type(rel_1), rel_1) == (str, "1")
    nan = _value(read, "rel", "float_nan")
    assert isinstance(nan, float) and math.isnan(nan), nan


def test_the_4_9_0_file_wraps_what_4_8_0_would_read_otherwise(files, written490):
    lines = [json.loads(ln) for ln in open(files["paths"]["ndjson490"], encoding="utf-8") if ln.strip()]
    node = {ln["id"]: ln["properties"] for ln in lines if ln.get("kind") == "node"}
    rel = {ln["source"]: ln.get("qualifiers") for ln in lines if ln.get("kind") == "edge"}
    assert node[tu.node_id(P9, "str_true")]["p"] == {"$ivg_type": "string", "value": "true"}
    assert node[tu.node_id(P9, "int_1")]["p"] == 1
    assert node[tu.node_id(P9, "lookalike")]["p"] == {"$ivg_type": "map", "value": LOOKALIKE}
    assert rel[tu.rel_ids(P9, "str_1")[0]]["p"] == {"$ivg_type": "string", "value": "1"}
    assert rel[tu.rel_ids(P9, "float_nan")[0]]["p"] == {"$ivg_type": "float", "value": "NaN"}
    assert rel[tu.rel_ids(P9, "int_1")[0]]["p"] == 1


def test_a_4_9_0_file_imported_into_an_empty_namespace_reads_as_before(files, written490):
    eng = files["engine"]
    eng.erase_all()
    eng.import_graph_ndjson(files["paths"]["ndjson490"])
    got = tu.read_490(eng, P9, written490["values"])
    _same_reads(got, written490["before"])
    _pins(got)


def _strict(line):
    def refuse(c):
        raise ValueError(f"not JSON: {c}")

    return json.loads(line, parse_constant=refuse)


def test_every_line_of_the_4_9_0_file_is_json_and_nan_in_a_list_round_trips(files, written490):
    """Census item 19: JSON has no NaN, so a node list holding NaN is wrapped with its JSON text as a string
    (data-model.md), every line parses as strict JSON, and the import gives back [1.0, NaN] and a relationship's NaN,
    infinity and minus infinity (the values tests/fixtures/typed_values.py writes, by hand)."""
    lines = [_strict(ln) for ln in open(files["paths"]["ndjson490"], encoding="utf-8") if ln.strip()]
    node = {ln["id"]: ln["properties"] for ln in lines if ln.get("kind") == "node"}
    assert node[tu.node_id(P9, "list_nan")]["p"] == {"$ivg_type": "list", "value": "[1.0, NaN]"}
    eng = files["engine"]
    eng.erase_all()
    eng.import_graph_ndjson(files["paths"]["ndjson490"])
    got = tu.read_490(eng, P9, written490["values"])
    lst = _value(got, "node", "list_nan")
    assert isinstance(lst, list) and len(lst) == 2 and lst[0] == 1.0 and math.isnan(lst[1]), lst
    nan, inf, ninf = (_value(got, "rel", c) for c in ("float_nan", "float_inf", "float_ninf"))
    assert isinstance(nan, float) and math.isnan(nan), nan
    assert (inf, ninf) == (math.inf, -math.inf)


def test_a_4_9_0_archive_restores_every_kind_and_its_markers(files, written490):
    eng = files["engine"]
    eng.erase_all()
    assert sum(eng.status().typed_storage["markers"].values()) == 0
    eng.restore_snapshot(files["paths"]["zip490"])
    got = tu.read_490(eng, P9, written490["values"])
    _same_reads(got, written490["before"])
    _pins(got)
    assert sum(eng.status().typed_storage["markers"].values()) > 0
