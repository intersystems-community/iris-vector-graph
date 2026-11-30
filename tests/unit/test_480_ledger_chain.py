"""Spec 265 story 1 (IVG 4.8.0): the revision hash chain and what verify() says about it. No IRIS.

The construction (docs/ledger-state-root.md, "The revision chain") is pinned by a golden vector that a second,
independent computation in this file reproduces from the document's text. The checker (`chain.check_chain`) is pinned
against a hand-built ledger: untouched, it passes; every kind of tampering the spec lists is found and named by
revision and, for a record, by ordinal.

What the server supplies (`Graph.KG.LedgerChain.Inspect`) is replaced here by builders that write the same shapes;
tests/e2e/test_480_ledger_chain_e2e.py runs the real thing and cross-checks the two.
"""

import hashlib
import random

import pytest

from iris_vector_graph.ledger import chain as C


def _sha_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# the construction, against an independent computation
# --------------------------------------------------------------------------- #


def _ref_enc(s) -> bytes:
    b = str(s).encode("utf-8")
    return str(len(b)).encode() + b":" + b


def _ref_records_digest(digests) -> str:
    acc = "0" * 64
    for d in digests:
        acc = hashlib.sha256((acc + d).encode("ascii")).hexdigest()
    return acc


def _ref_chain_hash(prev, seq, kind, ms, actor, actor_type, conn_user, op_count, state_root, records_digest) -> str:
    parts = [
        "ivg-ledger-chain-v1", prev, seq, kind, ms, actor, actor_type, conn_user, op_count, state_root, records_digest,
    ]
    return hashlib.sha256(b"".join(_ref_enc(p) for p in parts)).hexdigest()


D1, D2 = _sha_hex("a"), _sha_hex("b")

# reproduced by hand with printf and openssl (the recipe in the document) for D1 = SHA-256("a"), D2 = SHA-256("b")
GOLDEN_RECORDS_DIGEST = "2783daa53e70a123ca4dbe6d886cacdc504c7cd6d89a30984c5b60af84b0db77"
GOLDEN_CHAIN_HASH = "4afbbb4fc663016458b53c66c74615cbba8693f4b1288092d6ae8b9b723d7874"


def test_records_digest_of_nothing_is_64_zeros():
    assert C.records_digest([]) == "0" * 64


def test_records_digest_rolls_over_the_ascii_hex_strings():
    assert C.records_digest([D1, D2]) == _ref_records_digest([D1, D2])
    assert C.records_digest([D1]) == hashlib.sha256(("0" * 64 + D1).encode()).hexdigest()
    assert C.records_digest([D1, D2]) != C.records_digest([D2, D1])


def test_enc_is_the_byte_length_a_colon_and_the_bytes():
    assert C.enc("abc") == b"3:abc"
    assert C.enc("é") == "2:é".encode("utf-8")  # two bytes, one character
    assert C.enc("") == b"0:"
    assert C.enc(12) == b"2:12"


def test_an_absent_text_is_the_empty_string_as_the_note_says_not_the_word_None():
    """The note: an absent value (a revision with no actor, no connection user, no recorded root) encodes as the empty
    string, "0:". The server writes it that way, so a client that hashed `str(None)` ("4:None") would call an honest
    revision altered."""
    assert C.enc(None) == b"0:" == C.enc("")
    facts = ("0" * 64, 2, "changeset", 1700000000000, None, None, None, 1, None, D1)
    blank = ("0" * 64, 2, "changeset", 1700000000000, "", "", "", 1, "", D1)
    assert C.chain_hash(*facts) == C.chain_hash(*blank)
    # by hand: tag, prev, "2", kind, ms, three empty facts, "1", the empty root, the digest
    by_hand = (
        b"19:ivg-ledger-chain-v1" + b"64:" + b"0" * 64 + b"1:2" + b"9:changeset" + b"13:1700000000000"
        + b"0:" + b"0:" + b"0:" + b"1:1" + b"0:" + b"64:" + D1.encode()
    )
    assert C.chain_hash(*facts) == hashlib.sha256(by_hand).hexdigest()


def test_chain_hash_equals_the_independent_computation():
    facts = ("0" * 64, 1, "genesis", 1700000000000, "system:ledger", "system", "_SYSTEM", 2, "", C.records_digest([D1, D2]))
    assert C.chain_hash(*facts) == _ref_chain_hash(*facts)


def test_chain_hash_golden_vector():
    h = C.chain_hash("0" * 64, 1, "genesis", 1700000000000, "system:ledger", "system", "_SYSTEM", 2, "", C.records_digest([D1, D2]))
    assert C.records_digest([D1, D2]) == GOLDEN_RECORDS_DIGEST
    assert h == GOLDEN_CHAIN_HASH


@pytest.mark.parametrize(
    "field,value",
    [
        ("prev", "1" * 64),
        ("seq", 2),
        ("kind", "changeset"),
        ("committed_ms", 1700000000001),
        ("actor", "someone"),
        ("actor_type", "user"),
        ("conn_user", "other"),
        ("op_count", 3),
        ("state_root", "ab" * 32),
        ("records_digest", "9" * 64),
    ],
)
def test_every_chained_fact_changes_the_hash(field, value):
    base = dict(
        prev="0" * 64, seq=1, kind="genesis", committed_ms=1700000000000, actor="system:ledger", actor_type="system",
        conn_user="_SYSTEM", op_count=2, state_root="", records_digest=C.records_digest([D1, D2]),
    )
    changed = {**base, field: value}
    assert C.chain_hash(**changed) != C.chain_hash(**base)


def test_the_boundary_between_two_facts_is_not_ambiguous():
    a = C.chain_hash("0" * 64, 1, "ab", 5, "c", "system", "u", 1, "", "0" * 64)
    b = C.chain_hash("0" * 64, 1, "a", 5, "bc", "system", "u", 1, "", "0" * 64)
    assert a != b


def test_the_chain_covers_no_free_text_and_no_revision_id():
    import inspect

    params = set(inspect.signature(C.chain_hash).parameters)
    assert params == {
        "prev", "seq", "kind", "committed_ms", "actor", "actor_type", "conn_user", "op_count", "state_root",
        "records_digest",
    }


# --------------------------------------------------------------------------- #
# a ledger as the server's Inspect describes it
# --------------------------------------------------------------------------- #


def _rec_digest(seq, ordinal) -> str:
    return _sha_hex(f"record {seq}/{ordinal}")


def _build(n_revs: int, ops_per: int = 3, sealed_through: int = 0):
    """Entries and summary of an untouched ledger of n_revs revisions (the server's shapes)."""
    entries = []
    prev = C.ZERO_HASH
    for seq in range(1, n_revs + 1):
        ops = 1 if (sealed_through and seq == sealed_through + 1) else ops_per
        digests = [_rec_digest(seq, i) for i in range(1, ops + 1)]
        rd = C.records_digest(digests)
        kind = "genesis" if seq == 1 else ("seal" if sealed_through and seq == sealed_through + 1 else "changeset")
        facts = dict(
            seq=seq, kind=kind, committed_ms=1_700_000_000_000 + seq * 1000, actor=f"actor-{seq % 4}",
            actor_type="user", conn_user="_SYSTEM", op_count=ops,
        )
        h = C.chain_hash(prev, facts["seq"], kind, facts["committed_ms"], facts["actor"], "user", "_SYSTEM", ops, "", rd)
        entries.append(
            {
                "seq": seq, "row": True, "revision_id": f"rev{seq:06d}", "kind": kind,
                "committed_ms": facts["committed_ms"], "actor": facts["actor"], "actor_type": "user",
                "conn_user": "_SYSTEM", "op_count": ops,
                "chain": {"prev": prev, "hash": h, "state_root": "", "records_digest": rd},
                "records": {"present": ops, "first_missing": None, "records_digest": rd, "undigested": None, "bad": None},
            }
        )
        prev = h
    sealed = {"seq": sealed_through + 1, "through": sealed_through} if sealed_through else None
    summary = {"head": n_revs, "chained": True, "sealed": sealed, "extra": None}
    return entries, summary


def _check(entries, summary, anchor=None):
    return C.check_chain(summary, entries, anchor=anchor)


def _kinds(report):
    return [(f.kind, f.seq, f.ordinal) for f in report.failures]


def test_an_untouched_ledger_is_intact():
    entries, summary = _build(40)
    report = _check(entries, summary)
    assert report.status == "intact" and report.intact and report.failures == []
    assert report.head_seq == 40 and report.head_hash == entries[-1]["chain"]["hash"]
    assert report.original_from == 1 and report.sealed_through is None


def test_a_single_revision_ledger_is_intact():
    entries, summary = _build(1)
    assert _check(entries, summary).intact


def test_an_altered_record_names_the_revision_and_the_ordinal():
    entries, summary = _build(10)
    entries[5]["records"]["bad"] = {"ordinal": 2, "stored": _rec_digest(6, 2), "computed": "f" * 64}
    report = _check(entries, summary)
    assert report.status == "broken"
    [f] = report.failures
    assert (f.kind, f.seq, f.ordinal, f.revision_id) == ("record_digest_mismatch", 6, 2, "rev000006")
    assert f.found == "f" * 64 and f.expected == _rec_digest(6, 2)


def test_a_record_whose_digest_and_content_were_both_rewritten_breaks_the_revisions_hash():
    entries, summary = _build(10)
    # the attacker fixed the stored digest to match the altered record: the records digest the hash used no longer holds
    entries[3]["records"]["records_digest"] = _ref_records_digest(["1" * 64])
    report = _check(entries, summary)
    assert _kinds(report) == [("record_digests_changed", 4, None)]


def test_an_altered_chained_field_names_the_revision():
    for field, value in [("actor", "mallory"), ("actor_type", "system"), ("committed_ms", 5), ("kind", "adoption"), ("conn_user", "x")]:
        entries, summary = _build(10)
        entries[6][field] = value
        report = _check(entries, summary)
        assert _kinds(report) == [("revision_altered", 7, None)], field
        assert report.failures[0].revision_id == "rev000007"


def test_an_altered_op_count_with_matching_records_is_found():
    entries, summary = _build(10)
    entries[4]["op_count"] = 4  # the row says 4; 3 records are there
    report = _check(entries, summary)
    assert ("missing_record", 5, 4) in _kinds(report)


def test_a_missing_record_names_the_first_missing_ordinal():
    entries, summary = _build(10)
    entries[2]["records"]["present"] = 2
    entries[2]["records"]["first_missing"] = 3
    assert ("missing_record", 3, 3) in _kinds(_check(entries, summary))


def test_a_record_without_a_digest_is_a_failure():
    entries, summary = _build(10)
    entries[2]["records"]["undigested"] = 1
    assert ("record_digest_missing", 3, 1) in _kinds(_check(entries, summary))


def test_a_revision_removed_from_the_middle_is_named_at_the_gap():
    entries, summary = _build(20)
    entries[8] = {"seq": 9, "row": False, "revision_id": "", "chain": None}
    report = _check(entries, summary)
    assert _kinds(report) == [("missing_revision", 9, None)]  # the link after it is a consequence, not a second finding


def test_a_revision_inserted_after_the_head_is_extra():
    entries, summary = _build(10)
    summary["extra"] = {"seq": 11, "what": "row"}
    report = _check(entries, summary)
    assert _kinds(report) == [("extra_revision", 11, None)]


def test_two_revisions_swapped_are_out_of_order():
    entries, summary = _build(12)
    a, b = entries[5], entries[6]
    # content and chain of revisions 6 and 7 exchanged; the sequence numbers stay where they were
    for key in ("revision_id", "kind", "committed_ms", "actor", "actor_type", "conn_user", "op_count", "chain", "records"):
        a[key], b[key] = b[key], a[key]
    report = _check(entries, summary)
    assert report.status == "broken"
    assert report.failures[0].seq == 6
    assert {f.seq for f in report.failures} <= {6, 7, 8}
    assert any(f.kind == "out_of_order" for f in report.failures)


def test_a_broken_link_names_the_first_revision_whose_predecessor_does_not_match():
    entries, summary = _build(10)
    entries[4]["chain"]["prev"] = "e" * 64
    report = _check(entries, summary)
    assert report.failures[0].seq == 5
    assert report.failures[0].kind in ("link_broken", "revision_altered")


def test_a_ledger_with_no_chain_anywhere_is_unsealed_not_intact():
    entries, summary = _build(5)
    for e in entries:
        e["chain"] = None
    summary["chained"] = False
    report = _check(entries, summary)
    assert report.status == "unsealed" and not report.intact and report.failures == []


def test_a_revision_with_no_chain_hash_in_a_chained_ledger_is_a_failure():
    entries, summary = _build(8)
    entries[4]["chain"] = None
    assert ("missing_chain_hash", 5, None) in _kinds(_check(entries, summary))


def test_a_sealed_ledger_says_where_the_chain_is_original():
    entries, summary = _build(9, sealed_through=6)
    report = _check(entries, summary)
    assert report.intact
    assert report.sealed_through == 6 and report.original_from == 7


# --------------------------------------------------------------------------- #
# anchors
# --------------------------------------------------------------------------- #


def test_an_anchor_that_is_in_the_chain_passes():
    entries, summary = _build(10)
    anchor = C.Anchor(seq=6, hash=entries[5]["chain"]["hash"])
    assert _check(entries, summary, anchor=anchor).intact


def test_an_anchor_beyond_the_head_says_the_chain_is_shorter():
    entries, summary = _build(10)
    anchor = C.Anchor(seq=12, hash="a" * 64)
    report = _check(entries, summary, anchor=anchor)
    [f] = report.failures
    assert (f.kind, f.seq, f.found, f.expected) == ("anchor_beyond_head", 12, "10", "12")


def test_a_history_rewritten_consistently_is_caught_by_the_anchor():
    entries, summary = _build(10)
    anchor = C.Anchor(seq=6, hash=entries[5]["chain"]["hash"])
    # rebuild the whole ledger with one actor changed in revision 3 and every later link recomputed
    other, summary2 = _build(10)
    prev = other[2]["chain"]["prev"]
    other[2]["actor"] = "someone-else"
    for i in range(2, 10):
        e = other[i]
        rd = e["chain"]["records_digest"]
        h = C.chain_hash(prev, e["seq"], e["kind"], e["committed_ms"], e["actor"], e["actor_type"], e["conn_user"], e["op_count"], "", rd)
        e["chain"].update(prev=prev, hash=h)
        prev = h
    assert _check(other, summary2).intact  # consistent on its own
    report = _check(other, summary2, anchor=anchor)
    [f] = report.failures
    assert (f.kind, f.seq) == ("anchor_hash_differs", 6)
    assert f.found == other[5]["chain"]["hash"] and f.expected == anchor.hash


def test_a_tail_cut_off_is_caught_by_the_anchor():
    entries, summary = _build(10)
    anchor = C.Anchor(seq=10, hash=entries[9]["chain"]["hash"])
    short, short_summary = _build(7)
    report = _check(short, short_summary, anchor=anchor)
    assert [f.kind for f in report.failures] == ["anchor_beyond_head"]


# --------------------------------------------------------------------------- #
# SC-001: every injected fault, found and named, at random positions
# --------------------------------------------------------------------------- #

N_REVS = 1000
TRIALS = 50


def _faulted(kind, rng, entries, summary):
    seq = rng.randint(2, N_REVS - 2)
    e = entries[seq - 1]
    if kind == "record":
        e["records"]["bad"] = {"ordinal": rng.randint(1, e["op_count"]), "stored": "1" * 64, "computed": "2" * 64}
        return ("record_digest_mismatch", seq, e["records"]["bad"]["ordinal"])
    if kind == "field":
        e["actor"] = e["actor"] + "-x"
        return ("revision_altered", seq, None)
    if kind == "removed":
        entries[seq - 1] = {"seq": seq, "row": False, "revision_id": "", "chain": None}
        return ("missing_revision", seq, None)
    if kind == "inserted":
        summary["extra"] = {"seq": N_REVS + 1, "what": "row"}
        return ("extra_revision", N_REVS + 1, None)
    if kind == "swapped":
        a, b = entries[seq - 1], entries[seq]
        for key in ("revision_id", "kind", "committed_ms", "actor", "actor_type", "conn_user", "op_count", "chain", "records"):
            a[key], b[key] = b[key], a[key]
        return ("out_of_order", seq, None)
    raise AssertionError(kind)


@pytest.fixture(scope="module")
def big_ledger():
    return _build(N_REVS)


def test_an_untouched_ledger_of_1000_revisions_is_intact(big_ledger):
    entries, summary = big_ledger
    assert _check(entries, summary).intact


@pytest.mark.parametrize("kind", ["record", "field", "removed", "inserted", "swapped"])
def test_every_injected_fault_is_found_and_named(kind, big_ledger):
    rng = random.Random(kind)
    for _ in range(TRIALS):
        entries, summary = (list(map(dict, big_ledger[0])), dict(big_ledger[1]))
        for e in entries:
            e["records"] = dict(e["records"])
            e["chain"] = dict(e["chain"])
        want = _faulted(kind, rng, entries, summary)
        report = _check(entries, summary)
        assert report.status == "broken", (kind, want)
        got = {(f.kind, f.seq, f.ordinal) for f in report.failures}
        assert want in got, (kind, want, sorted(got)[:5])
        # the first thing named is at or before the fault, never a later revision
        assert min(f.seq for f in report.failures) <= want[1]
