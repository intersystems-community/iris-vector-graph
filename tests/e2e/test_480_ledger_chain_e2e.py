"""4.8.0 (spec 265 story 1): the ledger's hash chain, and a `verify()` that names what fails. Live.

Run live on ivg-iris-enterprise (port 31972) against the 4.8.0 classes in a scratch namespace (IVG470RV): 15 passed, in
about 10 seconds. To run it: a scratch namespace for IVG_NAMESPACE (an IVG470* name, made and set up by the gate or by
scripts/dev/make_scratch_namespace.py), and these classes redeployed first, because the commit path and redaction are
ObjectScript:

    Graph.KG.LedgerChain (new), Graph.KG.Ledger, Graph.KG.LedgerRedact

The cases use the world of test_472_ledger_verify_graph_e2e (the same scratch namespace, the ledger reset before and
after each case, ids starting `v472`) and the answers come from what each case built by hand, never from the ledger's own
output: the chain hashes are recomputed here with `iris_vector_graph.ledger.chain` from the stored fields and from record
digests this file computes itself from the records it reads back through SQL.

Tampering is done the way the spec says: a raw write that bypasses the triggers (`%NOTRIGGER`, the globals).
"""

from __future__ import annotations

import hashlib
import json

import pytest

from iris_vector_graph.bulk_loader import BulkLoader
from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger import chain as C
from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.client import CHAIN_CLASS
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"  # the world's id prefix: its reset removes what these cases create


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _commit(w, build, actor="user:ada"):
    cs = Changeset(actor=actor, actor_type="user")
    build(cs)
    return w.engine.ledger.commit(cs).revision


def _build_history(w):
    """Enable (genesis) and three commits. Returns the revisions, oldest first (the genesis included)."""
    led = w.engine.ledger
    genesis = led.enable()
    revs = [genesis]
    revs.append(_commit(w, lambda c: (c.create_node(f"{P}a", ["Thing"], {"k": "1"}), c.create_node(f"{P}b", ["Thing"]))))
    revs.append(_commit(w, lambda c: c.create_relationship(f"{P}a", "KNOWS", f"{P}b", {"w": "2"})))
    revs.append(_commit(w, lambda c: c.set_property(f"{P}a", "k", "3"), actor="user:grace"))
    return revs


def _inspect(w, start=1, limit=500):
    """What the server stores per revision, as the chain check reads it."""
    resp = w.engine.ledger._call_json("Inspect", start, limit, cls=CHAIN_CLASS)
    assert resp["ok"], resp
    return resp["revisions"]


def _python_record_digest(row) -> str:
    """The digest of one record, computed here from a `ledger_records` row: SHA-256 of its canonical JSON (alphabetical
    keys, compact). ASCII ids and values only, which is all these cases use."""
    seq, ordinal, op, kind, eid, attr, prior, prior_null, new, new_null, graph, flags = row[:12]
    rec = {
        "attr": attr or "",
        "entity_id": eid,
        "entity_kind": kind,
        "flags": [f for f in (flags or "").split(",") if f],
        "graph": (graph or None),
        "new": None if int(new_null or 0) else (new or ""),
        "op": op,
        "ordinal": int(ordinal),
        "prior": None if int(prior_null or 0) else (prior or ""),
        "seq": int(seq),
    }
    return hashlib.sha256(json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _recompute_chain(w, revisions_info):
    """{seq: chain hash} recomputed in Python from the revision rows and the records read back through SQL."""
    rows = w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1000000, 1, 100000)")
    by_seq = {}
    for r in rows:
        by_seq.setdefault(int(r[0]), []).append(r)
    prev, out = C.ZERO_HASH, {}
    for e in revisions_info:
        if e["kind"] == "genesis":
            # the genesis records whatever the namespace held (default-graph spellings, non-ASCII text): its records
            # digest is the server's; every revision committed here is recomputed from its records
            records_digest = e["records"]["records_digest"]
        else:
            digests = [_python_record_digest(r) for r in sorted(by_seq.get(e["seq"], []), key=lambda r: int(r[1]))]
            records_digest = C.records_digest(digests)
        h = C.chain_hash(
            prev, e["seq"], e["kind"], e["committed_ms"], e["actor"], e["actor_type"], e["conn_user"], e["op_count"],
            (e["chain"] or {}).get("state_root", ""), records_digest,
        )
        out[e["seq"]] = h
        prev = h
    return out


def _strip_chain(w):
    """Make the ledger look as 4.7.x left it: no chain, no record digests."""
    native = w.native
    native.kill("^IVG.Ledger", "chain")
    native.kill("^IVG.Ledger", "rd")
    native.kill("^IVG.Ledger", "sealed")
    native.kill("^IVG.Ledger", "meta", "chained")


# --------------------------------------------------------------------------- #
# an untouched ledger
# --------------------------------------------------------------------------- #


def test_1_an_untouched_ledger_passes_and_its_hashes_are_the_ones_computed_here(w):
    revs = _build_history(w)
    report = w.verify()
    assert (report.result, report.differences) == ("equal", [])
    assert report.chain.intact and report.chain.failures == [] and report.ok
    assert report.chain.revisions_checked == len(revs) == 4
    assert report.chain.original_from == 1 and report.chain.sealed_through is None

    stored = _inspect(w)
    want = _recompute_chain(w, stored)  # from the rows and records, not from the server's own digests
    assert {e["seq"]: e["chain"]["hash"] for e in stored} == want
    assert [e["chain"]["prev"] for e in stored] == [C.ZERO_HASH] + [want[s] for s in (1, 2, 3)]
    assert report.chain.head_hash == want[4] == w.engine.ledger.anchor().hash
    assert w.engine.ledger.head().chain_hash == want[4]


def test_2_verify_writes_nothing_the_chain_covers(w):
    _build_history(w)
    first = _inspect(w)
    w.verify()
    w.verify()
    assert _inspect(w) == first


# --------------------------------------------------------------------------- #
# tampering
# --------------------------------------------------------------------------- #


def test_3_a_stored_digest_that_no_longer_matches_its_record_names_the_revision_and_the_record(w):
    revs = _build_history(w)
    target = revs[2]  # the commit that created the relationship: one record
    stored = {e["seq"]: e for e in _inspect(w)}
    assert stored[target.seq]["op_count"] >= 1
    original = w.native.get("^IVG.Ledger", "rd", target.seq, 1)
    w.native.set("f" * 64, "^IVG.Ledger", "rd", target.seq, 1)

    report = w.verify()
    assert not report.chain.intact and not report.ok
    [f] = [f for f in report.chain.failures if f.kind == "record_digest_mismatch"]
    assert (f.seq, f.revision_id, f.ordinal) == (target.seq, target.revision_id, 1)
    assert f.expected == "f" * 64 and f.found == original  # the record still hashes to what it did


def _edit_record(w, seq, ordinal, element, text):
    """Change one element (1-based) of a stored record, outside the ledger. The Native API reads a $LIST as bytes
    (`getBytes`; `get` gives a str) and `iris.IRISList` decodes and re-encodes it, as test_460_r311_trust_boundary does."""
    import iris

    rec = iris.IRISList(w.native.getBytes("^IVG.Ledger", "rec", seq, ordinal))
    rec.set(element, text)
    w.native.set(rec.getBuffer(), "^IVG.Ledger", "rec", seq, ordinal)


def test_4_a_record_edited_after_commit_names_the_revision_and_the_record(w):
    revs = _build_history(w)
    target = revs[3]  # the commit that set k: record 1 is set_prop, its new value the 6th element ("S3")
    _edit_record(w, target.seq, 1, 6, "S999")

    report = w.verify()
    fails = [f for f in report.chain.failures if f.kind == "record_digest_mismatch"]
    assert [(f.seq, f.ordinal) for f in fails] == [(target.seq, 1)]
    assert not report.ok
    # the store finding is separate: the replay now says 999 where the table says 3
    assert report.result == "diverges"


def test_5_a_chained_field_edited_after_commit_names_the_revision(w):
    revs = _build_history(w)
    w.sql(f"UPDATE %NOTRIGGER {w.schema}.ledger_revisions SET actor = ? WHERE seq = ?", ["mallory", revs[2].seq])
    w.conn.commit()
    report = w.verify()
    assert [(f.kind, f.seq) for f in report.chain.failures] == [("revision_altered", revs[2].seq)]
    assert report.chain.failures[0].revision_id == revs[2].revision_id
    assert report.result == "equal"  # a different finding from the store's


def test_6_the_free_text_a_redaction_clears_is_not_chained(w):
    revs = _build_history(w)
    w.sql(f"UPDATE %NOTRIGGER {w.schema}.ledger_revisions SET message = ?, correlation_id = ? WHERE seq = ?",
          ["rewritten", "other", revs[2].seq])
    w.conn.commit()
    assert w.verify().ok


def test_7_a_revision_removed_from_the_middle_names_the_gap(w):
    revs = _build_history(w)
    w.sql(f"DELETE %NOTRIGGER FROM {w.schema}.ledger_revisions WHERE seq = ?", [revs[1].seq])
    w.conn.commit()
    report = w.verify()
    assert [(f.kind, f.seq) for f in report.chain.failures] == [("missing_revision", revs[1].seq)]


def test_8_a_revision_inserted_beyond_the_head_is_extra(w):
    revs = _build_history(w)
    head = revs[-1].seq
    w.sql(
        f"INSERT INTO {w.schema}.ledger_revisions (seq, revision_id, kind, actor, actor_type, committed_ms, op_count) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [head + 1, "x" * 32, "changeset", "mallory", "user", 1, 0],
    )
    w.conn.commit()
    report = w.verify()
    assert [(f.kind, f.seq) for f in report.chain.failures] == [("extra_revision", head + 1)]


def test_9_an_anchor_taken_earlier_finds_a_tail_that_was_cut_off(w):
    revs = _build_history(w)
    anchor = w.engine.ledger.anchor()
    assert (anchor.seq, anchor.hash) == (revs[-1].seq, w.engine.ledger.head().chain_hash)
    assert w.verify(anchor=anchor).ok
    # cut the last revision off, consistently: its row, its records, its chain entry, and the head pointer
    last = revs[-1].seq
    w.sql(f"DELETE %NOTRIGGER FROM {w.schema}.ledger_revisions WHERE seq = ?", [last])
    w.conn.commit()
    w.native.kill("^IVG.Ledger", "rec", last)
    w.native.kill("^IVG.Ledger", "rd", last)
    w.native.kill("^IVG.Ledger", "chain", last)
    w.native.set(last - 1, "^IVG.Ledger", "head")
    assert w.verify().chain.intact  # on its own the shorter history is consistent
    report = w.verify(anchor=anchor)
    assert [(f.kind, f.seq) for f in report.chain.failures] == [("anchor_beyond_head", last)]


# --------------------------------------------------------------------------- #
# a bulk-loaded graph
# --------------------------------------------------------------------------- #


def test_10_a_bulk_loaded_graph_enables_and_verifies_equal_with_the_chain_intact(w):
    edges = [
        (f"{P}c1", "R480", f"{P}c2", {"w": 1.25, "n": 2}),
        (f"{P}c2", "R480", f"{P}c3", {"w": 0.5}),
        (f"{P}c3", "R480", f"{P}c1", None),
    ]
    try:
        stats = BulkLoader(w.conn, schema=w.schema).load_edges(edges, use_noindex=True, skip_existing=False)
        assert stats["edges"] == 3 and stats["noindex"] is True
        w.engine.ledger.enable()
        report = w.verify()
        assert (report.result, report.differences) == ("equal", [])
        assert report.chain.intact and report.ok
    finally:
        BulkLoader(w.conn, schema=w.schema).rebuild_all_indices()  # so the reset's DELETEs see the rows


# --------------------------------------------------------------------------- #
# a ledger from before 4.8.0
# --------------------------------------------------------------------------- #


def test_11_a_ledger_without_a_chain_is_unsealed_until_it_is_sealed_once(w):
    revs = _build_history(w)
    before = {r.seq: r.revision_id for r in revs}
    _strip_chain(w)

    report = w.verify()
    assert report.result == "equal"
    assert report.chain.status == "unsealed" and not report.chain.intact and not report.ok

    sealed = w.engine.ledger.seal()
    assert sealed.created and sealed.sealed_through == 4 and sealed.seal_seq == 5
    assert sealed.revision.kind == "seal" and sealed.revision.seq == 5

    report = w.verify()
    assert report.ok and report.chain.revisions_checked == 5
    assert report.chain.sealed_through == 4 and report.chain.original_from == 5
    # the seal rewrote no earlier revision: same ids, same records
    assert {r.seq: r.revision_id for r in w.engine.ledger.history(limit=50).revisions if r.seq <= 4} == before

    again = w.engine.ledger.seal()
    assert not again.created and again.seal_seq == 5
    assert w.engine.ledger.head().seq == 5  # idempotent: no second seal revision


def test_12_the_first_commit_on_a_ledger_without_a_chain_seals_it_in_the_same_transaction(w):
    _build_history(w)
    _strip_chain(w)
    rev = _commit(w, lambda c: c.create_node(f"{P}z", ["Thing"]))
    kinds = [(r.seq, r.kind) for r in sorted(w.engine.ledger.history(limit=50).revisions, key=lambda r: r.seq)]
    assert kinds == [(1, "genesis"), (2, "changeset"), (3, "changeset"), (4, "changeset"), (5, "seal"), (6, "changeset")]
    assert rev.seq == 6
    report = w.verify()
    assert report.ok and report.chain.sealed_through == 4 and report.chain.original_from == 5


def test_13_a_sealed_ledgers_hashes_are_the_ones_computed_here(w):
    _build_history(w)
    _strip_chain(w)
    w.engine.ledger.seal()
    stored = _inspect(w)
    assert {e["seq"]: e["chain"]["hash"] for e in stored} == _recompute_chain(w, stored)


# --------------------------------------------------------------------------- #
# redaction leaves the chain alone
# --------------------------------------------------------------------------- #


def test_14_redacting_a_tenant_changes_no_chain_hash_and_verify_stays_equal(w):
    led = w.engine.ledger
    led.enable()
    _commit(w, lambda c: (c.create_node(f"{P}t1|a", ["Person"], {"name": "x"}), c.create_node(f"{P}t1|b", ["Person"])))
    _commit(w, lambda c: c.create_node(f"{P}t2|a", ["Person"], {"name": "y"}), actor="user:grace")
    _commit(w, lambda c: c.create_relationship(f"{P}t1|a", "KNOWS", f"{P}t1|b"))
    before = {e["seq"]: (e["chain"]["hash"], e["chain"]["records_digest"]) for e in _inspect(w)}
    digests_before = {(e["seq"], o): w.native.get("^IVG.Ledger", "rd", e["seq"], o)
                      for e in _inspect(w) for o in range(1, e["op_count"] + 1)}
    assert w.verify().ok

    w.engine.delete_nodes_by_prefix(f"{P}t1|")  # erase the live rows first (redaction refuses a live target)
    receipt = led.redact(None, prefix=f"{P}t1")
    assert receipt.complete and receipt.records_tombstoned > 0

    after = {e["seq"]: (e["chain"]["hash"], e["chain"]["records_digest"]) for e in _inspect(w)}
    for seq, link in before.items():
        assert after[seq] == link, f"revision {seq}'s chain hash changed with the redaction"
    for (seq, o), digest in digests_before.items():
        assert w.native.get("^IVG.Ledger", "rd", seq, o) == digest, f"record {seq}/{o}'s digest changed"
    assert max(after) == max(before) + 1  # the redaction is itself a revision, and it is chained

    report = w.verify()
    assert (report.result, report.differences) == ("equal", [])
    assert report.chain.intact and report.ok


# --------------------------------------------------------------------------- #
# the state root of a revision
# --------------------------------------------------------------------------- #


def test_15_the_state_root_of_a_revision_is_the_root_of_the_hand_kept_state_and_of_its_export(w, tmp_path):
    from iris_vector_graph.ledger.export import export_ndjson

    led = w.engine.ledger
    led.enable()
    rev = _commit(
        w,
        lambda c: (
            c.create_node(f"{P}a", ["Thing"], {"k": "v", "e": ""}),
            c.create_node(f"{P}b", ["Thing", "Other"]),
            c.create_relationship(f"{P}a", "KNOWS", f"{P}b", {"w": "2"}),
        ),
    )
    root = led.state_root(rev.revision_id)

    # the hand-kept state of the nodes and relationship this case created, taken out of the whole reconstruction
    state = led.reconstruct(rev.revision_id)
    mine = {i: ns for i, ns in state.blind_nodes().items() if i.startswith(P)}
    assert {i: (sorted(ns.labels), dict(ns.props)) for i, ns in mine.items()} == {
        f"{P}a": (["Thing"], {"k": "v", "e": ""}),
        f"{P}b": (["Other", "Thing"], {}),
    }
    hand = SR.state_root_hex(
        {f"{P}a": (["Thing"], {"k": "v", "e": ""}), f"{P}b": (["Thing", "Other"], {})},
        {(f"{P}a", "KNOWS", f"{P}b", None): {"w": "2"}},
    )
    state.nodes = {i: n for i, n in state.nodes.items() if i.startswith(P)}
    state.graph_nodes = {}
    state.statements = {s: st for s, st in state.statements.items() if st.s.startswith(P)}
    assert SR.state_root_of(state) == hand

    # and the whole root equals the root of the export file of the same revision, read as a tool outside IVG reads it
    path = str(tmp_path / "g.ndjson")
    full = led.reconstruct(rev.revision_id)
    export_ndjson(full, path)
    assert SR.state_root_from_export(path) == root
