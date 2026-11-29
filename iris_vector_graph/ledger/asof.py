"""As-of reads (spec 265 story 3): which revision serves a read, and what the read depends on.

``AsOf`` names a point in the ledger's history: a revision id, a ``seq`` or a time. A time is transaction time, the
ledger's own commit time (spec 213 FR-022), never the event time of the temporal graph.

:func:`resolve` turns it into the revision that serves the read (FR-018): a time is served by the revision just before
the first revision, in sequence order, whose commit time is later than the time. The rule reads the order of the
revisions, not the order of their clocks, so a clock that ran backwards changes nothing. A time before the genesis
commit is :class:`NoGraphYetError`, a revision id or ``seq`` the ledger does not hold is
:class:`UnknownRevisionError`. A read that fails is :class:`LedgerVerificationReadError`, never "no graph yet".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Tuple

from .errors import (
    LedgerNotEnabledError,
    LedgerVerificationReadError,
    NoGraphYetError,
    UnknownRevisionError,
)

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MS = timedelta(milliseconds=1)


@dataclass(frozen=True)
class AsOf:
    """A point in the ledger's history. Build one with :meth:`revision`, :meth:`seq` or :meth:`time`.

    ``execute_cypher(..., as_of=...)`` and ``ledger.resolve_as_of(...)`` also take the short forms: a ``str`` is a
    revision id, an ``int`` is a ``seq``, a timezone-aware ``datetime`` is a time. An ISO-8601 time given as text
    needs :meth:`time`, because a string alone is a revision id.
    """

    kind: str  # "revision_id" | "seq" | "time"
    value: Any

    @classmethod
    def revision(cls, revision_id: str) -> "AsOf":
        if not isinstance(revision_id, str) or not revision_id:
            raise TypeError(f"a revision id is a non-empty str, got {revision_id!r}")
        return cls("revision_id", revision_id)

    @classmethod
    def seq(cls, seq: int) -> "AsOf":
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise TypeError(f"a seq is an int, got {seq!r}")
        return cls("seq", seq)

    @classmethod
    def time(cls, when) -> "AsOf":
        """``when``: a timezone-aware ``datetime``, or an ISO-8601 string with an offset (``Z`` is accepted).

        A time without a zone is refused: read as UTC or as the machine's zone it would be a silent guess about which
        revision answered."""
        return cls("time", _to_ms(when))

    @classmethod
    def coerce(cls, at) -> "AsOf":
        if isinstance(at, AsOf):
            return at
        if isinstance(at, bool):
            raise TypeError(f"as_of must be a revision id, a seq or a time, got {at!r}")
        if isinstance(at, str):
            return cls.revision(at)
        if isinstance(at, int):
            return cls.seq(at)
        if isinstance(at, datetime):
            return cls.time(at)
        raise TypeError(
            "as_of must be a revision id (str), a seq (int), a timezone-aware datetime or an AsOf, "
            f"got {type(at).__name__}: {at!r}"
        )


def _to_ms(when) -> int:
    """A time as whole milliseconds since the epoch, rounded down: a time a fraction of a millisecond after a commit
    is still after that commit and never reaches the next one."""
    if isinstance(when, str):
        text = when.strip()
        try:
            when = datetime.fromisoformat(text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text)
        except ValueError as e:
            raise ValueError(f"{when!r} is not a time (expected ISO-8601 with an offset, such as 2026-11-29T12:00:00Z)") from e
    if not isinstance(when, datetime):
        raise TypeError(f"a time is a datetime or an ISO-8601 string, got {type(when).__name__}: {when!r}")
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError(
            f"{when!r} has no time zone: give a timezone-aware datetime or an ISO-8601 string with an offset (or Z), "
            "so no zone is guessed"
        )
    return (when.astimezone(timezone.utc) - _EPOCH) // _MS


@dataclass(frozen=True)
class AsOfServed:
    """Which revision served an as-of read, and what to know about the answer (spec 265 FR-018, story 3 scenario 8).

    ``revision`` is the revision whose state was read; ``selector`` says how the caller named it (``"revision_id"``,
    ``"seq"`` or ``"time"``) and ``requested`` is what they gave (for a time, ``requested_time_ms`` is the instant in
    epoch milliseconds). ``commit_time_ms`` is the served revision's commit time. ``redacted_seqs`` lists the revisions
    at or before it that a redaction touched (their content is absent from the answer, as it is from a
    reconstruction); ``redaction_touched`` is whether there are any. ``unreadable_items`` are the items of the served
    state that could not be read, as ``(kind, id, attr)``, and ``unreadable_depended_on`` the ones this statement
    reads (set only when the caller asked for the marker, since otherwise the read fails).
    """

    revision: Any
    selector: str
    requested: Any
    requested_time_ms: Optional[int] = None
    head_seq: int = 0
    redacted_seqs: Tuple[int, ...] = ()
    unreadable_items: Tuple[Tuple[str, str, str], ...] = ()
    unreadable_depended_on: Tuple[Tuple[str, str, str], ...] = field(default=())

    @property
    def seq(self) -> int:
        return self.revision.seq

    @property
    def revision_id(self) -> str:
        return self.revision.revision_id

    @property
    def commit_time_ms(self) -> int:
        return self.revision.committed_ms

    @property
    def redaction_touched(self) -> bool:
        return bool(self.redacted_seqs)

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "revision_id": self.revision_id,
            "commit_time_ms": self.commit_time_ms,
            "selector": self.selector,
            "requested": self.requested if self.selector != "time" else self.requested_time_ms,
            "head_seq": self.head_seq,
            "redaction_touched": self.redaction_touched,
            "redacted_seqs": list(self.redacted_seqs),
            "unreadable_items": [list(i) for i in self.unreadable_items],
            "unreadable_depended_on": [list(i) for i in self.unreadable_depended_on],
        }


def resolve(ledger, at) -> AsOfServed:
    """The revision that serves a read as of ``at`` (an :class:`AsOf` or a short form), read from the ledger.

    ``redacted_seqs`` and the unreadable items are left empty here: they come from the records, which a caller that
    reconstructs the state fills in (:meth:`GraphLedger.read_as_of`)."""
    from .replay import fetch_revision_info

    at = AsOf.coerce(at)
    meta = ledger.meta()
    state = str(meta.get("state", "never-enabled"))
    if state == "never-enabled":
        raise LedgerNotEnabledError("the ledger was never enabled: there is no history to read as of")
    head_seq = int(meta.get("head_seq") or 0)
    requested_ms: Optional[int] = None
    if at.kind == "revision_id":
        seq = ledger._seq_of(at.value)
    elif at.kind == "seq":
        seq = int(at.value)
        if not 1 <= seq <= head_seq:
            raise UnknownRevisionError(f"unknown revision: seq {seq} (the ledger holds seq 1 to {head_seq})")
    else:
        requested_ms = int(at.value)
        later = _first_committed_after(ledger, requested_ms)
        if later is None:
            seq = head_seq
        elif later <= 1:
            raise NoGraphYetError(
                f"there was no graph yet at that time: the genesis revision was committed after it "
                f"({requested_ms} ms since the epoch)"
            )
        else:
            seq = later - 1
        if seq < 1:
            raise NoGraphYetError("there was no graph yet at that time: the ledger holds no revision")
    try:
        info = fetch_revision_info(ledger._engine.conn, ledger._schema(), seq)
    except Exception as e:
        raise LedgerVerificationReadError(
            f"could not read the revision row of seq {seq} (ledger_revisions): {type(e).__name__}: {e}"
        ) from e
    if info is None:
        raise LedgerVerificationReadError(
            f"could not read the revision row of seq {seq} (ledger_revisions): the ledger knows the revision and the "
            "table has no row for it"
        )
    return AsOfServed(
        revision=info,
        selector=at.kind,
        requested=at.value,
        requested_time_ms=requested_ms,
        head_seq=head_seq,
    )


def _first_committed_after(ledger, ms: int) -> Optional[int]:
    """The lowest ``seq`` whose commit time is later than ``ms``, or None when no revision is."""
    cur = ledger._engine.conn.cursor()
    try:
        try:
            cur.execute(f"SELECT MIN(seq) FROM {ledger._schema()}.ledger_revisions WHERE committed_ms > ?", [int(ms)])
            row = cur.fetchone()
            # read the value before the cursor closes: a DataRow dies with its cursor
            value = None if row is None or row[0] is None else int(row[0])
        except Exception as e:
            raise LedgerVerificationReadError(
                f"could not read the commit times (ledger_revisions): {type(e).__name__}: {e}"
            ) from e
    finally:
        cur.close()
    return value


def read_state(ledger, at):
    """The graph as it stood at ``at``, and which revision served it: ``(GraphState, AsOfServed)``.

    The state is the reconstruction (spec 213 FR-035), bounded by the ledger's reconstruction bound: a graph over it is
    :class:`AsOfTooLargeError`, never a truncated graph. The served revision also lists the revisions a redaction
    touched at or before it and the items of the state that could not be read. A read of the records that fails, at
    any page, raises :class:`LedgerVerificationReadError`; it never leaves a smaller graph."""
    from dataclasses import replace

    from . import replay as R
    from .errors import AsOfTooLargeError, ReconstructionTooLargeError

    served = resolve(ledger, at)
    bound = int(ledger.meta().get("recon_bound") or 250_000)
    redacted = set()

    def records():
        try:
            for r in R.iter_records_sql(ledger._engine.conn, ledger._schema(), 1, served.seq):
                if r.redacted:
                    redacted.add(r.seq)
                yield r
        except LedgerVerificationReadError:
            raise
        except Exception as e:
            raise LedgerVerificationReadError(
                f"could not read the records up to seq {served.seq} (ledger_records): {type(e).__name__}: {e}"
            ) from e

    try:
        state = R.reconstruct(records(), bound=bound, stream=False)
    except ReconstructionTooLargeError as e:
        raise AsOfTooLargeError(e.bound, e.estimate) from e
    return state, replace(
        served,
        redacted_seqs=tuple(sorted(redacted)),
        unreadable_items=tuple(state.unreadable_items()),
    )


from .asof_statement import check_statement, unreadable_dependencies  # noqa: E402,F401
