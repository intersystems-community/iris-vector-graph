"""Spec 266 T055b, live: ``ledger.enable()`` on a namespace holding typed values records each value's kind in the
genesis revision (``Graph.KG.TypedLedgerGenesis.Capture``), and an adoption keeps it (``TypedLedgerGenesis.Adopt``).

The namespace's values are written the way 4.9.0 writes them: through a typed ledger commit (each kind, on a node and
on a relationship, then the ledger purged so the next ``enable()`` is a genesis) and by the direct writers (a node
float stored as a ``$DOUBLE``, relationship leaves of US2's writers). The genesis then records, for each value, the
text and kind data-model.md gives its stored bytes and marker, which are the ones the test committed: a reconstruct
and an as-of read of the genesis revision answer the string "2" as the string "2" and the integer 2 as the integer.
Both releases verify the history: 4.9.0, and the released 4.8.0 wheel in a child interpreter
(tests/e2e/helpers/legacy_480.py).

    IVG_NS_IVG470U4=IVG470U4 IVG_VENV480=... pytest tests/e2e/test_266_us4_genesis_e2e.py
"""

from __future__ import annotations

import pytest

from iris_vector_graph.ledger.record_types import kind_of, value_of
from iris_vector_graph.typed_kinds import _kind_of
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us4 as u4
from tests.e2e.helpers import legacy_480
from tests.fixtures.typed_values import CASES

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

P = "v266u4g_"
LABEL = "T266G"
REL = "T266GR"
A, B, D = P + "a", P + "b", P + "d"
#: every kind the fixture holds that a property can have (null removes one; JSON has no NaN inside a list)
VALUES = {c.id: c.value for c in CASES if c.id not in ("null", "list_nan")}
#: what the direct writers store: a node float is a $DOUBLE (data-model.md), a relationship leaf US2's native JSON
DIRECT_NODE = {"f": 0.5, "i": 7, "s": "plain"}
DIRECT_REL = {"w": "2", "x": 0.5, "t": True, "n": 3}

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


def _purge(w):
    w.native.classMethodValue("Graph.KG.Ledger", "PurgeAll")
    w.ledger._refresh_guard()


@pytest.fixture()
def genesis(world):
    """A typed store, a ledger that was never enabled, then ``enable()``: the genesis revision."""
    w = world
    w.reset()
    w.commit(lambda c: (c.create_node(A, [LABEL], dict(VALUES)), c.create_node(B, [LABEL]),
                        c.create_relationship(A, REL, B, dict(VALUES))))
    _purge(w)
    w.engine.create_node(D, labels=[LABEL], properties=dict(DIRECT_NODE))
    assert w.engine.create_edge(D, REL, A, qualifiers=dict(DIRECT_REL))
    info = w.ledger.enable()
    assert w.ledger.meta()["head_seq"] == 1, "enable() wrote no genesis"
    yield w, info
    _purge(w)


def _records(w, info):
    return [r for r in w.ledger.get_revision(info.revision_id).records if r.op in ("set_prop", "set_qual")]


def _of(records, entity, attr):
    (rec,) = [r for r in records if r.entity_id == entity and r.attr == attr]
    return rec


def _stmt(state, s, p, o):
    (st,) = [st for st in state.statements.values() if (st.s, st.p, st.o) == (s, p, o)]
    return st


@pytest.mark.parametrize("case_id", sorted(VALUES))
def test_the_genesis_records_each_node_value_with_its_kind(genesis, case_id):
    w, info = genesis
    value = VALUES[case_id]
    rec = _of(_records(w, info), A, case_id)
    assert rec.flags == ["genesis", "pt=null", f"nt={_kind_of(value)}", "rv=2"], rec.flags
    assert rec.new == u4.text_of(value)


@pytest.mark.parametrize("case_id", sorted(VALUES))
def test_the_genesis_records_each_qualifier_with_its_kind(genesis, case_id):
    w, info = genesis
    value = VALUES[case_id]
    stmt = {r.entity_id for r in w.ledger.get_revision(info.revision_id).records
            if r.op == "create_rel" and f'"s":"{A}"' in (r.new or "")}
    (sid,) = stmt
    rec = _of(_records(w, info), sid, case_id)
    assert rec.flags == ["genesis", "pt=null", f"nt={_kind_of(value)}", "rv=2"], rec.flags
    assert rec.new == u4.text_of(value)


def test_the_genesis_records_what_the_direct_writers_stored_with_its_kind(genesis):
    w, info = genesis
    recs = _records(w, info)
    for key, value in DIRECT_NODE.items():
        rec = _of(recs, D, key)
        assert (rec.new_kind, rec.new) == (_kind_of(value), u4.text_of(value)), key
    (sid,) = {r.entity_id for r in w.ledger.get_revision(info.revision_id).records
              if r.op == "create_rel" and f'"s":"{D}"' in (r.new or "")}
    for key, value in DIRECT_REL.items():
        rec = _of(recs, sid, key)
        assert (rec.new_kind, rec.new) == (_kind_of(value), u4.text_of(value)), key


def test_a_reconstruct_of_the_genesis_answers_each_value_with_its_kind(genesis):
    w, info = genesis
    state = w.ledger.reconstruct(info.revision_id)
    props = state.nodes[A].props
    quals = _stmt(state, A, REL, B).quals
    for case_id, value in VALUES.items():
        for where, got in (("node", props[case_id]), ("rel", quals[case_id])):
            v = value_of(str(got), kind_of(got))
            assert u4.same(kind_of(got), v, value), f"{where} {case_id}: {kind_of(got)} {got!r}, committed {value!r}"
    assert (kind_of(props["str_1"]), str(props["str_1"])) == ("string", "1")
    assert (kind_of(_stmt(state, D, REL, A).quals["w"]), str(_stmt(state, D, REL, A).quals["w"])) == ("string", "2")


@pytest.mark.parametrize("value", [
    "2", 2, pytest.param("true", marks=pytest.mark.xfail(strict=True, reason=u4.WHY["L-asof-decode"])), True, 0.5,
], ids=["str 2", "int 2", "str true", "true", "0.5"])
def test_an_as_of_read_of_the_genesis_answers_the_value_with_its_kind(world, value):
    w = world
    w.reset()
    n = P + "asof"
    w.commit(lambda c: c.create_node(n, [LABEL], {"k": value}))
    _purge(w)
    genesis = w.ledger.enable()
    w.commit(lambda c: c.set_property(n, "k", "later"))
    try:
        res = w.engine.execute_cypher(f"MATCH (x {{node_id: '{n}'}}) RETURN x.k", as_of=genesis.revision_id)
        rows = res["rows"] if isinstance(res, dict) else res.rows
        assert len(rows) == 1, rows
        got = rows[0][0]
        assert u4.same(_kind_of(got), got, value), f"as of the genesis {n}.k is {got!r}, committed {value!r}"
    finally:
        _purge(w)


def test_4_9_0_verifies_a_typed_genesis(genesis):
    w, _ = genesis
    report = w.ledger.verify()
    assert report.ok, report


#: What 4.8.0's verify cannot compare, with the reason, for a typed commit as much as for a typed genesis.
_NOT_480 = {
    "rel_nonfinite": "4.8.0's verify compares a relationship leaf's text: 4.9.0 stores a float NaN or infinity as the "
                     "JSON string NAN, INF or -INF (marker F) and records its FloatText nan, inf or -inf",
    "nul": "4.8.0 reads a record's NUL text ($Char(0), which SQL answers as '') as the empty string; 4.9.0 reads it "
           "by the record's kind (MutationRecord.from_row, L-nul), and the state root hashes the NUL",
    "direct_double": "a node float a 4.9.0 writer stores is a $DOUBLE, which the 5.4.2 driver of the 4.8.0 child reads "
                     "as IRIS's text .5; the genesis records its FloatText 0.5. 4.8.0's own genesis records .5, which "
                     "the 5.4.0 driver reads as 0.5",
}
_NONFINITE = ("float_nan", "float_inf", "float_ninf")
_SETS = {
    "readable": ({k: v for k, v in VALUES.items() if k != "str_nul"},
                 {k: v for k, v in VALUES.items() if k != "str_nul" and k not in _NONFINITE}, None),
    "rel_nonfinite": ({}, {k: VALUES[k] for k in _NONFINITE}, None),
    "nul": ({"k": "\x00"}, {"k": "\x00"}, None),
    "direct_double": ({}, {}, {"f": 0.5}),
}


#: each set through a genesis, and through a typed commit too, but for a direct write, which no commit makes (a ledger
#: commit stores a node float as its FloatText, never a $DOUBLE)
_ROUTES = [(which, route) for which in sorted(_SETS) for route in ("genesis", "commit")
           if not (route == "commit" and _SETS[which][2])]


@pytest.mark.parametrize("which, route", _ROUTES, ids=[f"{w}-{r}" for w, r in _ROUTES])
def test_4_8_0_verifies_what_it_can_compare(world, which, route, request):
    node_props, rel_quals, direct = _SETS[which]
    if which in _NOT_480:
        request.node.add_marker(pytest.mark.xfail(strict=True, reason=_NOT_480[which]))
    w = world
    w.reset()
    n, m = P + "v", P + "w"
    w.commit(lambda c: (c.create_node(n, [LABEL], dict(node_props)), c.create_node(m, [LABEL]),
                        c.create_relationship(n, REL, m, dict(rel_quals))))
    try:
        if route == "genesis":
            _purge(w)
            if direct:
                w.engine.create_node(P + "x", labels=[LABEL], properties=dict(direct))
            w.ledger.enable()
        assert w.ledger.verify().ok, "4.9.0 does not verify it"
        got = legacy_480._run(_VERIFY_480, {"ns": u4.NS, "port": legacy_480.PORT})
        assert got["ok"], got["report"]
    finally:
        _purge(w)


def test_an_adoption_records_each_adopted_value_with_its_kind(genesis):
    w, info = genesis
    w.ledger.disable()
    e = P + "e"
    w.engine.create_node(e, labels=[LABEL], properties={"f": 1.5, "i": 2})
    assert w.engine.create_edge(e, REL, A, qualifiers={"w": "2", "x": 2})
    adopted = w.ledger.enable()
    assert adopted.revision_id != info.revision_id, "the enable() adopted nothing"
    recs = _records(w, adopted)
    assert all("adoption" in r.flags and r.flags[-1] == "rv=2" for r in recs), [r.flags for r in recs]
    got = {(r.entity_id == e, r.attr): (r.new_kind, r.new) for r in recs}
    assert got[(True, "f")] == ("float", "1.5") and got[(True, "i")] == ("integer", "2")
    assert got[(False, "w")] == ("string", "2") and got[(False, "x")] == ("integer", "2")
    state = w.ledger.reconstruct(adopted.revision_id)
    w_leaf = _stmt(state, e, REL, A).quals["w"]
    assert (kind_of(w_leaf), str(w_leaf)) == ("string", "2")
    assert w.ledger.verify().ok


def test_an_adoption_names_the_kind_the_ledger_held_before(genesis):
    w, _ = genesis
    w.ledger.disable()
    w.sql('DELETE FROM Graph_KG.rdf_props WHERE s = ? AND "key" = ?', [A, "str_1"])
    adopted = w.ledger.enable()
    (rec,) = [r for r in w.ledger.get_revision(adopted.revision_id).records
              if r.entity_id == A and r.attr == "str_1"]
    assert (rec.op, rec.prior, rec.prior_kind, rec.new_kind) == ("remove_prop", "1", "string", "null")
