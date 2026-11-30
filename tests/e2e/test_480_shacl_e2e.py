"""4.8.0 (spec 265 story 5): a commit that breaks a shape is rejected. Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470SH-style name made by scripts/dev/make_scratch_namespace.py) with
this checkout's classes deployed, because the commit path is ObjectScript and the shape log is a new class
(Graph.KG.LedgerShapeLog). Reuses the world of test_472_ledger_verify_graph_e2e (the ledger reset before and after each
case, ids starting `v472`); the shapes' own nodes (`ivg:shape:*`) and the shape log are cleared by this file's fixture.

The answers are written by hand from what each case built: the class and edge shape of the spec's independent test, the
ids and labels the tables must hold after each call, and the digest of the shape set computed here from the text of the
shape. A rejected commit is checked in the database after the call: no revision, the head where it was, the history as
long as it was, the statistics' commit counter where it was, the derived-index staleness flag where it was, and every
row the case owns as it was.
"""

from __future__ import annotations

import hashlib
import json
import sys

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.errors import (
    CouldNotValidateError,
    ShapeViolationError,
    StaleHeadError,
    ValidatorNotInstalledError,
)
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

# pyshacl and rdflib are in the dev extra: a missing one must fail the import, never skip the file
import pyshacl  # noqa: E402,F401
import rdflib  # noqa: E402,F401

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472s"  # starts with the world's prefix, so its reset removes what these cases create

# The story's shape: an edge of type T starts at a node of class A and ends at a node of class B.
EDGE_SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ivg: <urn:ivg:> .
ivg:TEdge a sh:NodeShape ;
    sh:targetSubjectsOf ivg:T ;
    sh:class ivg:A ;
    sh:property [ sh:path ivg:T ; sh:class ivg:B ; sh:message "a T edge ends at a B" ] .
"""

NAME_SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ivg: <urn:ivg:> .
ivg:PersonShape a sh:NodeShape ;
    sh:targetClass ivg:Person ;
    sh:property [ sh:path <urn:ivg:prop/name> ; sh:minCount 1 ; sh:message "a Person has a name" ] .
"""


def digest_of(*shapes):
    """The digest of a shape set, by the construction in iris_vector_graph/ledger/shapes.py written out by hand:
    SHA-256 of the canonical JSON of [{allow_unreadable, name, sha256 of the text}] sorted by name."""
    doc = [
        {"allow_unreadable": allow, "name": n, "sha256": hashlib.sha256(t.encode()).hexdigest()}
        for n, t, allow in sorted(shapes)
    ]
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@pytest.fixture()
def w(world):  # noqa: F811
    _reset(world)
    yield world
    _reset(world)


def _reset(world):
    world.reset(keep="ivg:shape:")  # the shapes' own nodes are this file's: deleted next, then the namespace is checked
    s = world.schema
    for table, col in (("rdf_props", "s"), ("rdf_labels", "s"), ("nodes", "node_id")):
        world.sql(f"DELETE FROM {s}.{table} WHERE {col} LIKE 'ivg:shape:%'")
    world.conn.commit()
    world.assert_clean()
    world.native.classMethodValue("Graph.KG.LedgerShapeLog", "Clear")
    world.engine.ledger.shape_scope_limit = 20_000


def _commit(w, build, actor="user:ada"):
    cs = Changeset(actor=actor, actor_type="human")
    build(cs)
    return w.engine.ledger.commit(cs)


def _snapshot(w):
    """Everything a rejected commit must leave as it was."""
    led = w.engine.ledger
    stats = led.stats()
    return {
        "head": led.head().revision_id,
        "history": [r.revision_id for r in led.history(limit=10_000).revisions],
        "commits_ok": stats.commits_ok,
        "tables": w.tables(),
        "nkg_dirty": getattr(w.engine, "_nkg_dirty", None),
    }


def _props_of(w, nid):
    return {k: v for k, v in w.sql(f'SELECT "key", val FROM {w.schema}.rdf_props WHERE s = ? AND "key" <> \'id\'', [nid])}


def _enable_with_edge_shape(w, **kw):
    led = w.engine.ledger
    led.enable()
    return led.register_shape("edges", EDGE_SHAPE, **kw)


def _conforming_edge(c, a=f"{P}a", b=f"{P}b"):
    c.create_node(a, ["A"])
    c.create_node(b, ["B"])
    c.create_relationship(a, "T", b)


# --------------------------------------------------------------------------- #
# FR-027 / scenario 8: shapes are records of the ledger
# --------------------------------------------------------------------------- #


def test_1_registering_changing_and_removing_a_shape_are_revisions_and_the_set_at_each_is_readable(w):
    led = w.engine.ledger
    genesis = led.enable()
    assert led.shapes().shapes == ()
    r1 = led.register_shape("edges", EDGE_SHAPE)
    r2 = led.register_shape("names", NAME_SHAPE)
    r3 = led.register_shape("edges", EDGE_SHAPE.replace("a T edge", "an edge of type T"))
    gone = led.remove_shape("names")
    assert [r1.revision.seq, r2.revision.seq, r3.revision.seq, gone.seq] == [
        genesis.seq + 1, genesis.seq + 2, genesis.seq + 3, genesis.seq + 4]
    # the set in force at each revision, by the digests this file computes
    edges2 = EDGE_SHAPE.replace("a T edge", "an edge of type T")
    assert led.shapes(at=genesis.revision_id).digest is None
    assert led.shapes(at=r1.revision.revision_id).digest == digest_of(("edges", EDGE_SHAPE, False))
    assert led.shapes(at=r2.revision.revision_id).digest == digest_of(("edges", EDGE_SHAPE, False), ("names", NAME_SHAPE, False))
    assert led.shapes(at=r3.revision.revision_id).digest == digest_of(("edges", edges2, False), ("names", NAME_SHAPE, False))
    assert led.shapes(at=gone.revision_id).digest == digest_of(("edges", edges2, False))
    assert led.shapes().digest == r3.shape_set_digest or led.shapes().digest == digest_of(("edges", edges2, False))
    assert led.shapes().names == ["edges"]
    # the head's shapes are read from the tables; the as-of ones from the reconstruction: the same text
    assert led.shapes().get("edges").text == edges2
    # a shape is a record like any other: the ledger verifies and the revision's records name the node
    report = w.verify()
    assert (report.result, report.differences) == ("equal", []) and report.chain.intact
    recs = led.get_revision(r1.revision.revision_id).records
    assert {(r.op, r.entity_id) for r in recs} >= {("create_node", "ivg:shape:edges"), ("add_label", "ivg:shape:edges")}
    # registering the same text again records nothing
    before = led.head().revision_id
    again = led.register_shape("edges", edges2)
    assert not again.changed and led.head().revision_id == before


def test_2_the_shapes_are_read_back_through_an_as_of_read_of_the_ledgers_own_state(w):
    led = w.engine.ledger
    led.enable()
    rev = led.register_shape("edges", EDGE_SHAPE).revision
    state, served = led.read_as_of(rev.revision_id)
    node = state.nodes["ivg:shape:edges"]
    assert node.labels == {"IvgShape"} and node.props["turtle"] == EDGE_SHAPE and node.props["allow_unreadable"] == "false"


# --------------------------------------------------------------------------- #
# scenario 1: a conforming changeset commits and records the digest it was validated against
# --------------------------------------------------------------------------- #


def test_3_a_conforming_commit_records_the_digest_of_the_shape_set_and_the_registration_has_none(w):
    reg = _enable_with_edge_shape(w)
    led = w.engine.ledger
    res = _commit(w, _conforming_edge)
    assert led.validated_against(res.revision.revision_id) == digest_of(("edges", EDGE_SHAPE, False))
    assert res.validation.conforms and res.validation.shape_set_digest == reg.shape_set_digest
    assert led.validated_against(reg.revision.revision_id) is None  # the registration itself is not validated
    t = w.tables()
    assert t["nodes"] == [(f"{P}a", ""), (f"{P}b", "")]
    assert [e[:3] for e in t["edges"]] == [(f"{P}a", "T", f"{P}b")]
    assert sorted(t["labels"]) == [(f"{P}a", "A", ""), (f"{P}b", "B", "")]
    assert w.verify().ok


def test_4_with_no_shape_registered_a_commit_records_no_digest(w):
    led = w.engine.ledger
    led.enable()
    res = _commit(w, _conforming_edge)
    assert res.validation is None and led.validated_against(res.revision.revision_id) is None


# --------------------------------------------------------------------------- #
# scenario 2: a violation rejects the whole changeset and leaves everything as it was
# --------------------------------------------------------------------------- #


def test_5_an_edge_to_the_wrong_class_is_rejected_naming_the_operation_and_the_shape_and_nothing_changes(w):
    _enable_with_edge_shape(w)
    before = _snapshot(w)

    def build(c):
        c.create_node(f"{P}good", ["A"])  # 0
        c.create_node(f"{P}wrong", ["Wrong"])  # 1
        c.create_relationship(f"{P}good", "T", f"{P}wrong")  # 2

    with pytest.raises(ShapeViolationError) as e:
        _commit(w, build)
    (v,) = e.value.report.violations
    assert (v.focus, v.shape, v.shape_name, v.value, v.operation_index) == (
        f"{P}good", "urn:ivg:TEdge", "edges", f"{P}wrong", 2)
    assert v.constraint == "http://www.w3.org/ns/shacl#ClassConstraintComponent" and v.message == "a T edge ends at a B"
    assert _snapshot(w) == before
    assert w.tables()["nodes"] == []  # the changeset's other operations were not applied either


def test_6_taking_the_class_from_the_target_of_an_existing_edge_is_rejected_though_it_names_only_the_target(w):
    _enable_with_edge_shape(w)
    _commit(w, _conforming_edge)
    before = _snapshot(w)
    with pytest.raises(ShapeViolationError) as e:
        _commit(w, lambda c: c.remove_label(f"{P}b", "B"))
    (v,) = e.value.report.violations
    assert (v.focus, v.value, v.operation_index) == (f"{P}a", f"{P}b", 0)
    assert _snapshot(w) == before
    assert (f"{P}b", "B", "") in w.tables()["labels"]
    # the same node can lose a class no shape ties it to
    _commit(w, lambda c: (c.add_label(f"{P}b", "Extra"), c.remove_label(f"{P}b", "Extra")))
    # and the edge can go first: then the class can be taken
    _commit(w, lambda c: c.delete_relationship((f"{P}a", "T", f"{P}b")))
    _commit(w, lambda c: c.remove_label(f"{P}b", "B"))
    assert (f"{P}b", "B", "") not in w.tables()["labels"]


def test_7_a_changeset_that_breaks_a_shape_and_repairs_it_in_a_later_operation_is_accepted(w):
    _enable_with_edge_shape(w)

    def build(c):
        c.create_node(f"{P}a", ["A"])
        c.create_node(f"{P}b", ["Wrong"])
        c.create_relationship(f"{P}a", "T", f"{P}b")  # violates here
        c.add_label(f"{P}b", "B")  # and is repaired here

    res = _commit(w, build)
    assert res.revision.seq >= 3 and (f"{P}b", "B", "") in w.tables()["labels"]


def test_8_every_violation_of_a_rejected_changeset_is_reported(w):
    led = w.engine.ledger
    led.enable()
    led.register_shape("names", NAME_SHAPE)

    def build(c):
        for i in range(3):
            c.create_node(f"{P}p{i}", ["Person"])

    with pytest.raises(ShapeViolationError) as e:
        _commit(w, build)
    assert sorted((v.focus, v.operation_index) for v in e.value.report.violations) == [
        (f"{P}p0", 0), (f"{P}p1", 1), (f"{P}p2", 2)]
    assert w.tables()["nodes"] == []


# --------------------------------------------------------------------------- #
# scenario 4 and FR-033: existing violations
# --------------------------------------------------------------------------- #


def test_9_a_shape_registered_over_content_that_already_violates_it_reports_it_and_does_not_block_other_commits(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: c.create_node(f"{P}old", ["Person"]))  # no name: violates NAME_SHAPE, once it exists
    reg = led.register_shape("names", NAME_SHAPE)
    assert reg.changed and reg.existing_violations is not None
    assert [(v.focus_node, v.message) for v in reg.existing_violations.violations] == [
        (f"urn:ivg:{P}old", "a Person has a name")]
    # a commit that does not touch it is not blocked
    _commit(w, lambda c: c.create_node(f"{P}ada", ["Person"], {"name": "Ada"}))
    # a commit that touches it and leaves it violating is
    before = _snapshot(w)
    with pytest.raises(ShapeViolationError):
        _commit(w, lambda c: c.set_property(f"{P}old", "age", "9"))
    assert _snapshot(w) == before
    # a commit that repairs it is accepted
    _commit(w, lambda c: c.set_property(f"{P}old", "name", "Old"))
    # and a registration that was told not to look says it did not
    assert led.register_shape("edges", EDGE_SHAPE, check_existing=False).existing_violations is None


# --------------------------------------------------------------------------- #
# scenario 5 and 6: could not validate
# --------------------------------------------------------------------------- #


def test_10_without_the_validator_every_commit_to_a_ledger_with_shapes_is_refused_and_nothing_is_written(w, monkeypatch):
    _enable_with_edge_shape(w)
    before = _snapshot(w)
    monkeypatch.setitem(sys.modules, "pyshacl", None)
    for i in range(5):
        with pytest.raises(ValidatorNotInstalledError, match="pyshacl"):
            _commit(w, lambda c, i=i: _conforming_edge(c, f"{P}a{i}", f"{P}b{i}"))
    with pytest.raises(ValidatorNotInstalledError):
        w.engine.ledger.register_shape("names", NAME_SHAPE)
    monkeypatch.undo()
    assert _snapshot(w) == before
    _commit(w, _conforming_edge)  # the same ledger accepts commits again once the validator is back


def test_11_a_shape_the_validator_cannot_load_is_could_not_validate_not_a_violation_and_not_a_pass(w):
    led = w.engine.ledger
    _enable_with_edge_shape(w)
    # a shape edited into a state the validator cannot load, by an ordinary changeset on its node (the registration
    # API refuses such text; the node is a record anyone with write access can change)
    _commit(w, lambda c: c.set_property("ivg:shape:edges", "turtle", "this { is not turtle"))
    before = _snapshot(w)
    with pytest.raises(CouldNotValidateError) as e:
        _commit(w, _conforming_edge)
    assert e.value.reason == "malformed_shape" and not isinstance(e.value, ShapeViolationError)
    assert _snapshot(w) == before
    # removing the shape through the API (not gated) frees the ledger
    led.remove_shape("edges")
    _commit(w, _conforming_edge)


def test_12_a_changeset_depending_on_an_item_recorded_as_unreadable_is_refused_unless_the_shape_allows_it(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: c.create_node(f"{P}p", ["Person"], {"name": "P"}))
    _commit(w, lambda c: c.mark_property_unreadable(f"{P}p", "name", "timeout"))
    # a strict shape registered after: marking the property was not gated by a shape that did not exist yet
    led.register_shape("names", NAME_SHAPE)
    before = _snapshot(w)
    with pytest.raises(CouldNotValidateError) as e:
        _commit(w, lambda c: c.set_property(f"{P}p", "age", "3"))
    assert e.value.reason == "unreadable" and e.value.items == [("node", f"{P}p", "prop:name")]
    assert _snapshot(w) == before
    _commit(w, lambda c: c.set_property(f"{P}p", "name", "P again"))  # stating it resolves the unreadable item
    assert _props_of(w, f"{P}p")["name"] == "P again" and led.unreadable_items() == []


def test_13_the_allowance_is_recorded_with_the_shape_and_lets_commits_through(w):
    led = w.engine.ledger
    led.enable()
    led.register_shape("names", NAME_SHAPE, allow_unreadable=True)
    assert led.shapes().get("names").allow_unreadable is True
    _commit(w, lambda c: c.create_node(f"{P}p", ["Person"], {"name": "P"}))
    # the property is made unreadable, and a later commit that reaches the node is not refused for it
    _commit(w, lambda c: c.mark_property_unreadable(f"{P}p", "name", "timeout"))
    assert [i["attr"] for i in led.unreadable_items()] == ["prop:name"]
    res = _commit(w, lambda c: c.set_property(f"{P}p", "age", "3"))
    assert res.revision.seq and _props_of(w, f"{P}p") == {"age": "3"}  # the unreadable one has no row


# --------------------------------------------------------------------------- #
# scenario 7: the system's own revisions are never rejected
# --------------------------------------------------------------------------- #


def test_14_an_adoption_of_content_that_breaks_a_shape_is_recorded_and_carries_the_violations(w):
    led = w.engine.ledger
    led.enable()
    led.register_shape("names", NAME_SHAPE)
    # content written outside the ledger (non-strict mode): a Person with no name
    w.engine.create_node(f"{P}outside", labels=["Person"])
    report = w.verify(adopt=True)
    assert report.result == "diverges" and report.adoption_revision is not None
    adoption = led.get_revision(report.adoption_revision.revision_id).info
    assert adoption.kind == "adoption"
    chk = adoption.source["shape_check"]
    assert chk["status"] == "violations" and chk["shape_set_sha256"] == digest_of(("names", NAME_SHAPE, False))
    assert [(v["focus"], v["shape_name"]) for v in chk["violations"]] == [(f"{P}outside", "names")]
    assert w.verify().result == "equal"


# --------------------------------------------------------------------------- #
# scenario 9 and FR-030: the head
# --------------------------------------------------------------------------- #


def test_15_a_commit_pinned_to_a_head_that_moved_is_refused_stale_and_never_validated_against_the_old_one(w):
    led = w.engine.ledger
    _enable_with_edge_shape(w)
    old_head = led.head().revision_id
    _commit(w, _conforming_edge)
    before = _snapshot(w)
    cs = Changeset(actor="user:bob", actor_type="human", expected_head=old_head)
    _conforming_edge(cs, f"{P}a2", f"{P}b2")
    with pytest.raises(StaleHeadError) as e:
        led.commit(cs)
    assert e.value.current_head == before["head"]
    assert _snapshot(w) == before


def test_16_a_writer_that_loses_the_race_is_checked_again_against_the_head_that_won_and_is_then_refused(w):
    """Two writers at head H. The first check passes at H (t is a B). Before the commit lands, another writer commits
    a change that makes t a Wrong. The server refuses the stale commit; the retry is checked against the new head, where
    the edge now ends at a Wrong, and is rejected as a violation. Recorded on the strength of the first check it would
    have broken the shape."""
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: (c.create_node(f"{P}t", ["B"]), c.create_node(f"{P}a", ["A"])))
    led.register_shape("edges", EDGE_SHAPE)
    before_race = _snapshot(w)

    # the other writer is another session: its own connection, so it is not inside this one's open transaction
    from iris_vector_graph import IRISGraphEngine

    conn2 = alt.connect()
    other_led = IRISGraphEngine(conn2, namespace=alt.NS, schema_prefix=w.schema).ledger

    real_send = led._send_changeset
    fired = {"n": 0}

    def send(cs, *, kind="changeset", via=None):
        if fired["n"] == 0:
            fired["n"] = 1
            # the other writer: no edge ties t to anything yet, so taking its class is allowed by the shape
            other = Changeset(actor="user:bob", actor_type="human")
            other.remove_label(f"{P}t", "B")
            other.add_label(f"{P}t", "Wrong")
            other_led._commit_plain(other, "changeset")
        return real_send(cs, kind=kind, via=via)

    led._send_changeset = send
    try:
        with pytest.raises(ShapeViolationError) as e:
            _commit(w, lambda c: c.create_relationship(f"{P}a", "T", f"{P}t"))
    finally:
        led._send_changeset = real_send
        conn2.close()
    assert fired["n"] == 1
    assert [(v.focus, v.value) for v in e.value.report.violations] == [(f"{P}a", f"{P}t")]
    assert w.tables()["edges"] == []  # the edge was never recorded
    after = _snapshot(w)
    assert len(after["history"]) == len(before_race["history"]) + 1  # the other writer's commit, and only it


def test_17_two_writers_at_one_head_exactly_one_wins_and_the_loser_retries_checked_against_the_winner(w):
    led = w.engine.ledger
    _enable_with_edge_shape(w)
    head = led.head().revision_id

    def commit_at_head(a, b):
        cs = Changeset(actor="user:x", actor_type="human", expected_head=head)
        _conforming_edge(cs, a, b)
        return led.commit(cs)

    first = commit_at_head(f"{P}a1", f"{P}b1")
    with pytest.raises(StaleHeadError):
        commit_at_head(f"{P}a2", f"{P}b2")
    assert (f"{P}a2", "") not in w.tables()["nodes"]
    # retried at the new head, it is checked again and recorded
    cs = Changeset(actor="user:x", actor_type="human", expected_head=first.revision.revision_id)
    _conforming_edge(cs, f"{P}a2", f"{P}b2")
    assert led.commit(cs).validation.conforms


# --------------------------------------------------------------------------- #
# the transaction the digest is written in
# --------------------------------------------------------------------------- #


def test_18_a_rejected_commit_inside_the_callers_transaction_leaves_the_callers_earlier_work_alone(w):
    led = w.engine.ledger
    _enable_with_edge_shape(w)
    conn = w.engine.conn
    cur = conn.cursor()
    cur.execute("START TRANSACTION")
    try:
        _commit(w, lambda c: c.create_node(f"{P}mine", ["Free"]))  # no shape touches it: joins the transaction
        with pytest.raises(ShapeViolationError):
            _commit(w, lambda c: (c.create_node(f"{P}x", ["A"]), c.create_node(f"{P}y", ["Wrong"]),
                                  c.create_relationship(f"{P}x", "T", f"{P}y")))
        cur.execute("ROLLBACK")  # the caller takes everything back
    finally:
        cur.close()
    assert w.tables()["nodes"] == []
    assert led.head().seq == led.history(limit=10_000).revisions[-1].seq


# --------------------------------------------------------------------------- #
# SC-009: the gate over 200 changesets
# --------------------------------------------------------------------------- #


def test_19_over_200_changesets_no_violating_one_is_recorded_and_no_conforming_one_is_refused(w):
    led = w.engine.ledger
    _enable_with_edge_shape(w)
    # 50 existing conforming edges, so the one-end-changed way has something to break
    for i in range(50):
        _commit(w, lambda c, i=i: _conforming_edge(c, f"{P}ea{i}", f"{P}eb{i}"))
    conforming = violating = recorded_bad = refused_good = 0
    for i in range(100):  # half conforming
        try:
            _commit(w, lambda c, i=i: _conforming_edge(c, f"{P}ga{i}", f"{P}gb{i}"))
            conforming += 1
        except Exception:  # noqa: BLE001 - counted, then asserted
            refused_good += 1
    before = _snapshot(w)
    for i in range(50):  # the direct way: an edge to the wrong class
        def direct(c, i=i):
            c.create_node(f"{P}va{i}", ["A"])
            c.create_node(f"{P}vb{i}", ["Wrong"])
            c.create_relationship(f"{P}va{i}", "T", f"{P}vb{i}")

        try:
            _commit(w, direct)
            recorded_bad += 1
        except ShapeViolationError:
            violating += 1
    for i in range(50):  # the one-end-changed way: take the class from the target of an existing edge
        try:
            _commit(w, lambda c, i=i: c.remove_label(f"{P}eb{i}", "B"))
            recorded_bad += 1
        except ShapeViolationError:
            violating += 1
    assert (conforming, refused_good) == (100, 0)
    assert (violating, recorded_bad) == (100, 0)
    after = _snapshot(w)
    assert after == before  # every rejection left head, history, statistics, flag and tables as they were
    assert all((f"{P}eb{i}", "B", "") in after["tables"]["labels"] for i in range(50))
    assert w.verify().ok


def test_20_the_cost_of_a_commit_with_no_shape_registered_is_one_probe(w):
    """Measured, then ceilinged: spec 265 SC-005 allows a median overhead of 25% over 4.7.2 for the same changeset. The
    probe is one indexed SELECT TOP 1; the ceiling here is a generous absolute one so a slow machine does not fail
    it, and the measured numbers are printed for the report."""
    import statistics
    import time

    led = w.engine.ledger
    led.enable()
    probe = led._shape_reader()

    def timed_commit(i):
        cs = Changeset(actor="user:t", actor_type="human")
        cs.create_node(f"{P}c{i}", ["A"], {"k": "v"})
        t0 = time.perf_counter()
        led.commit(cs)
        return (time.perf_counter() - t0) * 1000

    def timed_plain(i):
        cs = Changeset(actor="user:t", actor_type="human")
        cs.create_node(f"{P}p{i}", ["A"], {"k": "v"})
        t0 = time.perf_counter()
        led._commit_plain(cs, "changeset")
        return (time.perf_counter() - t0) * 1000

    for i in range(5):  # warm
        timed_commit(1000 + i)
        timed_plain(1000 + i)
    gated = [timed_commit(i) for i in range(40)]
    plain = [timed_plain(i) for i in range(40)]
    t0 = time.perf_counter()
    for _ in range(40):
        assert probe.has_shapes() is False
    probe_ms = (time.perf_counter() - t0) * 1000 / 40
    print(f"commit median ms: with the probe {statistics.median(gated):.2f}, without {statistics.median(plain):.2f}; "
          f"one probe {probe_ms:.2f}")
    assert probe_ms < 10
    assert statistics.median(gated) <= statistics.median(plain) * 1.25 + 2.0
