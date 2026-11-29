"""LedgerMixin — attaches the revision ledger to IRISGraphEngine (spec 213).

Adds two lazily-constructed attributes and nothing else:

- ``engine.ledger``        → :class:`iris_vector_graph.ledger.client.GraphLedger`
- ``engine._ledger_guard`` → :class:`iris_vector_graph.ledger.guard.LedgerGuard`

Both tolerate engines created via ``__new__`` in tests (no ``__init__`` ran).
"""

from __future__ import annotations


class LedgerMixin:
    @property
    def ledger(self):
        """This engine's revision ledger client (``GraphLedger``, spec 213), made on first use and kept. Its methods are described in the
        User Guide's revision ledger section. ``verify(*, adopt=False, actor="system:ledger-verify")`` compares the
        ledger's replay with the tables, node by graph, and returns a result whose ``.result`` is ``'equal'`` or
        ``'diverges'``; each ``DiffEntry`` in a difference has a ``graph`` (``None`` is the default graph). Since 4.8.0 it
        also checks the revisions' hash chain (``.chain``, which names the revision and record that fail) and
        ``.ok`` is both; ``seal()`` gives a ledger from before 4.8.0 its chain, ``anchor()`` is what to keep outside
        IVG to prove the history was not cut short, and ``state_root(revision_id)`` is the published state root
        (docs/ledger-state-root.md). ``diff_report(from_id, to_id)`` is ``diff`` in review terms: ``added``,
        ``changed``, ``missing``, ``unreadable`` and ``resolved``, with the count of redacted records in the range.

        Making it reads nothing from the database; its methods (``enable``, ``commit``, ``history``,
        ``verify`` and the rest) call the server.
        """
        obj = self.__dict__.get("_ledger_obj")
        if obj is None:
            from ..ledger.client import GraphLedger

            obj = GraphLedger(self)
            self.__dict__["_ledger_obj"] = obj
        return obj

    @property
    def _ledger_guard(self):
        guard = self.__dict__.get("_ledger_guard_obj")
        if guard is None:
            from ..ledger.guard import LedgerGuard

            guard = LedgerGuard(self)
            self.__dict__["_ledger_guard_obj"] = guard
        return guard

    def _ledger_status(self, errors=None):
        """Build a LedgerStatus for EngineStatus (FR-050). Never raises: a read that fails is reported to ``errors``
        (``status().errors``) when given, and the field keeps its default (4.6.0 R160: both reads were silent)."""
        from ..status import LedgerStatus

        try:
            meta = self.ledger.meta()
        except Exception as e:
            if errors is not None:
                errors.append(f"ledger status probe failed (meta): {e}")
            return LedgerStatus()
        st = LedgerStatus(
            state=str(meta.get("state", "never-enabled")),
            strict=bool(meta.get("strict", False)),
            head_seq=int(meta.get("head_seq") or 0),
            head_id=meta.get("head_id") or None,
        )
        if st.state == "never-enabled":
            return st
        try:
            c = self.ledger.stats()
            st.commits_ok = c.commits_ok
            st.replays_idem = c.replays_idem
            st.unchanged_commits = c.unchanged_commits
            st.rejections = dict(c.rejections)
            st.last_verify_ms = c.last_verify_ms
            st.last_verify_result = c.last_verify_result
        except Exception as e:
            if errors is not None:
                errors.append(f"ledger status probe failed (stats): {e}")
        return st


def ledger_check(obj, kind: str) -> None:
    """Strict-mode check that tolerates mixin-only or __new__-created objects (no guard → no-op)."""
    try:
        guard = obj._ledger_guard
    except Exception:
        return
    if guard is not None:
        guard.check_structural_write(kind)


def ledger_strict(obj) -> bool:
    try:
        guard = obj._ledger_guard
    except Exception:
        return False
    return bool(guard is not None and guard.is_strict())
