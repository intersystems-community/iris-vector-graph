"""Spec 266 US4, SC-007: a node float the ledger applies is its FloatText with marker F (data-model.md), and a float a
writer stores directly stays a ``$DOUBLE``.

FloatText is the text 4.8.0's own ledger writes for a float (Python's ``repr``: ``0.5``, ``-0.0``, ``1e+300``, ``nan``,
``inf``). So the released 4.8.0 wheel's verify, run as a client in a child interpreter (tests/e2e/helpers/legacy_480.py),
reads the stored text as its record's and finds no unrecorded write, on either driver. 4.9.0's readers take the marker
F: the value reads, sorts, compares and adds as the same float a direct write stores natively. The expected answers
are the committed values, written out here.

    IVG_NS_IVG470U4=IVG470U4 IVG_VENV480=... pytest tests/e2e/test_266_us4_float_e2e.py
"""

from __future__ import annotations

import json
import math

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4
from tests.e2e.helpers import legacy_480

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

P = "v266u4f_"
LABEL = "T266F"
FLOATS = [0.5, 0.95, -0.0, 1e300, 1.5e-07, 100.0, math.nan, math.inf, -math.inf]
IDS = [repr(v) for v in FLOATS]

_VERIFY_480 = """
import iris
from iris_vector_graph import IRISGraphEngine
conn = iris.connect("localhost", payload["port"], payload["ns"], "_SYSTEM", "SYS")
rep = IRISGraphEngine(conn, embedding_dimension=768).ledger.verify()
conn.close()
print(json.dumps({"ok": bool(rep.ok), "report": str(rep)[:4000]}))
"""


@pytest.fixture(scope="module")
def world():
    w = u4.World(P)
    yield w
    w.close()


@pytest.fixture()
def w(world):
    world.reset()
    yield world


def _stored(w, n, key="k"):
    rows = w.sql('SELECT val FROM Graph_KG.rdf_props WHERE s = ? AND "key" = ?', [n, key])
    assert len(rows) == 1, rows
    return rows[0][0]


def _same(got, want):
    if math.isnan(want):
        return isinstance(got, float) and math.isnan(got)
    return isinstance(got, float) and got == want and math.copysign(1.0, got) == math.copysign(1.0, want)


@pytest.mark.parametrize("route", ["create_node", "set_property"])
@pytest.mark.parametrize("value", FLOATS, ids=IDS)
def test_a_ledger_applied_float_is_its_float_text_with_marker_f(w, value, route):
    n = P + "a"
    if route == "create_node":
        w.commit(lambda c: c.create_node(n, [LABEL], {"k": value}))
    else:
        w.commit(lambda c: c.create_node(n, [LABEL], {"k": "x"}))
        w.commit(lambda c: c.set_property(n, "k", value))
    assert _stored(w, n) == repr(value)
    assert w.node_marker(n, "k") == "F"
    found, kind, got = w.node_read(n, "k")
    assert found and kind == "float" and _same(got, value), (kind, got)


@pytest.mark.parametrize("value", FLOATS, ids=IDS)
def test_a_ledger_float_reads_back_through_get_t_and_node_value_as_a_float(w, value):
    n = P + "b"
    w.commit(lambda c: c.create_node(n, [LABEL], {"k": value}))
    got = json.loads(str(w.native.classMethodValue("Graph.KG.Cypher.TypedProps", "GetTJson", "", n, "k")))
    assert (got["found"], got["kind"], got["val"]) == (True, "F", repr(value))
    nv = json.loads(str(w.native.classMethodValue("Graph.KG.TypedLedgerApply", "NodeValueJson", "Graph_KG", n, "k")))
    assert nv == {"kind": "float", "text": repr(value)}


def test_committing_the_same_float_again_writes_no_record(w):
    n = P + "c"
    first = w.commit(lambda c: c.create_node(n, [LABEL], {"k": 0.5}))
    again = w.commit(lambda c: c.set_property(n, "k", 0.5))
    # (kind, value) is unchanged: no write and no revision, the head stays the first commit's
    assert again.revision.revision_id == first.revision.revision_id, again
    assert w.node_marker(n, "k") == "F" and _stored(w, n) == "0.5"


@pytest.fixture()
def ledger_and_direct(w):
    """Four nodes: 0.5 and 0.25 through the ledger (FloatText, marker F), 0.5 and 0.75 written directly ($DOUBLE)."""
    lg, ld, lo, dh = P + "l5", P + "d5", P + "l25", P + "d75"
    w.commit(lambda c: (c.create_node(lg, [LABEL], {"k": 0.5}), c.create_node(lo, [LABEL], {"k": 0.25})))
    w.engine.create_node(ld, labels=[LABEL], properties={"k": 0.5})
    w.engine.create_node(dh, labels=[LABEL], properties={"k": 0.75})
    # the direct write is a $DOUBLE (5.4.0 reads it 0.5, 5.4.1 and later '.5'), never the text '0.5', and unmarked
    assert w.node_marker(ld, "k") is None and _stored(w, ld) != "0.5"
    return w, {"l5": lg, "d5": ld, "l25": lo, "d75": dh}


@pytest.fixture()
def typed_reads(monkeypatch):
    from iris_vector_graph.cypher import translator

    monkeypatch.setattr(translator, "TYPED_READS", True)


def _ids(w, cypher):
    res = w.engine.execute_cypher(cypher)
    assert not getattr(res, "error", None), res.error
    return [r[0] for r in res.rows]


def test_a_ledger_float_sorts_with_the_same_key_as_a_direct_one(ledger_and_direct):
    w, n = ledger_and_direct
    keys = {k: w.sql('SELECT Graph_KG.CY_SORT_ID(%ID) FROM Graph_KG.rdf_props WHERE s = ? AND "key" = ?',
                     [v, "k"])[0][0] for k, v in n.items()}
    assert keys["l5"] == keys["d5"]
    assert keys["l25"] < keys["l5"] < keys["d75"]


def test_order_by_puts_a_ledger_float_beside_the_direct_one(ledger_and_direct, typed_reads):
    w, n = ledger_and_direct
    got = _ids(w, f"MATCH (x:{LABEL}) RETURN x.node_id ORDER BY x.k, x.node_id")
    assert got == [n["l25"], n["d5"], n["l5"], n["d75"]]


@pytest.mark.xfail(strict=True, reason="spec 266 US3: a typed filter reads the marker (CY_JCMP_T over CY_TYPED_T); this "
                   "branch's WHERE compares the stored text, so FloatText '0.5' is no number to it")
def test_equality_matches_a_ledger_float_and_a_direct_one(ledger_and_direct, typed_reads):
    w, n = ledger_and_direct
    assert _ids(w, f"MATCH (x:{LABEL}) WHERE x.k = 0.5 RETURN x.node_id ORDER BY x.node_id") == sorted(
        [n["d5"], n["l5"]])


@pytest.mark.xfail(strict=True, reason="spec 266 US3: a typed filter reads the marker (CY_JCMP_T over CY_TYPED_T); this "
                   "branch's WHERE compares the stored text, so FloatText '0.5' is no number to it")
def test_less_than_takes_a_ledger_float_by_value(ledger_and_direct, typed_reads):
    w, n = ledger_and_direct
    assert _ids(w, f"MATCH (x:{LABEL}) WHERE x.k < 0.6 RETURN x.node_id ORDER BY x.node_id") == sorted(
        [n["d5"], n["l5"], n["l25"]])


def test_addition_adds_a_ledger_float_as_a_number(ledger_and_direct, typed_reads):
    w, n = ledger_and_direct
    res = w.engine.execute_cypher(
        f"MATCH (x:{LABEL}) WHERE x.node_id IN ['{n['l5']}', '{n['d5']}'] RETURN x.node_id, x.k + 1 ORDER BY x.node_id")
    assert not getattr(res, "error", None), res.error
    assert [r[1] for r in res.rows] == [1.5, 1.5] and all(isinstance(r[1], float) for r in res.rows)


def test_return_reads_a_ledger_float_as_a_float(ledger_and_direct, typed_reads):
    w, n = ledger_and_direct
    res = w.engine.execute_cypher(f"MATCH (x {{node_id: '{n['l5']}'}}) RETURN x.k, properties(x)")
    assert not getattr(res, "error", None), res.error
    (k, props), = res.rows
    assert (k, type(k)) == (0.5, float)
    props = json.loads(props) if isinstance(props, str) else props
    assert props == {"k": 0.5} and isinstance(props["k"], float)


@pytest.fixture()
def committed_floats(w):
    """Every float through the ledger, on nodes and as a later set_property: the chain both verifies must accept."""
    nodes = {repr(v): P + "v" + str(i) for i, v in enumerate(FLOATS)}
    w.commit(lambda c: [c.create_node(n, [LABEL], {"k": v}) for v, n in zip(FLOATS, nodes.values())])
    w.commit(lambda c: [c.set_property(n, "k2", v) for v, n in zip(FLOATS, nodes.values())])
    return w


def test_4_9_0_verifies_ledger_floats(committed_floats):
    report = committed_floats.ledger.verify()
    assert report.ok, report


def test_4_8_0_verifies_ledger_floats(committed_floats):
    got = legacy_480._run(_VERIFY_480, {"ns": u4.NS, "port": legacy_480.PORT})
    assert got["ok"], got["report"]
