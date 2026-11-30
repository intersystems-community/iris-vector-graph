"""LedgerGuard — strict-mode enforcement for non-ledger structural writes (spec 213, R11).

Reads ``Graph.KG.Ledger.Meta()`` at most once per ``TTL_SECONDS`` and raises
:class:`LedgerStrictModeError` when the ledger is enabled in strict mode.

The ledger is absent, and writes go through, when there is nothing to read it with (an engine with no Native API
connection, which is what an engine built against a mock is) or the ledger class is not deployed. A read that was made
and failed (the dictionary read, the ``Meta`` call, an answer that is not a state) is not absent: it raises
:class:`LedgerVerificationReadError` naming the read, so a structural write is refused and a strict ledger is never
written around by a failing read (spec 265 FR-014). A failed read is not cached: the next write reads again.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Optional

from iris_vector_graph._dictionary import compiled_class_exists

from .errors import LedgerStrictModeError, LedgerVerificationReadError

logger = logging.getLogger("iris_vector_graph.ledger")

LEDGER_CLASS = "Graph.KG.Ledger"
TTL_SECONDS = 5.0
_ABSENT: Dict[str, Any] = {"state": "never-enabled", "strict": False}


class LedgerGuard:
    def __init__(self, engine, ttl: float = TTL_SECONDS):
        self._engine = engine
        self._ttl = ttl
        self._cached: Optional[Dict[str, Any]] = None
        self._cached_at: float = 0.0
        self._class_present: Optional[bool] = None

    # -- probe -----------------------------------------------------------------

    def refresh(self) -> None:
        self._cached = None
        self._cached_at = 0.0

    def _probe(self) -> Dict[str, Any]:
        now = time.monotonic()
        if self._cached is not None and (now - self._cached_at) < self._ttl:
            return self._cached
        meta: Dict[str, Any] = _ABSENT
        try:
            iris_obj = self._engine._iris_obj()
        except Exception as e:
            # nothing to read the ledger with (no Native API connection: a mock, or a DB-API-only engine): there is
            # no ledger to be strict about through this engine
            logger.debug("ledger guard: no native connection to read the ledger with (%s: %s)", type(e).__name__, e)
            iris_obj = None
        if iris_obj is not None:
            try:
                if self._class_present is None:
                    # Asked in SQL (iris_vector_graph/_dictionary.py): %SYSTEM.OBJ.Exists is not reachable through
                    # the Native API on all builds, and a %-method is not safe from every host.
                    # A user refused the dictionary SELECT is answered over iris_obj (R206)
                    self._class_present = compiled_class_exists(self._engine.conn, LEDGER_CLASS, native=iris_obj)
                if self._class_present:
                    raw = iris_obj.classMethodValue(LEDGER_CLASS, "Meta")
                    parsed = json.loads(str(raw)) if raw else {}
                    if isinstance(parsed, dict) and parsed.get("ok") is False:
                        raise ValueError(f"{parsed.get('error')}: {parsed.get('reason')}")
                    if isinstance(parsed, dict) and parsed:
                        meta = parsed
            except Exception as e:
                # not cached, and not "absent": a strict ledger must not be written around by a failing read
                raise LedgerVerificationReadError(
                    f"could not read the ledger's state (Meta): {type(e).__name__}: {e}; "
                    "a structural write is refused until it can be read"
                ) from e
        self._cached = meta
        self._cached_at = now
        return meta

    # -- queries ---------------------------------------------------------------

    def state(self) -> str:
        return str(self._probe().get("state", "never-enabled"))

    def is_enabled(self) -> bool:
        return self.state() == "enabled"

    def is_strict(self) -> bool:
        m = self._probe()
        return str(m.get("state")) == "enabled" and bool(m.get("strict", False))

    # -- enforcement -----------------------------------------------------------

    def check_structural_write(self, kind: str = "") -> None:
        if self.is_strict():
            self.count_rejection("rej_strict_block")
            raise LedgerStrictModeError(
                f"ledger strict mode: structural write '{kind}' rejected; commit a changeset via engine.ledger"
            )

    def count_rejection(self, kind: str) -> None:
        # a statistic: the refusal that called this stands whether or not it was counted, and the cause is logged
        try:
            self._engine._iris_obj().classMethodValue(LEDGER_CLASS, "Count", kind)
        except Exception as e:
            logger.warning("ledger guard: could not count the rejection %r (%s: %s)", kind, type(e).__name__, e)


__all__ = ["LedgerGuard", "TTL_SECONDS"]
