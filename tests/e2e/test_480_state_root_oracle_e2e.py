"""4.8.0 (spec 265 FR-009, story 1): the state root and chain head a live ledger records, held to an independent answer.

Needs the scratch namespace IVG470OR (``IVG_NAMESPACE=IVG470OR``, made by ``scripts/dev/make_scratch_namespace.py``, with
this checkout's classes deployed) on the enterprise container. Nothing here asks IVG what the answer should be:

* the expected graph state is a Python model kept beside the commits, one snapshot per revision;
* the expected root of each revision is ``tests/oracle/ledger_state_root.py`` (``hashlib`` only, written from
  ``docs/ledger-state-root.md``) applied to that model;
* the expected chain hash of each revision is the oracle's, from the revision row's chained fields, the oracle's own
  root, and the oracle's digests of the records read back from the ledger.

Two things the note leaves to the reader are read from the stored records here, not taken from IVG's code: the key set
of a record's canonical JSON (attr, entity_id, entity_kind, flags, graph, new, op, ordinal, prior, seq; the note lists
only the text fields and says "as CanonicalRecord writes it") and the spelling of the default graph (a genesis over rows
whose graph_id is '' stores $Char(0), which the SQL view of the records hides and the canonical JSON carries).

Those are compared with what the server stored: the revision rows, the head, the anchor, ``state_root(revision)`` and a
spec 263 export file read by the oracle. A byte of a stored record is then changed outside the ledger and ``verify()``
must name that revision and record.
"""

from __future__ import annotations

import json
import os
import tempfile

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.client import CHAIN_CLASS
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.oracle import ledger_state_root as oracle
from tests.oracle.ledger_state_root import UNREADABLE

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472or_"  # the world's reset removes ids that start v472


# --------------------------------------------------------------------------- #
# the expected graph, kept by hand
# --------------------------------------------------------------------------- #


class Model:
    """What the graph holds, as the construction sees it (docs/ledger-state-root.md: "What is hashed")."""

    def __init__(self):
        self.nodes = {}  # id -> (set of labels | UNREADABLE, {name: value | UNREADABLE}) | UNREADABLE
        self.stmts = {}  # statement id -> [s, p, o, graph, {qualifier: value}]

    def node(self, nid, labels=(), props=None):
        self.nodes[P + nid] = (set(labels), dict(props or {}))

    def prop(self, nid, key, value):
        self.nodes[P + nid][1][key] = value

    def label(self, nid, label):
        self.nodes[P + nid][0].add(label)

    def drop_node(self, nid):
        del self.nodes[P + nid]

    def unreadable_prop(self, nid, key):
        self.nodes[P + nid][1][key] = UNREADABLE

    def unreadable_node(self, nid):
        self.nodes[P + nid] = UNREADABLE

    def rel(self, sid, s, p, o, quals, graph=None):
        self.stmts[sid] = [P + s, p, P + o, graph, dict(quals)]

    def qual(self, sid, key, value):
        self.stmts[sid][4][key] = value

    def drop_rel(self, sid):
        del self.stmts[sid]

    def root(self):
        return oracle.state_root(self.nodes, [tuple(v) for v in self.stmts.values()])


# --------------------------------------------------------------------------- #
# the history
# --------------------------------------------------------------------------- #


class History:
    """Revisions committed through the engine's ledger API, and the root the model gave after each."""

    def __init__(self, w):
        self.w = w
        self.model = Model()
        self.expected_root = {}  # seq -> root the oracle gives for the model after that revision
        self.revisions = {}  # seq -> RevisionInfo
        self.results = {}  # label -> CommitResult
        self.stmt = {}  # label -> statement id the server assigned

    def commit(self, label, build, apply_to_model):
        cs = Changeset(actor="user:ada", actor_type="human")
        build(cs)
        res = self.w.engine.ledger.commit(cs)
        self.results[label] = res
        apply_to_model(self.model, res)
        head = self.w.engine.ledger.head()
        self.expected_root[head.seq] = self.model.root()
        self.revisions[head.seq] = head
        return res


def _preload(w):
    """A graph that exists before the ledger does: four nodes and two statements that share one tuple (parallel
    edges, told apart by ``ekey``). Only a genesis can capture parallel statements; a commit refuses a second one."""
    eng = w.engine
    eng.create_node(P + "alice", labels=["Person"], properties={"name": "Alice", "age": "30"})
    eng.create_node(P + "bob", labels=["Person"], properties={"name": "Bob"})
    eng.create_node(P + "carol")
    eng.create_node(P + "dave")
    for ekey, since in ((0, "2020"), (1, "2021")):
        w.sql(
            f"INSERT INTO {w.schema}.rdf_edges (s, p, o_id, qualifiers, graph_id, ekey) VALUES (?, ?, ?, ?, ?, ?)",
            [P + "alice", "KNOWS", P + "bob", json.dumps({"since": since}), "", ekey],
        )
    w.conn.commit()


def _build(w):
    h = History(w)
    led = w.engine.ledger
    _preload(w)
    m = h.model
    m.node("alice", ["Person"], {"name": "Alice", "age": "30"})
    m.node("bob", ["Person"], {"name": "Bob"})
    m.node("carol")
    m.node("dave")
    genesis = led.enable()
    # the statement ids the genesis assigned, told apart by the `since` qualifier each one's records carry
    by_since = {}
    for r in _records(w).get(genesis.seq, []):
        if r["entity_kind"] == "rel" and r["op"] == "set_qual" and r["attr"] == "since":
            by_since[r["new"]] = r["entity_id"]
    assert sorted(by_since) == ["2020", "2021"], by_since
    h.stmt.update(by_since)
    for since, sid in by_since.items():
        m.rel(sid, "alice", "KNOWS", "bob", {"since": since})
    h.revisions[genesis.seq] = genesis
    h.expected_root[genesis.seq] = m.root()

    def r2(c):
        c.set_property(P + "alice", "age", "31")  # a property changes in a later revision
        c.add_label(P + "bob", "Admin")
        c.set_qualifier(stmt_id=h.stmt["2020"], key="weight", value="0.5")
        c.create_node(P + "erin", ["Person"], {"name": "Erin"})
        c.create_relationship(P + "erin", "LIKES", P + "dave", {"k": "v"})
        c.create_node(P + "frank", ["Person"])

    def m2(m, res):
        m.node("frank", ["Person"])
        m.prop("alice", "age", "31")
        m.label("bob", "Admin")
        m.qual(h.stmt["2020"], "weight", "0.5")
        m.node("erin", ["Person"], {"name": "Erin"})
        [sid] = res.stmt_ids.values()
        h.stmt["erin"] = sid
        m.rel(sid, "erin", "LIKES", "dave", {"k": "v"})

    h.commit("property_change", r2, m2)

    def r3(c):
        c.delete_node(P + "carol")
        c.delete_relationship(stmt_id=h.stmt["erin"])

    def m3(m, res):
        m.drop_node("carol")
        m.drop_rel(h.stmt["erin"])

    h.commit("deletes", r3, m3)

    def r4(c):
        c.mark_property_unreadable(P + "bob", "name", "error")
        c.mark_node_unreadable(P + "frank", "timeout")

    def m4(m, res):
        m.unreadable_prop("bob", "name")
        m.unreadable_node("frank")

    h.commit("unreadable", r4, m4)

    # a changeset that changes nothing: the state is the same however the ledger accounts for it
    before = led.head()

    def r5(c):
        c.set_property(P + "alice", "age", "31")
        c.mark_property_unreadable(P + "bob", "name", "refused")  # already unreadable, a different reason

    res = led.commit(_changeset(r5))
    h.results["no_op"] = res
    h.no_op_head_before = before
    after = led.head()
    if after.seq != before.seq:  # a revision was made: its root must still be the previous one
        h.expected_root[after.seq] = h.model.root()
        h.revisions[after.seq] = after
    return h


def _changeset(build):
    cs = Changeset(actor="user:ada", actor_type="human")
    build(cs)
    return cs


@pytest.fixture(scope="module")
def history(world):  # noqa: F811
    world.reset()
    h = _build(world)
    yield h
    world.reset()


# --------------------------------------------------------------------------- #
# what the server stored, and the independent answer
# --------------------------------------------------------------------------- #


def _inspect(w):
    resp = w.engine.ledger._call_json("Inspect", 1, 500, cls=CHAIN_CLASS)
    assert resp["ok"], resp
    return resp["revisions"]


def _stored_graph(w, seq, ordinal):
    """A record's graph exactly as stored (element 7 of the record list): the SQL view of the ledger answers an empty
    string for the default graph of a genesis over rows whose ``graph_id`` is '' (stored as $Char(0)), but the
    canonical JSON, and so the digest, carries that character."""
    import iris

    graph = iris.IRISList(w.native.getBytes("^IVG.Ledger", "rec", seq, ordinal)).get(7)
    return graph if graph else None


def _records(w):
    """{seq: [record dict, in ordinal order]} read back through SQL, as a record's canonical JSON holds it."""
    rows = w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1000000, 1, 100000)")
    out = {}
    for r in sorted(rows, key=lambda r: (int(r[0]), int(r[1]))):
        seq, ordinal, op, kind, eid, attr, prior, prior_null, new, new_null, graph, flags = r[:12]
        out.setdefault(int(seq), []).append(
            {
                "attr": attr or "",
                "entity_id": eid,
                "entity_kind": kind,
                "flags": [f for f in (flags or "").split(",") if f],
                "graph": _stored_graph(w, int(seq), int(ordinal)),
                "new": None if int(new_null or 0) else (new or ""),
                "op": op,
                "ordinal": int(ordinal),
                "prior": None if int(prior_null or 0) else (prior or ""),
                "seq": int(seq),
            }
        )
    return out


def _oracle_chain(stored, records, roots):
    """{seq: chain hash}: the oracle's, from each revision row's chained fields, the oracle's root and its record digests."""
    prev, out = oracle.ZERO, {}
    for e in stored:
        digests = [oracle.record_digest(r) for r in records.get(e["seq"], [])]
        h = oracle.chain_hash(
            prev=prev,
            seq=e["seq"],
            kind=e["kind"],
            committed_ms=e["committed_ms"],
            actor=e["actor"],
            actor_type=e["actor_type"],
            conn_user=e["conn_user"],
            op_count=e["op_count"],
            state_root_hex=roots[e["seq"]],
            digests=digests,
        )
        out[e["seq"]] = h
        prev = h
    return out


def test_1_every_revisions_recorded_state_root_is_the_oracles_for_the_model(history):
    stored = {e["seq"]: e for e in _inspect(history.w)}
    assert sorted(stored) == sorted(history.expected_root)
    for seq, want in history.expected_root.items():
        assert stored[seq]["chain"]["state_root"] == want, f"revision {seq} ({stored[seq]['kind']})"


def test_2_the_roots_are_not_one_value_repeated(history):
    """Content the oracle can tell apart is told apart: a property change, a delete and an unreadable mark each move it."""
    r = history.expected_root
    seqs = sorted(r)
    distinct = [seqs[0]] + [s for prev, s in zip(seqs, seqs[1:]) if r[s] != r[prev]]
    assert len(distinct) == len(seqs) == 4  # genesis, create and change, deletes, unreadable
    assert r[seqs[0]] != oracle.state_root({}, [])  # the genesis captured a graph that existed before the ledger


def test_3_the_chain_hash_of_every_revision_is_the_oracles_and_the_head_is_the_anchor(history):
    w = history.w
    stored = _inspect(w)
    want = _oracle_chain(stored, _records(w), history.expected_root)
    assert {e["seq"]: e["chain"]["hash"] for e in stored} == want
    assert [e["chain"]["prev"] for e in stored][0] == oracle.ZERO
    head = stored[-1]["seq"]
    anchor = w.engine.ledger.anchor()
    assert (anchor.seq, anchor.hash) == (head, want[head])
    assert w.engine.ledger.head().chain_hash == want[head]


def test_4_state_root_of_a_revision_and_an_export_read_by_the_oracle_agree_with_the_model(history):
    w = history.w
    led = w.engine.ledger
    for seq, rev in history.revisions.items():
        assert led.state_root(rev.revision_id) == history.expected_root[seq], seq
    head = led.head()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "head.ndjson")
        led.export_reconstruction(head.revision_id, path)
        with open(path, encoding="utf-8") as f:
            text = f.read()
    # the head holds unreadable items, so it is an export of version 2: the oracle reads the markers itself
    assert json.loads(text.splitlines()[0])["version"] == 2
    assert oracle.state_root_from_export_text(text) == history.expected_root[head.seq]


def test_5_a_no_op_changeset_leaves_the_root_where_it_was(history):
    w = history.w
    after = w.engine.ledger.head()
    assert history.expected_root[max(history.expected_root)] == history.model.root()
    res = history.results["no_op"]
    # story 6: no revision, the head is where it was, and the call says so
    assert res.unchanged is True
    assert after.seq == history.no_op_head_before.seq == max(history.expected_root)
    stored = {e["seq"]: e for e in _inspect(w)}
    assert stored[after.seq]["chain"]["state_root"] == history.model.root()


def test_6_verify_passes_the_untouched_ledger(history):
    report = history.w.engine.ledger.verify()
    assert report.chain.intact and report.chain.failures == [] and report.ok


def test_7_one_changed_byte_of_a_stored_record_names_the_revision_and_the_record(history):
    import iris

    w = history.w
    records = _records(w)
    # the set_prop of alice.age: its `new` ("31") is the 6th element of the stored record, "S31"
    [(seq, rec)] = [
        (s, r) for s, rs in records.items() for r in rs if r["op"] == "set_prop" and r["attr"] == "age" and s >= 2
    ]
    stored = {e["seq"]: e for e in _inspect(w)}
    honest_digests = [oracle.record_digest(r) for r in records[seq]]
    original = iris.IRISList(w.native.getBytes("^IVG.Ledger", "rec", seq, rec["ordinal"]))
    assert original.get(6) == "S31"
    try:
        tampered = iris.IRISList(w.native.getBytes("^IVG.Ledger", "rec", seq, rec["ordinal"]))
        tampered.set(6, "S32")  # one byte
        w.native.set(tampered.getBuffer(), "^IVG.Ledger", "rec", seq, rec["ordinal"])

        # the oracle, reading what is stored now, no longer reproduces the stored chain hash of that revision
        changed = _records(w)
        assert changed[seq][rec["ordinal"] - 1]["new"] == "32"
        new_digests = [oracle.record_digest(r) for r in changed[seq]]
        assert new_digests != honest_digests
        assert _oracle_chain(_inspect(w), changed, history.expected_root)[seq] != stored[seq]["chain"]["hash"]

        report = w.engine.ledger.verify()
        assert not report.ok and not report.chain.intact
        fails = [f for f in report.chain.failures if f.kind == "record_digest_mismatch"]
        assert [(f.seq, f.revision_id, f.ordinal) for f in fails] == [
            (seq, history.revisions[seq].revision_id, rec["ordinal"])
        ]
        # the digest the chain holds is the one the untouched record had, which is the oracle's
        assert fails[0].expected == honest_digests[rec["ordinal"] - 1]
    finally:
        w.native.set(original.getBuffer(), "^IVG.Ledger", "rec", seq, rec["ordinal"])
    assert w.engine.ledger.verify().chain.intact


@pytest.mark.xfail(
    strict=True,
    reason="finding: deleting statement 2 of two parallel statements removes the live row of statement 1 "
    "(by tuple, the first ekey), so the store and the replay disagree; the root and chain are right, the store is not",
)
def test_8_deleting_one_of_two_parallel_statements_deletes_that_statement_in_the_store(world):  # noqa: F811
    w = world
    w.reset()
    _preload(w)
    led = w.engine.ledger
    led.enable()
    by_since = {
        r["new"]: r["entity_id"]
        for r in _records(w)[1]
        if r["entity_kind"] == "rel" and r["op"] == "set_qual" and r["attr"] == "since"
    }
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.delete_relationship(stmt_id=by_since["2021"])
    led.commit(cs)
    rows = w.sql(f"SELECT qualifiers FROM {w.schema}.rdf_edges WHERE s = ?", [P + "alice"])
    assert [json.loads(r[0]) for r in rows] == [{"since": "2020"}]
    assert led.verify().result == "equal"
