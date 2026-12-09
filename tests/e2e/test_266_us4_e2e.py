"""Spec 266 T050: the ledger records and writes typed values (US4 scenarios 1 and 2, FR-021, the quickstart).

Each value kind of T002 (tests/fixtures/typed_values.py) is committed through each changeset op that carries a value:
``set_property``, ``create_node``'s and ``upsert_node``'s properties, ``create_relationship``'s and
``set_qualifier``'s qualifiers. A cell reads back three things straight from IRIS (tests/e2e/typed266_us4.py): the
stored value and its kind (the row reader ``CY_TYPED_ID`` and data-model.md's table), the marker, and the revision's
record, whose new value is the contract's canonical text and whose flags carry the kinds. The value a cell expects is
the one it committed.

FR-021: a set is a no-op only when kind and value are equal (numbers by value), so 30 over ``'30'`` is a change the
ledger writes and records, and so is ``'30'`` over 30.

The scenarios 3-5 (chains of 4.8.0 and 4.7.2, export, replay across versions) are in
tests/e2e/test_266_us4_history_e2e.py, which makes its namespace anew.

Cells that fail before the ledger changes are in tests/e2e/typed266_us4_known_failures.json with the task whose
change makes them pass, and run as strict xfails. ``IVG_266_US4_CALIBRATE=1`` runs every cell without the list.

    IVG_NS_IVG470U4=IVG470U4 pytest tests/e2e/test_266_us4_e2e.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from iris_vector_graph import typed_kinds
from iris_vector_graph.typed_kinds import _kind_of
from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us2 as u2
from tests.e2e import typed266_us4 as u4
from tests.fixtures.typed_values import CASE_BY_ID, CASES
from tests.oracle import ledger_state_root as oracle

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

KNOWN_PATH = Path(__file__).with_name("typed266_us4_known_failures.json")
KNOWN = {} if os.environ.get("IVG_266_US4_CALIBRATE") else (
    json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {})

P = "v266u4_"
REL = "T266U4"
#: Every kind but null (its own cases below) and a list holding NaN, which no changeset can send.
CASE_IDS = tuple(c.id for c in CASES if c.id not in ("null", "list_nan"))
#: The kinds a relationship leaf takes from a changeset (NaN and the infinities included: US2 stores them as words).
QUAL_CASE_IDS = CASE_IDS


@pytest.fixture(autouse=True)
def _known_failure(request):
    """A cell on the known list (keyed by its test name with its parameters) runs as a strict xfail."""
    u4.mark_known(request, KNOWN)


@pytest.fixture(scope="module")
def world():
    w = u4.World(P)
    yield w
    w.close()


@pytest.fixture()
def w(world):
    world.reset()
    yield world


def _check_record(rec, op, attr, prior, prior_kind, new, new_kind):
    got = (rec.op, rec.attr, rec.prior, rec.prior_kind, rec.new, rec.new_kind, rec.version)
    want = (op, attr, prior, prior_kind, new, new_kind, 2)
    assert got == want, f"record {got}, want {want}"


def _check_node(w, s, key, value):
    found, kind, got = w.node_read(s, key)
    assert found, f"{s}.{key} has no row"
    assert u4.same(kind, got, value), f"{s}.{key} reads {kind} {got!r}, committed {_kind_of(value)} {value!r}"
    want_marker = typed_kinds.node_marker(_kind_of(value), value)
    assert w.node_marker(s, key) == want_marker, f"{s}.{key} marker {w.node_marker(s, key)!r}, want {want_marker!r}"


# ------------------------------------------------------------------------------------------- scenario 1, nodes


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_set_property_writes_and_records_each_kind(w, case_id):
    value = CASE_BY_ID[case_id].value
    n = P + case_id
    w.commit(lambda c: c.create_node(n, ["T266"]))
    result = w.commit(lambda c: c.set_property(n, "k", value))
    _check_node(w, n, "k", value)
    (rec,) = w.records(result)
    _check_record(rec, "set_prop", "k", None, "null", u4.text_of(value), _kind_of(value))


@pytest.mark.parametrize("method", ["create_node", "upsert_node"])
@pytest.mark.parametrize("case_id", CASE_IDS)
def test_node_properties_write_and_record_each_kind(w, case_id, method):
    value = CASE_BY_ID[case_id].value
    n = P + case_id
    result = w.commit(lambda c: getattr(c, method)(n, ["T266"], {"k": value}))
    _check_node(w, n, "k", value)
    recs = [r for r in w.records(result) if r.op == "set_prop"]
    assert len(recs) == 1, [r.to_wire() for r in w.records(result)]
    _check_record(recs[0], "set_prop", "k", None, "null", u4.text_of(value), _kind_of(value))


def test_scenario_1_one_changeset_of_every_kind(w):
    """US4 scenario 1, as the spec writes it: one changeset, one node, nine values."""
    values = {"a": 30, "b": 0.5, "c": True, "d": "30", "e": "true", "f": [1, 2], "g": "[1, 2]", "h": {"a": 1},
              "i": ""}
    n = P + "s1"
    w.commit(lambda c: c.create_node(n, ["T266"]))

    def build(c):
        for k, v in values.items():
            c.set_property(n, k, v)

    result = w.commit(build)
    for k, v in values.items():
        _check_node(w, n, k, v)
    recs = {r.attr: r for r in w.records(result)}
    for k, v in values.items():
        _check_record(recs[k], "set_prop", k, None, "null", u4.text_of(v), _kind_of(v))


def test_setting_null_removes_the_value_and_records_it(w):
    """A null set is recorded as the removal it is: a set_prop with no new value would replay, in 4.8.0's state root
    (Graph.KG.LedgerState) and replay, as the empty string."""
    n = P + "null"
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": 30}))
    result = w.commit(lambda c: c.set_property(n, "k", None))
    assert w.node_read(n, "k") == (False, "null", None)
    (rec,) = w.records(result)
    _check_record(rec, "remove_prop", "k", "30", "integer", None, "null")


def test_setting_a_qualifier_null_removes_it_and_records_it(w):
    a, b = _rel(w, P + "qnull")
    w.commit(lambda c: c.create_relationship(a, REL, b, {"k": 0.5, "j": 1}))
    result = w.commit(lambda c: c.set_qualifier((a, REL, b), "k", None))
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"j": 1}, where="set_qual null")
    (rec,) = w.records(result)
    _check_record(rec, "remove_qual", "k", "0.5", "float", None, "null")
    assert w.commit(lambda c: c.set_qualifier((a, REL, b), "k", None)).unchanged


def test_setting_null_where_there_is_no_value_changes_nothing(w):
    n = P + "null0"
    w.commit(lambda c: c.create_node(n, ["T266"]))
    result = w.commit(lambda c: c.set_property(n, "k", None))
    assert result.unchanged, "a null over no value is a no-op (FR-021)"


# ------------------------------------------------------------------------------------ scenario 1, relationships


def _rel(w, n):
    a, b = n + "_a", n + "_b"
    w.commit(lambda c: (c.create_node(a, ["T266"]), c.create_node(b, ["T266"])))
    return a, b


@pytest.mark.parametrize("case_id", QUAL_CASE_IDS)
def test_create_relationship_writes_and_records_each_kind(w, case_id):
    value = CASE_BY_ID[case_id].value
    a, b = _rel(w, P + case_id)
    result = w.commit(lambda c: c.create_relationship(a, REL, b, {"k": value}))
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"k": value}, where=f"create_rel {case_id}")
    recs = [r for r in w.records(result) if r.op == "set_qual"]
    assert len(recs) == 1, [r.to_wire() for r in w.records(result)]
    _check_record(recs[0], "set_qual", "k", None, "null", u4.text_of(value), _kind_of(value))


@pytest.mark.parametrize("case_id", QUAL_CASE_IDS)
def test_set_qualifier_writes_and_records_each_kind_and_keeps_the_other_leaves(w, case_id):
    value = CASE_BY_ID[case_id].value
    a, b = _rel(w, P + case_id)
    w.commit(lambda c: c.create_relationship(a, REL, b, {"s": "0.95", "n": 1}))
    result = w.commit(lambda c: c.set_qualifier((a, REL, b), "k", value))
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"s": "0.95", "n": 1, "k": value}, where=f"set_qual {case_id}")
    (rec,) = w.records(result)
    _check_record(rec, "set_qual", "k", None, "null", u4.text_of(value), _kind_of(value))


def test_replace_qualifiers_types_each_leaf(w):
    a, b = _rel(w, P + "replace")
    w.commit(lambda c: c.create_relationship(a, REL, b, {"x": "1", "y": 2}))
    result = w.commit(lambda c: c.replace_qualifiers((a, REL, b), qualifiers={"y": "2", "z": 0.5}))
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"y": "2", "z": 0.5}, where="replace_quals")
    recs = {(r.op, r.attr): r for r in w.records(result)}
    _check_record(recs[("remove_qual", "x")], "remove_qual", "x", "1", "string", None, "null")
    _check_record(recs[("set_qual", "y")], "set_qual", "y", "2", "integer", "2", "string")
    _check_record(recs[("set_qual", "z")], "set_qual", "z", None, "null", "0.5", "float")


def test_remove_qualifier_records_the_kind_it_removed(w):
    a, b = _rel(w, P + "rmq")
    w.commit(lambda c: c.create_relationship(a, REL, b, {"x": True, "y": 1}))
    result = w.commit(lambda c: c.remove_qualifier((a, REL, b), key="x"))
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"y": 1}, where="remove_qual")
    (rec,) = w.records(result)
    _check_record(rec, "remove_qual", "x", "true", "boolean", None, "null")


def test_remove_property_records_the_kind_it_removed(w):
    n = P + "rmp"
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": 0.5}))
    result = w.commit(lambda c: c.remove_property(n, "k"))
    (rec,) = w.records(result)
    _check_record(rec, "remove_prop", "k", "0.5", "float", None, "null")


# ------------------------------------------------------------------------- scenario 2 and FR-021: kinds change

#: (first value, then value): the same text as another kind, and the other way round.
KIND_CHANGES = [("str_1", "int_1"), ("int_1", "str_1"), ("str_true", "bool_true"), ("bool_true", "str_true"),
                ("int_1", "float_1_0"), ("float_1_0", "int_1"), ("str_list", "list_12"), ("list_12", "str_list"),
                ("str_map", "map_a1"), ("str_empty", "str_nul")]


@pytest.mark.parametrize("first,then", KIND_CHANGES, ids=[f"{a}-{b}" for a, b in KIND_CHANGES])
def test_a_kind_change_on_a_node_is_written_and_recorded(w, first, then):
    v1, v2 = CASE_BY_ID[first].value, CASE_BY_ID[then].value
    n = P + f"{first}_{then}"
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": v1}))
    result = w.commit(lambda c: c.set_property(n, "k", v2))
    assert not result.unchanged, f"{v2!r} over {v1!r} was taken for a no-op"
    _check_node(w, n, "k", v2)
    (rec,) = w.records(result)
    _check_record(rec, "set_prop", "k", u4.text_of(v1), _kind_of(v1), u4.text_of(v2), _kind_of(v2))


@pytest.mark.parametrize("first,then", KIND_CHANGES, ids=[f"{a}-{b}" for a, b in KIND_CHANGES])
def test_a_kind_change_on_a_qualifier_is_written_and_recorded(w, first, then):
    v1, v2 = CASE_BY_ID[first].value, CASE_BY_ID[then].value
    a, b = _rel(w, P + f"q{first}_{then}")
    w.commit(lambda c: c.create_relationship(a, REL, b, {"k": v1}))
    result = w.commit(lambda c: c.set_qualifier((a, REL, b), "k", v2))
    assert not result.unchanged, f"{v2!r} over {v1!r} was taken for a no-op"
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"k": v2}, where=f"{first} then {then}")
    (rec,) = w.records(result)
    _check_record(rec, "set_qual", "k", u4.text_of(v1), _kind_of(v1), u4.text_of(v2), _kind_of(v2))


def test_scenario_2_the_integer_over_the_string_and_back(w):
    n = P + "s2"
    w.commit(lambda c: c.create_node(n, ["T266"], {"age": "30"}))
    r1 = w.commit(lambda c: c.set_property(n, "age", 30))
    _check_node(w, n, "age", 30)
    r2 = w.commit(lambda c: c.set_property(n, "age", "30"))
    _check_node(w, n, "age", "30")
    _check_record(w.records(r1)[0], "set_prop", "age", "30", "string", "30", "integer")
    _check_record(w.records(r2)[0], "set_prop", "age", "30", "integer", "30", "string")


#: A value set over itself: a no-op, numbers by value (1e20 is 100000000000000000000.0).
NO_OPS = ["int_1", "float_0_95", "float_1e20", "bool_true", "str_1", "str_true", "list_12", "map_a1", "str_empty"]


@pytest.mark.parametrize("case_id", NO_OPS)
def test_a_value_set_over_itself_is_a_no_op(w, case_id):
    value = CASE_BY_ID[case_id].value
    n = P + "noop_" + case_id
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": value}))
    assert w.commit(lambda c: c.set_property(n, "k", value)).unchanged
    a, b = _rel(w, n)
    w.commit(lambda c: c.create_relationship(a, REL, b, {"k": value}))
    assert w.commit(lambda c: c.set_qualifier((a, REL, b), "k", value)).unchanged


def test_numbers_compare_by_value(w):
    n = P + "byvalue"
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": 1e20}))
    assert w.commit(lambda c: c.set_property(n, "k", 100000000000000000000.0)).unchanged


# --------------------------------------------------------------------------------------------- the wire's edges


def test_an_op_without_a_type_is_stored_unmarked_and_recorded_untyped(w):
    """An older client's op (no ``type``): its text is stored as it is, unmarked, and its record is version 1."""
    from iris_vector_graph.ledger import Changeset

    n = P + "untyped"
    w.commit(lambda c: c.create_node(n, ["T266"]))
    cs = Changeset(actor="user:t266", actor_type="human").set_property(n, "k", "true")
    cs.ops[0].pop("type")
    result = w.ledger.commit(cs)
    found, kind, value = w.node_read(n, "k")
    assert (found, kind, value) == (True, "boolean", True), "unmarked 'true' reads as 4.8.0 reads it (FR-014)"
    assert w.node_marker(n, "k") is None
    (rec,) = w.records(result)
    assert (rec.new, rec.new_kind, rec.version) == ("true", None, 1)


def test_the_server_hashes_a_typed_record_as_the_oracle_writes_it(w):
    """Graph.KG.Ledger.CanonicalRecord of a typed record is the contract's text: the flags in their order."""
    n = P + "canon"
    w.commit(lambda c: c.create_node(n, ["T266"], {"age": "30"}))
    result = w.commit(lambda c: c.set_property(n, "age", 30))
    (rec,) = w.records(result)
    wire = {"attr": rec.attr, "entity_id": rec.entity_id, "entity_kind": rec.entity_kind, "flags": rec.flags,
            "graph": rec.graph, "new": rec.new, "op": rec.op, "ordinal": rec.ordinal, "prior": rec.prior,
            "seq": rec.seq}
    assert rec.flags == ["pt=string", "nt=integer", "rv=2"]
    got = w.native.classMethodValue("Graph.KG.Ledger", "CanonicalRecord", rec.seq, rec.ordinal)
    assert got == oracle.canonical_json(wire)


def test_a_typed_history_verifies(w):
    n = P + "verify"
    a, b = _rel(w, n)
    w.commit(lambda c: (c.create_node(n, ["T266"], {"i": 30, "f": 0.5, "b": True, "s": "30", "l": [1, 2]}),
                        c.create_relationship(a, REL, b, {"i": 1, "f": 1.0, "s": "1", "t": "true"})))
    w.commit(lambda c: (c.set_property(n, "i", "30"), c.set_qualifier((a, REL, b), "s", 1)))
    report = w.ledger.verify()
    assert report.ok, report


# ------------------------------------------------------------------------------------------------- quickstart


def test_quickstart_the_ledger_keeps_types(w):
    """quickstart.md, "The ledger keeps types", as written."""
    from iris_vector_graph.ledger.changeset import Changeset

    w.engine.execute_cypher(f"CREATE (:L {{node_id: '{P}l1', s: '30'}})")
    r = w.ledger.commit(Changeset(actor="docs", actor_type="human").set_property(P + "l1", "s", 30))
    rows = w.engine.execute_cypher(f"MATCH (x {{node_id: '{P}l1'}}) RETURN x.s")["rows"]
    assert rows == [[30]] and isinstance(rows[0][0], int), rows
    got = [(m.prior, m.prior_kind, m.new, m.new_kind) for m in w.ledger.get_revision(r.revision.revision_id).records]
    assert got == [("30", "string", "30", "integer")]
