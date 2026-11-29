"""Redaction is the one exception to an append-only history, and it keeps an account (spec 265 story 7, FR-040 to FR-043).

A redaction (ADR-0013) turns the records of a target into tombstones that keep the digest the record had, so no chain hash
moves. That also means a record replaced by a tombstone with the same digest leaves the chain intact whoever replaced it.
What tells a redaction from an edit is the revision the redaction commits: for each revision it tombstoned records of,
it holds one record (``op`` ``redact``, entity kind ``revision``, entity id the seq, ``new`` the number of records
tombstoned). It is chained like any record, so it cannot be written afterwards without breaking the chain.

:func:`check_redaction_account` holds the tombstones the history contains to those accounts. A tombstone nothing counted, a
count the tombstones do not reach, and an account that names a revision not before itself are findings of ``verify()``.
The note a redaction also writes (attribute ``state_root``: revisions whose recorded root can no longer be recomputed) is
not an account of tombstones and is not read here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional

#: The attribute of the note that names revisions whose recorded state root a redaction made unrecomputable.
NOTE_ATTR = "state_root"
MAX_FAILURES = 100


@dataclass(frozen=True)
class RedactionFailure:
    """One finding. ``found`` is what the history holds, ``expected`` what the redaction revisions account for."""

    kind: str
    seq: int
    ordinal: Optional[int] = None
    found: Optional[str] = None
    expected: Optional[str] = None
    detail: str = ""

    def __str__(self) -> str:
        where = f"revision {self.seq}" + (f", record {self.ordinal}" if self.ordinal is not None else "")
        text = f"{self.kind} at {where}"
        if self.detail:
            text += f": {self.detail}"
        if self.found is not None or self.expected is not None:
            text += f" (found {self.found}, expected {self.expected})"
        return text


@dataclass
class RedactionReport:
    """What holding the tombstones to the redaction revisions found. ``status``: ``ok`` or ``broken``."""

    status: str = "ok"
    failures: List[RedactionFailure] = field(default_factory=list)
    #: How many records are tombstones now.
    tombstones: int = 0
    #: The seqs of the redaction revisions.
    redaction_revisions: List[int] = field(default_factory=list)
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "ok"


class RedactionAccount:
    """Folds records, in ``(seq, ordinal)`` order, into the tombstones per revision and what the redactions say they wrote.

    Holds a counter per redacted revision, never the records, so it rides along the replay ``verify()`` already makes.
    """

    def __init__(self) -> None:
        self.tombstones: Dict[int, int] = {}
        self.first_ordinal: Dict[int, int] = {}
        self.named: Dict[int, int] = {}
        self.redactions: List[int] = []
        self.failures: List[RedactionFailure] = []
        self.total = 0
        self._truncated = False

    def _fail(self, f: RedactionFailure) -> None:
        if len(self.failures) < MAX_FAILURES:
            self.failures.append(f)
        else:
            self._truncated = True

    def see(self, r: Any) -> None:
        if r.redacted:
            self.total += 1
            self.tombstones[r.seq] = self.tombstones.get(r.seq, 0) + 1
            self.first_ordinal.setdefault(r.seq, r.ordinal)
            return
        if r.op != "redact" or r.entity_kind != "revision" or r.attr == NOTE_ATTR:
            return
        if not self.redactions or self.redactions[-1] != r.seq:
            self.redactions.append(r.seq)
        try:
            target, count = int(r.entity_id), int(r.new)
        except (TypeError, ValueError):
            self._fail(
                RedactionFailure(
                    "redaction_account_unreadable", r.seq, r.ordinal, str(r.new), None,
                    f"the redaction names revision {r.entity_id!r} with a count that is not a number",
                )
            )
            return
        if target >= r.seq or target < 1:
            self._fail(
                RedactionFailure(
                    "redaction_names_future", r.seq, r.ordinal, str(target), str(r.seq - 1),
                    "a redaction can only name a revision before itself",
                )
            )
            return
        self.named[target] = self.named.get(target, 0) + count

    def observe(self, records: Iterable[Any]) -> Iterator[Any]:
        """``records`` unchanged, each one seen on its way through."""
        for r in records:
            self.see(r)
            yield r

    def report(self) -> RedactionReport:
        failures = list(self.failures)
        truncated = self._truncated
        for seq in sorted(set(self.tombstones) | set(self.named)):
            have, said = self.tombstones.get(seq, 0), self.named.get(seq, 0)
            if have == said:
                continue
            if have > said:
                f = RedactionFailure(
                    "tombstone_unaccounted", seq, self.first_ordinal.get(seq), str(have), str(said),
                    "the revision holds more tombstones than the redactions that name it wrote",
                )
            else:
                f = RedactionFailure(
                    "redaction_undone", seq, None, str(have), str(said),
                    "a redaction says it tombstoned more records of this revision than are tombstones now",
                )
            if len(failures) < MAX_FAILURES:
                failures.append(f)
            else:
                truncated = True
        failures.sort(key=lambda f: (f.seq, f.ordinal or 0, f.kind))
        return RedactionReport(
            status="broken" if failures else "ok",
            failures=failures,
            tombstones=self.total,
            redaction_revisions=list(self.redactions),
            truncated=truncated,
        )


def check_redaction_account(records: Iterable[Any]) -> RedactionReport:
    """Hold the tombstones among ``records`` (in ``(seq, ordinal)`` order) to the redaction revisions' accounts."""
    acc = RedactionAccount()
    for _ in acc.observe(records):
        pass
    return acc.report()


__all__ = ["RedactionAccount", "RedactionFailure", "RedactionReport", "check_redaction_account", "NOTE_ATTR"]
