"""4.8.0 (spec 265 story 7): the history stays append-only, and redaction says what it touched. Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470AP-style name made by scripts/dev/make_scratch_namespace.py) with
these classes redeployed after any change to them, because the commit path, the seal and the redaction are ObjectScript:

    Graph.KG.LedgerChain, Graph.KG.LedgerRedact, Graph.KG.Ledger

Reuses the world of test_472_ledger_verify_graph_e2e (the ledger reset before and after each case, ids starting `v472`).
The answers come from what each case built by hand and from a snapshot of the history taken before each attempt: every
refusal is followed by a read of the stored state, not by the message of the error.

Tampering goes around the triggers the way an administrator could (`%NOTRIGGER`, the globals); the chain and the redaction
account are what must notice.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger.client import CHAIN_CLASS
from iris_vector_graph.ledger.errors import LedgerError
from iris_vector_graph.schema_name import schema_package
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"

COLUMNS = (
    "seq", "revision_id", "parent_id", "kind", "actor", "actor_type", "conn_user", "committed_ms", "message", "source",
    "correlation_id", "idempotency_key", "op_count", "stmt_first", "stmt_last", "obs_instance", "obs_connection",
    "obs_read_ms",
)
#: What a redaction may empty (and nothing else may change, to NULL or to anything).
FREE_TEXT = ("message", "source", "correlation_id", "idempotency_key", "obs_instance", "obs_connection", "obs_read_ms")
#: A value of the column's type that no revision holds.
OTHER = {
    "seq": 9999, "revision_id": "z" * 32, "parent_id": "y" * 32, "kind": "redaction", "actor": "mallory", "actor_type": "user",
    "conn_user": "mallory", "committed_ms": 1, "message": "rewritten", "source": "{}", "correlation_id": "other",
    "idempotency_key": "other", "op_count": 77, "stmt_first": 5, "stmt_last": 6, "obs_instance": "plant-z",
    "obs_connection": '{"kind":"jdbc"}', "obs_read_ms": 1,
}


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _commit(w, build, actor="user:ada", **meta):
    cs = Changeset(actor=actor, actor_type="human", **meta)
    build(cs)
    return w.engine.ledger.commit(cs).revision


def _history(w):
    """Enable, and three commits. Returns the revisions, genesis first."""
    revs = [w.engine.ledger.enable()]
    revs.append(_commit(w, lambda c: (c.create_node(f"{P}a", ["T"], {"k": "1"}), c.create_node(f"{P}b", ["T"])),
                        message="first", correlation_id="c-1"))
    revs.append(_commit(w, lambda c: c.create_relationship(f"{P}a", "KNOWS", f"{P}b", {"w": "2"}), actor="user:grace"))
    revs.append(_commit(w, lambda c: c.set_property(f"{P}a", "k", "3"), message="third",
                        observation={"instance": "plant-a", "connection": {"kind": "native-api", "endpoint": "plant-a-primary"},
                                     "read_ms": 1764000000000}))
    return revs


def _rows(w):
    cols = ", ".join(COLUMNS)
    return w.sql(f"SELECT {cols} FROM {w.schema}.ledger_revisions ORDER BY seq")


def _inspect(w):
    resp = w.engine.ledger._call_json("Inspect", 1, 1000, cls=CHAIN_CLASS)
    assert resp["ok"], resp
    return resp["revisions"]


def _snapshot(w):
    """Everything the history is: the revision rows, the records (tombstones included), their digests and the chain."""
    records = w.sql(f"SELECT * FROM {w.schema}.ledger_records(1, 1000000, 1, 100000)")
    inspected = _inspect(w)
    digests = {
        (e["seq"], o): w.native.get("^IVG.Ledger", "rd", e["seq"], o)
        for e in inspected for o in range(1, e["op_count"] + 1)
    }
    return {
        "rows": _rows(w),
        "records": records,
        "chain": {e["seq"]: e["chain"] for e in inspected},
        "digests": digests,
        "head": w.native.get("^IVG.Ledger", "head"),
    }


def _fails(w, sql, params=None):
    """True when the statement is refused; the connection is left usable."""
    cur = w.conn.cursor()
    try:
        cur.execute(sql, params or [])
    except Exception:
        w.conn.rollback()
        return True
    finally:
        cur.close()
    w.conn.rollback()
    return False


def _lines(lines):
    out = alt.session(lines)
    return dict(re.findall(r"<<(\w+):(.*?):\1>>", out)), out


def _revision_class(w):
    return f"{schema_package(w.schema)}.LedgerRevision"


def _two_tenants(w):
    led = w.engine.ledger
    led.enable()
    for t in ("ta", "tb"):
        _commit(w, lambda c, t=t: (c.create_node(f"{P}{t}|1", ["T"], {"name": f"{t} one"}), c.create_node(f"{P}{t}|2")),
                message=f"load {t}", correlation_id=f"corr-{t}")
    _commit(w, lambda c: c.create_relationship(f"{P}ta|1", "R", f"{P}ta|2", {"w": "1"}))
    _commit(w, lambda c: (c.set_property(f"{P}tb|1", "name", "tb uno"), c.set_property(f"{P}ta|2", "seen", "y")))
    return led


# --------------------------------------------------------------------------- #
# scenario 1: no interface edits or deletes a revision or a record
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("column", COLUMNS)
def test_1_sql_update_of_any_column_of_a_committed_revision_is_refused_and_nothing_changes(w, column):
    revs = _history(w)
    before = _snapshot(w)
    for rev in revs:
        assert _fails(w, f"UPDATE {w.schema}.ledger_revisions SET {column} = ? WHERE seq = ?", [OTHER[column], rev.seq])
    assert _snapshot(w) == before
    if column in FREE_TEXT:
        # the one column set a redaction may empty is still refused outside a redaction, to NULL as well
        assert _fails(w, f"UPDATE {w.schema}.ledger_revisions SET {column} = NULL WHERE seq = ?", [revs[1].seq])
        assert _snapshot(w) == before


def test_1_sql_update_of_every_row_at_once_and_sql_delete_are_refused(w):
    revs = _history(w)
    before = _snapshot(w)
    assert _fails(w, f"UPDATE {w.schema}.ledger_revisions SET actor = 'mallory'")
    assert _fails(w, f"DELETE FROM {w.schema}.ledger_revisions")
    for rev in revs:
        assert _fails(w, f"DELETE FROM {w.schema}.ledger_revisions WHERE seq = ?", [rev.seq])
    assert _fails(w, f"DELETE FROM {w.schema}.ledger_revisions WHERE seq > 1")
    assert _snapshot(w) == before
    assert w.verify().ok


def test_1_a_second_row_for_a_seq_the_ledger_holds_is_refused(w):
    revs = _history(w)
    before = _snapshot(w)
    assert _fails(
        w,
        f"INSERT INTO {w.schema}.ledger_revisions (seq, revision_id, kind, actor, actor_type, committed_ms, op_count) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [revs[1].seq, "x" * 32, "changeset", "mallory", "human", 1, 0],
    )
    assert _snapshot(w) == before


def test_1_object_save_and_object_delete_of_a_committed_revision_are_refused_and_nothing_changes(w):
    revs = _history(w)
    before = _snapshot(w)
    cls = _revision_class(w)
    for rev in revs:
        seq = rev.seq
        got, out = _lines([
            f'set o=##class({cls}).%OpenId({seq})',
            'set o.Message="rewritten"',
            'set sc=o.%Save() write "<<SAVE:",$System.Status.IsError(sc),":SAVE>>",!',
            f'set sc=##class({cls}).%DeleteId({seq}) write "<<DEL:",$System.Status.IsError(sc),":DEL>>",!',
            f'set n=##class({cls}).%New() set n.Seq={seq},n.RevisionId="n{seq}",n.Kind="changeset",n.Actor="m",n.ActorType="human",n.CommittedMs=1',
            'set sc=n.%Save() write "<<NEW:",$System.Status.IsError(sc),":NEW>>",!',
        ])
        assert got == {"SAVE": "1", "DEL": "1", "NEW": "1"}, out
    assert _snapshot(w) == before


def test_1_the_records_have_no_sql_write_path(w):
    _history(w)
    before = _snapshot(w)
    assert _fails(w, f"DELETE FROM {w.schema}.ledger_records(1, 10, 1, 100)")
    assert _fails(w, f"UPDATE {w.schema}.ledger_records(1, 10, 1, 100) SET op = 'x'")
    assert _fails(w, f"INSERT INTO {w.schema}.ledger_records(1, 10, 1, 100) (seq, ordinal) VALUES (9, 9)")
    assert _snapshot(w) == before


def test_1_a_revision_a_redaction_cleared_is_as_immutable_as_one_it_did_not(w):
    led = _two_tenants(w)
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    led.redact(None, prefix=f"{P}tb")
    before = _snapshot(w)
    for seq in (2, 3, 4, 5, 6):
        for column in COLUMNS:
            assert _fails(w, f"UPDATE {w.schema}.ledger_revisions SET {column} = ? WHERE seq = ?", [OTHER[column], seq])
        assert _fails(w, f"UPDATE {w.schema}.ledger_revisions SET message = NULL WHERE seq = ?", [seq])
        assert _fails(w, f"DELETE FROM {w.schema}.ledger_revisions WHERE seq = ?", [seq])
    assert _snapshot(w) == before


# --------------------------------------------------------------------------- #
# the history says when it was edited out of band
# --------------------------------------------------------------------------- #


def test_2_a_stored_chain_hash_edited_in_place_names_the_revision(w):
    revs = _history(w)
    seq = revs[2].seq
    # the entry is a $LIST (prev, hash, state root, records digest): put another hash in its second element
    _lines([f'set e=^IVG.Ledger("chain",{seq}) set $list(e,2)="{"a" * 64}" set ^IVG.Ledger("chain",{seq})=e'])
    report = w.verify()
    kinds = sorted((f.kind, f.seq) for f in report.chain.failures)
    assert ("revision_altered", seq) in kinds, kinds
    assert not report.chain.intact and not report.ok


def test_2_a_stored_record_digest_removed_names_the_record(w):
    revs = _history(w)
    w.native.kill("^IVG.Ledger", "rd", revs[1].seq, 2)
    report = w.verify()
    assert [(f.kind, f.seq, f.ordinal) for f in report.chain.failures] == [("record_digest_missing", revs[1].seq, 2)]
    assert not report.ok


def test_2_a_record_removed_from_the_middle_of_a_revision_names_the_revision(w):
    revs = _history(w)
    w.native.kill("^IVG.Ledger", "rec", revs[1].seq, 2)
    w.native.kill("^IVG.Ledger", "rd", revs[1].seq, 2)
    report = w.verify()
    assert any(f.kind == "missing_record" and f.seq == revs[1].seq for f in report.chain.failures), report.chain.failures
    assert not report.ok


def test_2_the_commit_time_edited_on_two_revisions_names_both(w):
    revs = _history(w)
    a, b = revs[1], revs[2]
    ra = w.sql(f"SELECT committed_ms FROM {w.schema}.ledger_revisions WHERE seq = ?", [a.seq])[0][0]
    rb = w.sql(f"SELECT committed_ms FROM {w.schema}.ledger_revisions WHERE seq = ?", [b.seq])[0][0]
    for seq, ms in ((a.seq, ra + 1000), (b.seq, rb + 2000)):
        w.sql(f"UPDATE %NOTRIGGER {w.schema}.ledger_revisions SET committed_ms = ? WHERE seq = ?", [ms, seq])
    w.conn.commit()
    report = w.verify()
    assert {f.seq for f in report.chain.failures if f.kind == "revision_altered"} == {a.seq, b.seq}
    assert not report.ok


def test_2_a_tombstone_written_with_the_digest_the_record_had_leaves_the_chain_intact_and_is_found_by_the_account(w):
    revs = _history(w)
    seq = revs[3].seq  # set k = 3 on a: one record
    _lines([
        f'set r=^IVG.Ledger("rec",{seq},1)',
        f'set ^IVG.Ledger("rec",{seq},1)=$lb("redacted",^IVG.Ledger("rd",{seq},1),$lg(r,8),$lg(r,1),$lg(r,2))',
    ])
    report = w.verify()
    assert report.chain.intact, "the digest is the one the record had: the chain cannot see it"
    assert not report.redactions.ok
    [f] = report.redactions.failures
    assert (f.kind, f.seq, f.ordinal, f.found, f.expected) == ("tombstone_unaccounted", seq, 1, "1", "0")
    assert not report.ok
    assert report.roots.status == "mismatch", "the recorded root of that revision no longer replays: a second, independent finding"


def test_2_a_redacted_record_written_back_is_found_by_the_account(w):
    led = _two_tenants(w)
    # keep the record of tenant B's first node as the commit wrote it
    got, _ = _lines(['write "<<REC:",$listtostring(^IVG.Ledger("rec",3,1),"~"),":REC>>",!'])
    original = got["REC"]
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    led.redact(None, prefix=f"{P}tb")
    assert led.verify().ok
    parts = original.split("~")
    # put it back as a list: op, kind, id, attr, prior, new, graph, flags
    _lines([
        'set l=""',
        *[f'set l=l_$lb("{p}")' for p in parts],
        'set ^IVG.Ledger("rec",3,1)=l',
    ])
    report = led.verify()
    assert any(f.kind == "redaction_undone" and f.seq == 3 for f in report.redactions.failures), report.redactions.failures
    assert not report.ok


def _own_records(w, prefix):
    """{seq: how many records name an entity whose id starts with prefix}, counted from the stored records."""
    out = {}
    for r in w.sql(f"SELECT seq, entity_id FROM {w.schema}.ledger_records(1, 1000000, 1, 100000)"):
        if str(r[1]).startswith(prefix):
            out[int(r[0])] = out.get(int(r[0]), 0) + 1
    return out


# --------------------------------------------------------------------------- #
# scenarios 2 to 7: a redaction
# --------------------------------------------------------------------------- #


def test_3_a_redaction_changes_no_chain_hash_no_digest_and_only_the_free_text_of_the_revisions_it_touched(w):
    led = _two_tenants(w)
    own = _own_records(w, f"{P}tb|")
    before = _snapshot(w)
    anchor = led.anchor()
    assert led.verify().ok
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    receipt = led.redact(None, prefix=f"{P}tb")
    assert receipt.complete and receipt.records_tombstoned > 0
    after = _snapshot(w)

    # scenario 2 and 7: no chain hash and no record digest changed; the redaction is one more chained revision
    assert {s: after["chain"][s] for s in before["chain"]} == before["chain"]
    assert {k: after["digests"][k] for k in before["digests"]} == before["digests"]
    assert max(after["chain"]) == max(before["chain"]) + 1 and after["chain"][max(after["chain"])]["hash"]
    assert int(after["head"]) == int(before["head"]) + 1

    # the revision rows: every column is what it was, but the free text of the revisions the redaction touched
    touched = {int(x) for x in receipt.revision_seqs}
    assert touched == set(own) == {3, 5}, "tenant B's load and its rename"
    old_by_seq = {r[0]: r for r in before["rows"]}
    new_by_seq = {r[0]: r for r in after["rows"]}
    free = {COLUMNS.index(c) for c in FREE_TEXT}
    for seq, old in old_by_seq.items():
        new = new_by_seq[seq]
        for i, (a, b) in enumerate(zip(old, new)):
            if seq in touched and i in free:
                assert b in (None, ""), f"revision {seq} still holds {COLUMNS[i]}={b!r}"
            else:
                assert a == b, f"revision {seq} column {COLUMNS[i]} changed: {a!r} -> {b!r}"

    # the anchor taken before still finds its hash where it was
    report = led.verify(anchor=anchor)
    assert report.chain.intact and report.ok, report.chain.failures


def test_4_the_redaction_revision_says_which_revisions_it_touched_and_how_many_records_in_each(w):
    led = _two_tenants(w)
    own = _own_records(w, f"{P}tb|")
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    receipt = led.redact(None, prefix=f"{P}tb")
    seq = led.head().seq
    assert led.head().kind == "redaction"
    rows = w.sql(f"SELECT op, entity_kind, entity_id, attr, new FROM {w.schema}.ledger_records({seq}, {seq}, 1, 1000)")
    accounts = {int(r[2]): int(r[4]) for r in rows if r[0] == "redact" and r[1] == "revision" and not r[3]}
    # what the history now holds as tombstones, counted from the stored records, not from the receipt
    tomb = {}
    for r in w.sql(f"SELECT seq, op FROM {w.schema}.ledger_records(1, {seq}, 1, 100000)"):
        if r[1] == "redacted":
            tomb[int(r[0])] = tomb.get(int(r[0]), 0) + 1
    assert accounts == tomb == own, (accounts, tomb, own)
    assert sum(accounts.values()) == receipt.records_tombstoned
    # and it holds nothing of the content
    blob = repr(w.sql(f"SELECT * FROM {w.schema}.ledger_records({seq}, {seq}, 1, 1000)"))
    assert "tb one" not in blob and "tb uno" not in blob


def test_5_after_a_redaction_verify_says_chain_intact_store_equal_account_ok_and_names_the_roots_it_cannot_recompute(w):
    led = _two_tenants(w)
    own = _own_records(w, f"{P}tb|")
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    led.redact(None, prefix=f"{P}tb")
    report = led.verify()
    assert report.chain.intact and report.result == "equal" and report.differences == []
    assert report.redactions.ok and report.redactions.tombstones == sum(own.values()) and report.redactions.redaction_revisions == [led.head().seq]
    assert report.roots.status == "ok" and report.roots.failures == []
    assert report.roots.redacted == [3, 4, 5], "the roots of the states that held tenant B's nodes; not a pass, not a failure"
    assert report.ok


def test_6_the_roots_of_revisions_after_the_redaction_recompute_and_pass(w):
    led = _two_tenants(w)
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    led.redact(None, prefix=f"{P}tb")
    after = [
        _commit(w, lambda c: c.set_property(f"{P}ta|1", "name", "ta uno")),
        _commit(w, lambda c: c.create_node(f"{P}ta|3", ["T"])),
    ]
    report = led.verify()
    assert report.ok and report.roots.status == "ok"
    assert report.roots.redacted == [3, 4, 5], "revisions after the redaction add none"
    assert all(x.state_root for x in after), "each commit after the redaction recorded a root"
    assert report.roots.checked == led.head().seq


def test_7_the_redaction_revision_names_the_revisions_whose_roots_it_made_unrecomputable(w):
    led = _two_tenants(w)
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    led.redact(None, prefix=f"{P}tb")
    seq = led.head().seq
    rows = w.sql(f"SELECT op, entity_kind, entity_id, attr, new FROM {w.schema}.ledger_records({seq}, {seq}, 1, 1000)")
    assert [(r[2], r[4]) for r in rows if r[0] == "redact" and r[3] == "state_root"] == [("3", "5")]


# --------------------------------------------------------------------------- #
# a chain that has lost an entry is damaged, not unsealed
# --------------------------------------------------------------------------- #


def _damage_the_head(w):
    head = int(w.native.get("^IVG.Ledger", "head"))
    w.native.kill("^IVG.Ledger", "chain", head)
    return head


def test_8_a_commit_on_a_chain_that_lost_its_head_entry_is_refused_and_does_not_seal_over_the_damage(w):
    _history(w)
    head = _damage_the_head(w)
    before = _snapshot(w)
    tables = w.tables()
    cs = Changeset(actor="user:ada", actor_type="human")
    cs.create_node(f"{P}c", ["T"])
    with pytest.raises(LedgerError):
        w.engine.ledger.commit(cs)
    assert _snapshot(w) == before, "nothing was written, and no chain entry was recomputed"
    assert w.tables() == tables
    assert int(w.native.get("^IVG.Ledger", "head")) == head
    assert w.native.get("^IVG.Ledger", "sealed") in (None, "")


def test_8_seal_on_a_chain_that_lost_its_head_entry_is_refused_and_writes_nothing(w):
    _history(w)
    _damage_the_head(w)
    before = _snapshot(w)
    with pytest.raises(LedgerError):
        w.engine.ledger.seal()
    assert _snapshot(w) == before
    assert w.native.get("^IVG.Ledger", "sealed") in (None, "")


def test_8_a_redaction_on_a_chain_that_lost_its_head_entry_is_refused_before_it_tombstones_anything(w):
    led = _two_tenants(w)
    _damage_the_head(w)
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    before = _snapshot(w)
    with pytest.raises(LedgerError):
        led.redact(None, prefix=f"{P}tb")
    assert _snapshot(w) == before
    assert not [r for r in before["records"] if r[2] == "redacted"]


def test_8_verify_names_the_missing_hash_of_the_head(w):
    _history(w)
    head = _damage_the_head(w)
    report = w.verify()
    assert [(f.kind, f.seq) for f in report.chain.failures] == [("missing_chain_hash", head)]
    assert not report.ok


# --------------------------------------------------------------------------- #
# a restore does not lay an archive's history over the one that is there
# --------------------------------------------------------------------------- #


def test_9_a_restore_over_a_ledger_with_history_is_refused_before_it_erases_anything(w, tmp_path):
    _history(w)
    path = str(tmp_path / "ledger.ivgsnap")
    w.engine.save_snapshot(path)
    _commit(w, lambda c: c.create_node(f"{P}later", ["T"]))
    before = _snapshot(w)
    tables = w.tables()
    with pytest.raises(LedgerError) as exc:
        w.engine.restore_snapshot(path)
    assert "history" in str(exc.value).lower()
    assert _snapshot(w) == before
    assert w.tables() == tables
    with pytest.raises(LedgerError):
        w.engine.restore_snapshot(path, merge=True)
    assert _snapshot(w) == before
    assert w.verify().ok


def test_9_a_restore_into_a_database_whose_ledger_is_empty_brings_the_archives_history_back_intact(w, tmp_path):
    revs = _history(w)
    path = str(tmp_path / "ledger.ivgsnap")
    w.engine.save_snapshot(path)
    want = _snapshot(w)
    w.reset()  # the admin reset: no ledger, no graph
    assert w.engine.ledger.meta()["state"] == "never-enabled"
    w.engine.restore_snapshot(path)
    after = _snapshot(w)
    assert after["chain"] == want["chain"] and after["digests"] == want["digests"] and after["rows"] == want["rows"]
    assert w.engine.ledger.head().seq == revs[-1].seq
    report = w.verify()
    assert report.ok and report.chain.intact
