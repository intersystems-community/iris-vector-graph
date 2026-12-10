"""Spec 266 US4: the ledger writes, records and compares a string of 255 bytes or more as the string it is.

The values are tests/e2e/typed266_long.py's. Each is committed as a node property (``create_node``, ``set_property``)
and as a relationship qualifier (``create_relationship``, ``set_qualifier``); a cell reads back the stored value and
its kind straight from IRIS (tests/e2e/typed266_us4.py), the marker, and the revision's record, whose new value is the
string and whose kind is ``string``. A long string set over itself is a no-op, and over another long string, or over
the number its digits spell, a change the ledger writes and records (FR-021). The value a cell expects is the one it
committed.

    IVG_NS_IVG470U4=IVG470U4 pytest tests/e2e/test_266_us4_long_string_e2e.py
"""

from __future__ import annotations

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us2 as u2
from tests.e2e import typed266_us4 as u4
from tests.e2e.typed266_long import LONG

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U4")]

P = "v266u4ls_"
REL = "T266U4LS"
IDS = [cid for cid, _ in LONG]
VALUE = dict(LONG)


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
    assert got == want, f"record {(rec.op, rec.attr, rec.prior_kind, rec.new_kind)}, want {(op, attr, prior_kind, new_kind)}"


def _check_node(w, s, key, value):
    found, kind, got = w.node_read(s, key)
    assert found, f"{s}.{key} has no row"
    assert (kind, got) == ("string", value), f"{s}.{key} reads {kind} {str(got)[:40]!r}..., committed a string"
    want_marker = u4.ledger_node_marker(value)
    assert w.node_marker(s, key) == want_marker, f"{s}.{key} marker {w.node_marker(s, key)!r}, want {want_marker!r}"


def _read_back(w, nid):
    rows = w.engine.execute_cypher("MATCH (n {node_id: $id}) RETURN n.k", {"id": nid}, raise_on_error=True)["rows"]
    return [list(r) for r in rows]


def _rel(w, n):
    a, b = n + "_a", n + "_b"
    w.commit(lambda c: (c.create_node(a, ["T266"]), c.create_node(b, ["T266"])))
    return a, b


@pytest.mark.parametrize("case_id", IDS)
def test_create_node_writes_records_and_reads_a_long_string(w, case_id):
    value = VALUE[case_id]
    n = P + case_id
    result = w.commit(lambda c: c.create_node(n, ["T266"], {"k": value}))
    _check_node(w, n, "k", value)
    recs = [r for r in w.records(result) if r.op == "set_prop"]
    assert len(recs) == 1, [r.to_wire() for r in w.records(result)]
    _check_record(recs[0], "set_prop", "k", None, "null", value, "string")
    assert _read_back(w, n) == [[value]]


@pytest.mark.parametrize("case_id", IDS)
def test_set_property_writes_and_records_a_long_string(w, case_id):
    value = VALUE[case_id]
    n = P + case_id
    w.commit(lambda c: c.create_node(n, ["T266"]))
    result = w.commit(lambda c: c.set_property(n, "k", value))
    _check_node(w, n, "k", value)
    (rec,) = w.records(result)
    _check_record(rec, "set_prop", "k", None, "null", value, "string")


@pytest.mark.parametrize("case_id", IDS)
def test_create_relationship_writes_and_records_a_long_string(w, case_id):
    value = VALUE[case_id]
    a, b = _rel(w, P + case_id)
    result = w.commit(lambda c: c.create_relationship(a, REL, b, {"k": value}))
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"k": value}, where=f"create_rel {case_id}")
    recs = [r for r in w.records(result) if r.op == "set_qual"]
    assert len(recs) == 1, [r.to_wire() for r in w.records(result)]
    _check_record(recs[0], "set_qual", "k", None, "null", value, "string")


@pytest.mark.parametrize("case_id", IDS)
def test_set_qualifier_writes_and_records_a_long_string(w, case_id):
    value = VALUE[case_id]
    a, b = _rel(w, P + case_id)
    w.commit(lambda c: c.create_relationship(a, REL, b, {"n": 1}))
    result = w.commit(lambda c: c.set_qualifier((a, REL, b), "k", value))
    u2.assert_row(w.conn, w.native, None, a, REL, b, {"n": 1, "k": value}, where=f"set_qual {case_id}")
    (rec,) = w.records(result)
    _check_record(rec, "set_qual", "k", None, "null", value, "string")


@pytest.mark.parametrize("case_id", IDS)
def test_a_long_string_set_over_itself_is_a_no_op(w, case_id):
    value = VALUE[case_id]
    n = P + "noop_" + case_id
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": value}))
    assert w.commit(lambda c: c.set_property(n, "k", value)).unchanged
    a, b = _rel(w, n)
    w.commit(lambda c: c.create_relationship(a, REL, b, {"k": value}))
    assert w.commit(lambda c: c.set_qualifier((a, REL, b), "k", value)).unchanged


@pytest.mark.parametrize("case_id", IDS)
def test_a_long_string_over_another_is_a_change(w, case_id):
    value = VALUE[case_id]
    other = value[:-1] + ("x" if value[-1] != "x" else "y")
    n = P + "chg_" + case_id
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": value}))
    result = w.commit(lambda c: c.set_property(n, "k", other))
    assert not result.unchanged
    _check_node(w, n, "k", other)
    (rec,) = w.records(result)
    _check_record(rec, "set_prop", "k", value, "string", other, "string")


@pytest.mark.parametrize("case_id", ["d259", "d260", "d300", "f300", "e300"])
def test_a_long_string_of_digits_over_a_number_is_a_change(w, case_id):
    """FR-021: a string over a number is a change, whatever number its digits spell, and the number over it is one."""
    digits = VALUE[case_id]
    n = P + "kind_" + case_id
    w.commit(lambda c: c.create_node(n, ["T266"], {"k": 7}))
    r1 = w.commit(lambda c: c.set_property(n, "k", digits))
    assert not r1.unchanged
    _check_node(w, n, "k", digits)
    _check_record(w.records(r1)[0], "set_prop", "k", "7", "integer", digits, "string")
    r2 = w.commit(lambda c: c.set_property(n, "k", 7))
    assert not r2.unchanged
    _check_record(w.records(r2)[0], "set_prop", "k", digits, "string", "7", "integer")


def test_a_history_of_long_strings_verifies(w):
    n = P + "verify"
    a, b = _rel(w, n)
    w.commit(lambda c: (c.create_node(n, ["T266"], {cid: v for cid, v in LONG}),
                        c.create_relationship(a, REL, b, {cid: v for cid, v in LONG})))
    w.commit(lambda c: (c.set_property(n, "a300", "q" * 300),
                        c.set_qualifier((a, REL, b), "d259", VALUE["d260"])))
    report = w.ledger.verify()
    assert report.ok, report
