"""The diff between two revisions in review terms (spec 265 story 4).

Spec 213's diff speaks in net changes of one item each (:class:`~iris_vector_graph.ledger.replay.DiffEntry`). A reviewer
decides in other words: what was **added**, what **changed**, what is **missing**, and, since "could not look" is a
value (story 2), what became **unreadable** and what was **resolved**. :class:`DiffReport` is that grouping, a view over
the same entries with no new wire format for them: each entry is a ``DiffEntry``, and the report only says which group
it is in.

The group is a function of the entry's two sides alone:

========== =========================== ========================================
group      before                      after
========== =========================== ========================================
added      absent                      a value (``""`` is a value)
changed    a value                     a different value
missing    a value                     absent
unreadable a value, or absent          could not be read
resolved   could not be read           a value, or absent
========== =========================== ========================================

An item that could not be read at either end of the range and so has no net change (``UNREADABLE`` to ``UNREADABLE``)
is in no group: nothing changed that a reviewer can act on, and the reason it could not be read is metadata, not state.

No I/O here: :meth:`GraphLedger.diff_report` reads the records and hands the diff to :meth:`DiffReport.from_diff`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .replay import Diff, DiffEntry, _sort_key
from .state_root import UNREADABLE

#: The five groups, in the order the report lists them.
GROUPS: Tuple[str, ...] = ("added", "changed", "missing", "unreadable", "resolved")

_ABSENT_TEXT = "(absent)"
_UNREADABLE_TEXT = "(could not be read)"
_EXISTS_TEXT = "(exists)"


def classify(entry: DiffEntry) -> Optional[str]:
    """The group of one entry (``added``, ``changed``, ``missing``, ``unreadable`` or ``resolved``), or ``None`` when
    the item is the same at both ends (a value kept, absent both times, or unreadable both times).
    """
    before, after = entry.before, entry.after
    if not entry.changes():
        return None
    if after is UNREADABLE:
        return "unreadable"
    if before is UNREADABLE:
        return "resolved"
    if before is None:
        return "added"
    if after is None:
        return "missing"
    return "changed"


def _entry_wire(entry: DiffEntry) -> Dict[str, Any]:
    wire = entry.to_wire()
    info = entry.rel_info
    if info is not None:
        wire["rel_info"] = info
    return wire


def _side_text(entry: DiffEntry, side: Any) -> str:
    if side is UNREADABLE:
        return _UNREADABLE_TEXT
    if side is None:
        return _ABSENT_TEXT
    if entry.attr == "":  # the item itself: a node exists, a relationship is its tuple
        if entry.entity_kind != "rel":
            return _EXISTS_TEXT
        try:
            t = json.loads(side)
            where = f" in {t['graph']}" if t.get("graph") else ""
            return f"{t['s']}-[{t['p']}]->{t['o']}{where}"
        except (ValueError, KeyError, TypeError, AttributeError):
            return repr(side)
    return repr(side)


@dataclass(frozen=True)
class DiffReport:
    """What changed between two revisions, in five groups of :class:`DiffEntry`.

    Each group is a tuple in the diff's total order (nodes before relationships, then entity id, attribute and graph).
    ``redacted`` is how many records in the range were redacted (ADR-0013): they contribute nothing, so a report over
    a range that holds some may be incomplete by design.
    """

    from_revision: str
    to_revision: str
    added: Tuple[DiffEntry, ...] = ()
    changed: Tuple[DiffEntry, ...] = ()
    missing: Tuple[DiffEntry, ...] = ()
    unreadable: Tuple[DiffEntry, ...] = ()
    resolved: Tuple[DiffEntry, ...] = ()
    redacted: int = 0

    @classmethod
    def from_diff(cls, diff: Diff, from_revision: str, to_revision: str) -> "DiffReport":
        groups: Dict[str, List[DiffEntry]] = {g: [] for g in GROUPS}
        for entry in diff.entries:  # already in the total order; a filter keeps it
            g = classify(entry)
            if g is not None:
                groups[g].append(entry)
        return cls(
            from_revision,
            to_revision,
            redacted=len(diff.redacted),
            **{g: tuple(es) for g, es in groups.items()},
        )

    def inverse(self) -> "DiffReport":
        """The report of the pair the other way round: ``added`` and ``missing`` swap, ``changed`` swaps its sides,
        ``unreadable`` and ``resolved`` swap with each other. Equal to the report built from the inverted diff.
        """
        swap = {
            "added": "missing",
            "changed": "changed",
            "missing": "added",
            "unreadable": "resolved",
            "resolved": "unreadable",
        }
        groups = {
            swap[g]: tuple(sorted((e.inverse() for e in getattr(self, g)), key=_sort_key))
            for g in GROUPS
        }
        return DiffReport(self.to_revision, self.from_revision, redacted=self.redacted, **groups)

    def entries(self) -> List[DiffEntry]:
        """Every entry, group by group in the order of :data:`GROUPS`."""
        return [e for g in GROUPS for e in getattr(self, g)]

    def counts(self) -> Dict[str, int]:
        return {g: len(getattr(self, g)) for g in GROUPS}

    def __len__(self) -> int:
        return sum(len(getattr(self, g)) for g in GROUPS)

    def to_wire(self) -> Dict[str, Any]:
        """The report as JSON-ready data: the five groups of entries (each in the ``DiffEntry`` wire shape, plus
        ``rel_info`` on a relationship entry), their counts, the two revision ids and the redacted count. A side
        that could not be read is ``{"unreadable": true}``; absent is ``null``."""
        wire: Dict[str, Any] = {
            "from_revision": self.from_revision,
            "to_revision": self.to_revision,
            "redacted": self.redacted,
            "counts": self.counts(),
        }
        for g in GROUPS:
            wire[g] = [_entry_wire(e) for e in getattr(self, g)]
        return wire

    def to_json(self) -> str:
        """The wire form as canonical JSON (sorted keys, no spaces, UTF-8 text as is): the same pair of revisions
        gives the same bytes every time."""
        return json.dumps(self.to_wire(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def to_text(self) -> str:
        """A line per entry for a person: ``<group> <kind> <id> <attribute>: <before> -> <after>``, under a header
        that counts the groups. Values are quoted, so ``''`` (the empty string) is not mistaken for absent.
        """
        c = self.counts()
        lines = [
            f"{self.from_revision} -> {self.to_revision}: "
            + ", ".join(f"{c[g]} {g}" for g in GROUPS)
        ]
        if self.redacted:
            noun = "record" if self.redacted == 1 else "records"
            lines.append(
                f"{self.redacted} {noun} redacted in the range: the report may be incomplete"
            )
        for g in GROUPS:
            for e in getattr(self, g):
                what = f"{e.entity_kind} {e.entity_id}" + (f" {e.attr}" if e.attr else "")
                if e.graph:
                    what += f" [{e.graph}]"
                lines.append(
                    f"{g:<10} {what}: {_side_text(e, e.before)} -> {_side_text(e, e.after)}"
                )
        return "\n".join(lines)
