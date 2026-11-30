"""Spec 265 story 3 (IVG 4.8.0): the graph as it stood at a revision, read from the records. No IRIS.

The ledger holds five revisions (the same table as test_480_asof_resolve). Each revision's records are written below by
hand, and the state expected at each is worked out by hand from them: the rows are never read back from the code.

* the state at revision N is what the records of revisions 1 to N make, and never a later one (scenario 1);
* a graph over the reconstruction bound is refused with the bound and the estimate, not truncated (scenario 6);
* a redaction at or before the served revision is reported, and its content is absent (scenario 8);
* a read of the records that fails is a failed read, never an empty graph (FR-014).
"""

import json
from datetime import datetime, timezone

import pytest

from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.errors import AsOfTooLargeError, LedgerVerificationReadError, ReconstructionTooLargeError
from iris_vector_graph.ledger.replay import MutationRecord
from tests.unit.test_480_asof_resolve import T0, _ledger

_ORD = [0]


def rec(seq, op, kind, eid, attr="", prior=None, new=None, graph=None, flags=(), **kw):
    _ORD[0] += 1
    return MutationRecord(seq, _ORD[0], op, kind, eid, attr, prior, new, graph, list(flags), **kw)


def tup(s, p, o, g=None):
    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"))


# revision 1: a, b; revision 2: label and property on a, relationship a-KNOWS->b; revision 3: b gets a property and a
# new node c; revision 4: a's property changes; revision 5: relationship removed, node c removed
RECORDS = [
    rec(1, "create_node", "node", "a"),
    rec(1, "create_node", "node", "b"),
    rec(2, "add_label", "node", "a", "Person"),
    rec(2, "set_prop", "node", "a", "name", None, "Ann"),
    rec(2, "create_rel", "rel", "s1", "", None, tup("a", "KNOWS", "b")),
    rec(3, "set_prop", "node", "b", "name", None, "Bo"),
    rec(3, "create_node", "node", "c"),
    rec(4, "set_prop", "node", "a", "name", "Ann", "Anna"),
    rec(5, "delete_rel", "rel", "s1", "", tup("a", "KNOWS", "b"), None),
    rec(5, "delete_node", "node", "c"),
]


@pytest.fixture
def records(monkeypatch):
    held = {"rows": list(RECORDS), "calls": []}

    def fake(conn, schema, a, b, **kw):
        held["calls"].append((a, b))
        return iter([r for r in held["rows"] if a <= r.seq <= b])

    monkeypatch.setattr(R, "iter_records_sql", fake)
    return held


def _facts(state):
    nodes = {n: (sorted(s.labels), dict(s.props)) for n, s in state.nodes.items()}
    rels = sorted(st.tuple for st in state.statements.values())
    return nodes, rels


def test_the_state_at_each_revision_is_what_the_records_up_to_it_make(records):
    led = _ledger()
    want = {
        1: ({"a": ([], {}), "b": ([], {})}, []),
        2: ({"a": (["Person"], {"name": "Ann"}), "b": ([], {})}, [("a", "KNOWS", "b", None)]),
        3: (
            {"a": (["Person"], {"name": "Ann"}), "b": ([], {"name": "Bo"}), "c": ([], {})},
            [("a", "KNOWS", "b", None)],
        ),
        4: (
            {"a": (["Person"], {"name": "Anna"}), "b": ([], {"name": "Bo"}), "c": ([], {})},
            [("a", "KNOWS", "b", None)],
        ),
        5: ({"a": (["Person"], {"name": "Anna"}), "b": ([], {"name": "Bo"})}, []),
    }
    for seq, expected in want.items():
        state, served = led.read_as_of(seq)
        assert _facts(state) == expected, f"revision {seq}"
        assert served.seq == seq and served.selector == "seq"


def test_a_time_reads_the_state_of_the_revision_that_serves_it(records):
    t = datetime.fromtimestamp((T0 + 2500) / 1000, tz=timezone.utc)
    state, served = _ledger().read_as_of(t)
    assert served.seq == 2 and served.selector == "time"
    assert _facts(state)[0]["a"] == (["Person"], {"name": "Ann"})


def test_the_records_read_are_the_ones_up_to_the_revision_and_no_later(records):
    _ledger().read_as_of(3)
    assert records["calls"] == [(1, 3)]


def test_a_graph_over_the_bound_is_refused_with_the_bound_and_the_estimate(records):
    led = _ledger()
    srv = led._engine._iris_obj.return_value
    real = srv.classMethodValue

    def small(cls, method, *a):
        out = real(cls, method, *a)
        if method == "Meta":
            d = json.loads(out)
            d["recon_bound"] = 3
            return json.dumps(d)
        return out

    srv.classMethodValue = small
    with pytest.raises(AsOfTooLargeError) as ei:
        led.read_as_of(5)
    assert ei.value.bound == 3 and ei.value.estimate == 4
    assert "bound of 3" in str(ei.value) and "4" in str(ei.value)
    assert isinstance(ei.value, ReconstructionTooLargeError)
    # at revision 1 the graph holds two nodes, under the bound
    state, _ = led.read_as_of(1)
    assert sorted(state.nodes) == ["a", "b"]


def test_the_estimate_is_how_big_the_replay_got_not_the_bound_plus_one(records):
    """The refusal named bound + 1 whatever the size, because it was taken at the first entity over the bound. By hand:
    revision 4 holds nodes a, b, c and the relationship a-KNOWS->b, so four entities; revision 5 holds two (a and b),
    but the replay of revisions 1 to 5 held four at revision 4, so the estimate is the larger, four."""
    led = _ledger()
    srv = led._engine._iris_obj.return_value
    real = srv.classMethodValue

    def bounded(cls, method, *a):
        out = real(cls, method, *a)
        if method == "Meta":
            d = json.loads(out)
            d["recon_bound"] = 1
            return json.dumps(d)
        return out

    srv.classMethodValue = bounded
    for revision in (4, 5):
        with pytest.raises(AsOfTooLargeError) as ei:
            led.read_as_of(revision)
        assert (ei.value.bound, ei.value.estimate) == (1, 4), revision
        assert "bound of 1" in str(ei.value) and "4 entities" in str(ei.value)


def test_counting_the_size_does_not_keep_the_content_of_the_entities_past_the_bound(records):
    """The replay that finds the size sheds what it has no use for: labels, properties and qualifiers of the entities
    that came after the bound was passed are not kept."""
    seen = []
    state_cls = R.GraphState
    original_apply = state_cls.apply

    def watch(self, r):
        original_apply(self, r)
        seen.append(self)

    state_cls.apply = watch
    try:
        led = _ledger()
        srv = led._engine._iris_obj.return_value
        real = srv.classMethodValue

        def bounded(cls, method, *a):
            out = real(cls, method, *a)
            if method == "Meta":
                d = json.loads(out)
                d["recon_bound"] = 1
                return json.dumps(d)
            return out

        srv.classMethodValue = bounded
        with pytest.raises(AsOfTooLargeError):
            led.read_as_of(5)
    finally:
        state_cls.apply = original_apply
    state = seen[-1]
    assert all(not n.labels and not n.props for n in state.nodes.values())


def test_a_redaction_at_or_before_the_served_revision_is_reported_and_its_content_is_absent(records):
    # revision 3's set_prop of b's name was redacted after the fact: a tombstone holds its place
    old = RECORDS[5]
    tomb = MutationRecord(3, old.ordinal, "redacted", "", "", "", None, None, None, [], digest="0" * 64, redacted_op="set_prop")
    records["rows"] = [tomb if r is old else r for r in RECORDS]
    led = _ledger()
    state, served = led.read_as_of(4)
    assert served.redaction_touched and served.redacted_seqs == (3,)
    assert _facts(state)[0]["b"] == ([], {})  # Bo is not in the answer
    # before the redacted revision nothing was touched
    _, early = led.read_as_of(2)
    assert not early.redaction_touched and early.redacted_seqs == ()


def test_the_unreadable_items_of_the_served_state_are_listed(records):
    reason = json.dumps({"detail": None, "reason": "timeout"}, sort_keys=True, separators=(",", ":"))
    records["rows"] = RECORDS + [rec(5, "mark_unreadable", "node", "b", "prop:name", None, reason)]
    led = _ledger()
    _, served = led.read_as_of(5)
    assert served.unreadable_items == (("node", "b", "prop:name"),)
    _, early = led.read_as_of(4)
    assert early.unreadable_items == ()


def test_a_read_of_the_records_that_fails_is_a_failed_read_never_an_empty_graph(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("the connection dropped")

    monkeypatch.setattr(R, "iter_records_sql", boom)
    with pytest.raises(LedgerVerificationReadError, match="records.*connection dropped"):
        _ledger().read_as_of(3)


def test_a_read_that_fails_half_way_through_the_records_is_a_failed_read(monkeypatch):
    def half(conn, schema, a, b, **kw):
        yield RECORDS[0]
        raise RuntimeError("page 2 failed")

    monkeypatch.setattr(R, "iter_records_sql", half)
    with pytest.raises(LedgerVerificationReadError, match="page 2 failed"):
        _ledger().read_as_of(3)


def test_reading_as_of_changes_nothing_on_the_server(records):
    led = _ledger()
    seen = []
    srv = led._engine._iris_obj.return_value
    real = srv.classMethodValue

    def spy(cls, method, *a):
        seen.append(method)
        return real(cls, method, *a)

    srv.classMethodValue = spy
    led.read_as_of(4)
    assert set(seen) <= {"Meta", "InProgress", "SeqOf"}
