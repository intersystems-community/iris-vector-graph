"""Spec 265 story 1: the ObjectScript that writes the chain says what the Python reference says. No IRIS.

The server code cannot run in a unit test, so these read its source for the properties that matter and that a refactor
could lose quietly: the order and set of facts the hash covers, that every revision path chains, that a redaction keeps
the digest a record had. tests/e2e/test_480_ledger_chain_e2e.py recomputes real chain hashes from the stored fields.
"""

import inspect
import re
from pathlib import Path

from iris_vector_graph.ledger import chain as C

SRC = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG"


def _cls(name: str) -> str:
    return (SRC / f"{name}.cls").read_text(encoding="utf-8")


def _method(src: str, name: str) -> str:
    m = re.search(rf"^(?:Class)?Method {re.escape(name)}\(.*?^\}}", src, re.S | re.M)
    assert m, f"{name} not found"
    return m.group(0)


def test_the_tag_and_the_zero_hash_are_the_pythons():
    src = _cls("LedgerChain")
    assert f'Parameter TAG = "{C.CHAIN_TAG}";' in src
    assert f'Parameter ZERO = "{C.ZERO_HASH}";' in src


def test_chain_hash_covers_the_facts_in_the_documents_order():
    body = _method(_cls("LedgerChain"), "ChainHash")
    enc_args = re.findall(r"\.\.Enc\(([^()]*(?:\([^()]*\))?[^()]*)\)", body)
    got = [a.replace("+", "").replace("..#TAG", "tag") for a in enc_args]
    py = [p for p in inspect.signature(C.chain_hash).parameters]
    want_ps = {
        "tag": "tag", "prev": "pPrev", "seq": "pSeq", "kind": "pKind", "committed_ms": "pMs", "actor": "pActor",
        "actor_type": "pActorType", "conn_user": "pConnUser", "op_count": "pOpCount", "state_root": "pStateRoot",
        "records_digest": "pRecordsDigest",
    }
    assert got == [want_ps["tag"]] + [want_ps[p] for p in py]


def test_enc_hashes_the_utf8_byte_length_not_the_character_count():
    body = _method(_cls("LedgerChain"), "Enc")
    assert '$ZConvert(pText, "O", "UTF8")' in body and "$Length(tBytes)" in body


def test_the_records_digest_rolls_over_the_hex_strings_from_64_zeros():
    src = _cls("LedgerChain")
    for name in ("ChainRevision", "SealInLock", "InspectOne"):
        body = _method(src, name)
        assert "Set tAcc = ..#ZERO" in body and "..Sha256Hex(tAcc _ " in body, name


def test_every_revision_goes_through_write_revision_and_that_chains_it_before_saving_the_row():
    body = _method(_cls("Ledger"), "WriteRevision")
    assert body.index("ChainRevision(") < body.index("%Save()")
    # the row holds exactly the facts the hash was computed from
    assert "ChainRevision(pSeq, pKind, tActor, tActorType, $Username, tNow, +pRecords)" in body
    assert "Set tRev.CommittedMs = tNow" in body and "Set tRev.ConnUser = $Username" in body
    assert "Set tRev.Actor = tActor" in body and "Set tRev.ActorType = tActorType" in body
    assert "Set tRev.OpCount = +pRecords" in body
    # nothing else creates a revision row
    for f in SRC.glob("*.cls"):
        if f.name not in ("Ledger.cls", "LedgerRevision.cls"):
            assert "LedgerRevision).%New()" not in f.read_text(encoding="utf-8"), f.name


def test_a_legacy_ledger_is_sealed_after_the_head_checks_and_before_apply():
    body = _method(_cls("Ledger"), "CommitInTxn")
    stale = body.index("rej_stale_head")
    seal = body.index("NeedsSeal()")
    apply = body.index("ApplyAll(")
    assert stale < seal < apply
    assert body.index("rej_size_limit") < seal  # an empty or oversized changeset does not seal


def test_redaction_seals_first_and_keeps_the_digest_a_record_had():
    redact = _cls("LedgerRedact")
    r = _method(redact, "Redact")
    assert r.index("NeedsSeal()") < r.index("..Batch(")
    t = _method(redact, "Tombstone")
    assert '^IVG.Ledger("rd", pSeq, pOrd)' in t
    assert t.index('^IVG.Ledger("rd"') < t.index("CanonicalRecord")
    assert '(tOp = "seal")' in _method(redact, "Matches")


def test_the_chain_covers_no_text_a_redaction_clears():
    body = _method(_cls("LedgerChain"), "ChainRevision") + _method(_cls("LedgerChain"), "SealInLock")
    chain_calls = re.findall(r"ChainHash\(([^)]*)\)", body)
    assert chain_calls and not any(re.search(r"Message|Source|Correlation|Idempotency|RevisionId", c) for c in chain_calls)


def test_the_chain_stores_live_in_the_ledger_global_so_purge_takes_them():
    src = _cls("LedgerChain")
    for sub in ('"rd"', '"chain"', '"sealed"'):
        assert f"^IVG.Ledger({sub}" in src
    assert "Kill ^IVG.Ledger" in _method(_cls("Ledger"), "PurgeAll")


def test_canonical_record_writes_every_text_field_as_a_string():
    """A relationship's id is stored in the record as a number, and %Set without a type writes that as a JSON number
    (`"entity_id":1`) while the SQL reader, the changeset schema and every outside recomputation say `"1"`. The digest
    would then match nothing but the server's own code. Found by the live e2e (chain hash differs from seq 3)."""
    body = _method(_cls("Ledger"), "CanonicalRecord")
    for field in ("attr", "entity_id", "entity_kind", "graph", "new", "prior"):
        lines = [ln for ln in body.splitlines() if f'tObj.%Set("{field}"' in ln]
        assert lines, field
        for ln in lines:
            for call in re.findall(rf'tObj\.%Set\("{field}",[^}}]*', ln):
                assert '"string")' in call or '"null")' in call, f"{field} is written untyped: {call}"
