"""A mock Native connection that answers the ledger guard's one question the way a server with no ledger does.

``LedgerGuard._probe`` (iris_vector_graph/ledger/guard.py) reads ``Graph.KG.Ledger.Meta()`` before every structural
write. Since 4.8.0 a read that fails, or an answer that is not a state, raises ``LedgerVerificationReadError``
instead of passing as "the ledger is absent" (spec 265 FR-014: no ledger code path may catch a read failure and
continue as though nothing was found). A MagicMock Native object answers ``Meta`` with a MagicMock, which is not a
state, so a test that builds an engine over one and calls ``create_node`` or ``create_edge`` now meets that refusal.

The refusal is right and stays. A test that is not about the ledger says what the server would say, through
``ledger_never_enabled``: the same answer ``tests/unit/test_460_status_probes.py`` gives. Every other
``classMethodValue`` call is answered as it was; a ``side_effect`` the test sets goes before this call (a
``return_value`` may go either side).

``tests/unit/test_480_review_guard.py`` tests the guard itself and keeps failing closed on a read that fails.
"""

from __future__ import annotations

import json
from unittest.mock import DEFAULT

LEDGER_CLASS = "Graph.KG.Ledger"

#: What ``Graph.KG.Ledger.Meta()`` answers on a namespace whose ledger was never enabled.
META_NEVER_ENABLED = json.dumps({"ok": True, "state": "never-enabled"})


def ledger_never_enabled(native):
    """Make ``native.classMethodValue(Graph.KG.Ledger, "Meta")`` answer "never enabled"; return ``native``.

    Every other ``classMethodValue`` call is answered by what the mock did before: its ``side_effect`` (a function,
    an exception or an iterator, set before this call) or its ``return_value`` (read at call time, so it may be set
    after). The mock's ``call_args_list`` still records every call, the ``Meta`` read included.
    """
    method = native.classMethodValue
    earlier_effect = method.side_effect

    def answer(cls, name, *args):
        if cls == LEDGER_CLASS and name == "Meta":
            return META_NEVER_ENABLED
        if earlier_effect is None:
            return method.return_value
        if isinstance(earlier_effect, BaseException) or (
            isinstance(earlier_effect, type) and issubclass(earlier_effect, BaseException)
        ):
            raise earlier_effect
        if callable(earlier_effect):
            got = earlier_effect(cls, name, *args)
            return method.return_value if got is DEFAULT else got
        got = next(earlier_effect)
        if isinstance(got, BaseException):
            raise got
        return method.return_value if got is DEFAULT else got

    method.side_effect = answer
    return native


def ledger_deployed(engine):
    """Say, for an engine whose cursor is a mock that cannot answer the class dictionary, that the ledger class is
    deployed, so the guard goes on to read ``Meta`` (which ``ledger_never_enabled`` answers).

    The guard asks the dictionary once and keeps the answer (``LedgerGuard._class_present``); this sets that answer
    where the test's own cursor would otherwise be asked, and fail for a reason that is not the test's subject.
    """
    engine._ledger_guard._class_present = True
    return engine
