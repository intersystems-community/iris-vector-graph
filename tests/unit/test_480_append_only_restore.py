"""Spec 265 story 7: a snapshot restore does not lay an archive's history over the history that is there. No IRIS.

`restore_snapshot` writes the archive's `^IVG.Ledger` and the ledger tables' storage with plain global sets, which bypass
the immutability triggers. Into a ledger that already has revisions that is a rewrite of history (records of the archive
overwrite records of the ledger, the head moves back) by an interface IVG owns. It is refused before anything is erased
or written, in both modes. A restore into a database whose ledger holds no revision, or of an archive that holds no
ledger, is what it always was.
"""

from __future__ import annotations

import json
import os
from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph.ledger.errors import LedgerError, LedgerHistoryExistsError, LedgerVerificationReadError
from tests.unit.test_snapshot_restore_unit import _make_snapshot_engine, _make_snapshot_zip

SQL = {f"sql/Graph_KG_{t}.ndjson": "" for t in ("nodes", "rdf_edges", "rdf_labels", "rdf_props", "rdf_reifications")}
LEDGER_GLOBAL = {"globals/IVG.Ledger.ndjson": (json.dumps({"k": ["head"], "v": "3"}) + "\n").encode()}
OTHER_GLOBAL = {"globals/KG.ndjson": (json.dumps({"k": ["sub1"], "v": "x"}) + "\n").encode()}


def _engine(head_seq=3, class_present=True, meta_error=None):
    eng, conn, cursor = _make_snapshot_engine()
    eng.erase_all = MagicMock(return_value={})
    eng._import_global_from_ndjson = MagicMock(return_value=1)
    ledger = MagicMock()
    if meta_error:
        ledger.meta.side_effect = meta_error
    else:
        ledger.meta.return_value = {"ok": True, "state": "enabled" if head_seq else "never-enabled", "head_seq": head_seq}
    eng.__dict__["_ledger_obj"] = ledger
    patcher = patch("iris_vector_graph._engine.snapshot.compiled_class_exists", return_value=class_present)
    return eng, ledger, patcher


def _restore(eng, patcher, files, merge):
    path = _make_snapshot_zip(SQL, files)
    try:
        with patcher:
            return eng.restore_snapshot(path, merge=merge)
    finally:
        os.unlink(path)


@pytest.mark.parametrize("merge", [False, True])
def test_an_archive_with_a_ledger_into_a_ledger_with_history_is_refused_and_nothing_is_touched(merge):
    eng, ledger, patcher = _engine(head_seq=3)
    with pytest.raises(LedgerHistoryExistsError) as exc:
        _restore(eng, patcher, LEDGER_GLOBAL, merge)
    msg = str(exc.value)
    assert "3 revision" in msg and "history" in msg
    assert isinstance(exc.value, LedgerError)
    eng.erase_all.assert_not_called()
    eng._import_global_from_ndjson.assert_not_called()


@pytest.mark.parametrize("merge", [False, True])
def test_the_ledger_tables_storage_in_an_archive_counts_as_a_ledger(merge):
    eng, ledger, patcher = _engine(head_seq=2)
    files = {"globals/Graph.KG.LedgerRevisionD.ndjson": (json.dumps({"k": [1], "v": "x"}) + "\n").encode()}
    with pytest.raises(LedgerHistoryExistsError):
        _restore(eng, patcher, files, merge)
    eng.erase_all.assert_not_called()


@pytest.mark.parametrize("merge", [False, True])
def test_an_archive_with_a_ledger_into_a_database_whose_ledger_is_empty_restores(merge):
    eng, ledger, patcher = _engine(head_seq=0)
    result = _restore(eng, patcher, LEDGER_GLOBAL, merge)
    assert "IVG.Ledger" in result["restored_globals"]
    assert eng.erase_all.called is (not merge)


def test_an_archive_with_no_ledger_into_a_ledger_with_history_restores_as_before_and_does_not_ask():
    eng, ledger, patcher = _engine(head_seq=3)
    result = _restore(eng, patcher, OTHER_GLOBAL, merge=False)
    assert result["restored_globals"] == ["KG"]
    ledger.meta.assert_not_called()
    eng.erase_all.assert_called_once()


def test_a_database_without_the_ledger_classes_has_no_history_to_protect():
    eng, ledger, patcher = _engine(head_seq=3, class_present=False)
    result = _restore(eng, patcher, LEDGER_GLOBAL, merge=False)
    assert "IVG.Ledger" in result["restored_globals"]
    ledger.meta.assert_not_called()


def test_a_ledger_whose_state_cannot_be_read_stops_the_restore_before_it_erases_anything():
    eng, ledger, patcher = _engine(meta_error=LedgerVerificationReadError("could not read the ledger's state"))
    with pytest.raises(LedgerVerificationReadError):
        _restore(eng, patcher, LEDGER_GLOBAL, merge=False)
    eng.erase_all.assert_not_called()
    eng._import_global_from_ndjson.assert_not_called()
