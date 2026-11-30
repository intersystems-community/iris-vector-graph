"""The revision hash chain (spec 265, story 1): the construction and the check.

The construction is published in ``docs/ledger-state-root.md`` ("The revision chain"). ``Graph.KG.LedgerChain``
(ObjectScript) computes the same hashes inside the commit transaction; this module is the reference the unit tests
pin, and what ``verify()`` uses to check what the server reports. The server supplies facts (what is stored, and the
digests it recomputes from the stored records); the decision whether the chain holds is made here, so it is testable
without a database.

A chain hash covers only what a redaction leaves in place: the revision's position and kind, its commit time, actor,
actor type, connection user, operation count, the digests of its records and, when recorded, the state root. It does
not cover the random revision id or the free text a redaction clears (message, source, correlation id, idempotency
key), so a redaction changes no link.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

CHAIN_TAG = "ivg-ledger-chain-v1"
ZERO_HASH = "0" * 64

#: Findings are capped so a wholly rewritten million-revision ledger does not build a million-entry report.
MAX_FAILURES = 100


def enc(value: Any) -> bytes:
    """The byte length of the UTF-8 text in decimal, a colon, the bytes. Unambiguous when concatenated. An absent value
    (None: a revision with no actor, no connection user, no recorded state root) is the empty string, ``0:``, as the
    server writes it and ``docs/ledger-state-root.md`` says; it is never the word ``None``."""
    raw = ("" if value is None else str(value)).encode("utf-8")
    return str(len(raw)).encode("ascii") + b":" + raw


def records_digest(digests: Iterable[str]) -> str:
    """``r_0`` = 64 zeros, ``r_i`` = SHA-256-hex(``r_(i-1)`` + ``d_i``) over the ASCII hex strings; the last ``r``."""
    acc = ZERO_HASH
    for d in digests:
        acc = hashlib.sha256((acc + d).encode("ascii")).hexdigest()
    return acc


def chain_hash(
    prev: str,
    seq: int,
    kind: str,
    committed_ms: int,
    actor: str,
    actor_type: str,
    conn_user: str,
    op_count: int,
    state_root: str,
    records_digest: str,  # noqa: F811 - the name the document uses
) -> str:
    parts = (CHAIN_TAG, prev, seq, kind, committed_ms, actor, actor_type, conn_user, op_count, state_root, records_digest)
    return hashlib.sha256(b"".join(enc(p) for p in parts)).hexdigest()


# --------------------------------------------------------------------------- #
# the report
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Anchor:
    """The pair a caller keeps outside IVG: the head's ``seq`` and its chain hash."""

    seq: int
    hash: str


@dataclass(frozen=True)
class ChainFailure:
    """One finding. ``found`` is what is stored or recomputed now; ``expected`` is what it should be."""

    kind: str
    seq: int
    revision_id: Optional[str] = None
    ordinal: Optional[int] = None
    found: Optional[str] = None
    expected: Optional[str] = None
    detail: str = ""

    def __str__(self) -> str:
        where = f"revision {self.seq}" + (f" ({self.revision_id})" if self.revision_id else "")
        if self.ordinal is not None:
            where += f", record {self.ordinal}"
        text = f"{self.kind} at {where}"
        if self.detail:
            text += f": {self.detail}"
        if self.found is not None or self.expected is not None:
            text += f" (found {self.found}, expected {self.expected})"
        return text


@dataclass
class ChainReport:
    """What verifying the chain found. ``status``: ``intact``, ``broken`` or ``unsealed`` (no chain yet)."""

    status: str
    failures: List[ChainFailure] = field(default_factory=list)
    head_seq: int = 0
    head_hash: Optional[str] = None
    #: The first seq from which the chain was computed as the revisions committed (1, or the seal's seq).
    original_from: int = 1
    #: The last seq of the span a seal hashed after the fact, or None when the ledger never needed a seal.
    sealed_through: Optional[int] = None
    revisions_checked: int = 0
    truncated: bool = False
    #: The state root each revision recorded (spec 265 FR-009), by seq; revisions that recorded none are absent.
    state_roots: Dict[int, str] = field(default_factory=dict)

    @property
    def intact(self) -> bool:
        return self.status == "intact"


# --------------------------------------------------------------------------- #
# the check
# --------------------------------------------------------------------------- #


def check_chain(
    summary: Dict[str, Any],
    revisions: Iterable[Dict[str, Any]],
    *,
    anchor: Optional[Anchor] = None,
) -> ChainReport:
    """Check the chain from what ``Graph.KG.LedgerChain.Inspect`` reports for every seq from 1 to the head.

    ``summary``: ``{"head", "chained", "sealed": {"seq", "through"} | None, "extra": {"seq", "what"} | None}``.
    ``revisions``: one dict per seq in order, ``{"seq", "row", "revision_id", "kind", "committed_ms", "actor",
    "actor_type", "conn_user", "op_count", "chain": {"prev", "hash", "state_root", "records_digest"} | None,
    "records": {"present", "first_missing", "records_digest", "undigested", "bad"}}``; ``bad`` is
    ``{"ordinal", "stored", "computed"}`` for the first record whose stored digest is not the digest of the record.
    """
    head = int(summary.get("head") or 0)
    sealed = summary.get("sealed")
    report = ChainReport(
        status="intact",
        head_seq=head,
        original_from=(int(sealed["through"]) + 1) if sealed else 1,
        sealed_through=int(sealed["through"]) if sealed else None,
    )

    def fail(f: ChainFailure) -> None:
        if len(report.failures) < MAX_FAILURES:
            report.failures.append(f)
        else:
            report.truncated = True

    hash_at: Dict[int, str] = {}
    seqs_of_hash: Dict[str, int] = {}
    prev_known: Optional[str] = ZERO_HASH  # None right after a revision whose row is missing
    chained = bool(summary.get("chained"))
    links: List[tuple] = []  # (seq, revision_id, stored prev, the hash the previous revision has): classified at the end

    for e in revisions:
        seq = int(e["seq"])
        report.revisions_checked += 1
        rid = e.get("revision_id") or None
        ch = e.get("chain")
        if not e.get("row"):
            fail(ChainFailure("missing_revision", seq, None, detail="no revision row for this seq"))
            prev_known = None
            continue
        if not chained:
            continue
        if not ch:
            fail(ChainFailure("missing_chain_hash", seq, rid, detail="the revision has no chain hash"))
            prev_known = None
            continue
        hash_at[seq] = ch["hash"]
        seqs_of_hash[ch["hash"]] = seq
        if ch.get("state_root"):
            report.state_roots[seq] = ch["state_root"]
        recs = e.get("records") or {}
        record_problem = False
        op_count = int(e.get("op_count") or 0)
        present = int(recs.get("present") or 0)
        if present < op_count:
            fail(
                ChainFailure(
                    "missing_record", seq, rid, int(recs.get("first_missing") or present + 1),
                    str(present), str(op_count), "the revision's records are fewer than its operation count",
                )
            )
            record_problem = True
        elif present > op_count:
            fail(
                ChainFailure(
                    "extra_record", seq, rid, op_count + 1, str(present), str(op_count),
                    "the revision holds more records than its operation count",
                )
            )
            record_problem = True
        if recs.get("undigested") is not None:
            fail(ChainFailure("record_digest_missing", seq, rid, int(recs["undigested"]), detail="no stored digest"))
            record_problem = True
        bad = recs.get("bad")
        if bad:
            fail(
                ChainFailure(
                    "record_digest_mismatch", seq, rid, int(bad["ordinal"]), bad["computed"], bad["stored"],
                    "the record no longer matches its digest",
                )
            )
            record_problem = True
        if not record_problem and recs.get("records_digest") != ch.get("records_digest"):
            fail(
                ChainFailure(
                    "record_digests_changed", seq, rid, None, recs.get("records_digest"), ch.get("records_digest"),
                    "the stored record digests are not the ones the chain hash used",
                )
            )
        recomputed = chain_hash(
            ch["prev"], seq, e["kind"], int(e["committed_ms"]), e["actor"], e["actor_type"], e["conn_user"],
            op_count, ch.get("state_root") or "", ch.get("records_digest") or "",
        )
        altered = recomputed != ch["hash"]
        if altered:
            fail(
                ChainFailure(
                    "revision_altered", seq, rid, None, recomputed, ch["hash"],
                    "a chained field (kind, commit time, actor, actor type, connection user, operation count, "
                    "state root or record digests) no longer matches the revision's chain hash",
                )
            )
        if prev_known is not None and ch["prev"] != prev_known:
            links.append((seq, rid, ch["prev"], prev_known))
        prev_known = ch["hash"]

    # A link that fails is out of order when its predecessor hash is some other revision's, else its predecessor is gone.
    for seq, rid, prev, wanted in links:
        where = seqs_of_hash.get(prev)
        if where is not None:
            detail = f"its predecessor hash is revision {where}'s, not revision {seq - 1}'s"
            fail(ChainFailure("out_of_order", seq, rid, None, prev, wanted, detail))
        else:
            detail = (
                "its predecessor hash is the hash of no revision: one was removed, replaced or inserted before it, "
                "or this revision was moved"
            )
            fail(ChainFailure("link_broken", seq, rid, None, prev, wanted, detail))

    extra = summary.get("extra")
    if extra:
        fail(
            ChainFailure(
                "extra_revision", int(extra["seq"]), None,
                detail=f"a revision {extra.get('what', 'row')} exists beyond the head ({head})",
            )
        )
    if chained and hash_at:
        report.head_hash = hash_at.get(head)
    if anchor is not None:
        _check_anchor(anchor, head, hash_at, chained, fail)
    report.failures.sort(key=lambda f: f.seq)
    if not chained and not report.failures:
        report.status = "unsealed"
        report.original_from = 1
    elif report.failures:
        report.status = "broken"
    return report


def _check_anchor(anchor: Anchor, head: int, hash_at: Dict[int, str], chained: bool, fail) -> None:
    if anchor.seq > head:
        fail(
            ChainFailure(
                "anchor_beyond_head", anchor.seq, None, None, str(head), str(anchor.seq),
                "the chain is shorter than the anchor: the history was cut short, or an older ledger was restored",
            )
        )
        return
    found = hash_at.get(anchor.seq) if chained else None
    if found != anchor.hash:
        fail(
            ChainFailure(
                "anchor_hash_differs", anchor.seq, None, None, found, anchor.hash,
                "the chain hash at the anchor's seq is not the anchor's: the history was rewritten",
            )
        )


__all__ = [
    "CHAIN_TAG",
    "ZERO_HASH",
    "enc",
    "records_digest",
    "chain_hash",
    "Anchor",
    "ChainFailure",
    "ChainReport",
    "check_chain",
]
