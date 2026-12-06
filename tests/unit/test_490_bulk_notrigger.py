"""4.9.0 item 11: ``BulkLoader.load_edges``' ``%NOINDEX %NOCHECK`` insert skips the ``ekey_outside_multigraph`` row
trigger (``%NOTRIGGER``): its rows name no ekey, so they land at 0 and the trigger would refuse none of them, and the
trigger costs about a tenth of this insert (~1 us of ~10 us a row, measured on ivg-iris-enterprise 2026-12-06).

``%NOTRIGGER`` takes the %NOTRIGGER admin privilege, which a user granted %NOINDEX and %NOCHECK need not hold. The
loader asks once with a statement that writes no row, and without the privilege inserts as before, the trigger firing
(tests/e2e/test_490_ekey_trigger_e2e.py loads as such a user).
"""

from unittest.mock import MagicMock

import pytest

from iris_vector_graph.bulk_loader import BulkLoader

EDGE = [("A", "KNOWS", "B", None)]
REFUSED = Exception("[SQLCODE: <-99>:<Privilege violation>] [%msg: <User LOADER is not privileged for the operation: "
                    "%NOTRIGGER>]")


def _loader(probe_error=None):
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value = cur
    sent, inserts = [], []

    def execute(sql, *args):
        sent.append(sql)
        if probe_error is not None and "%NOTRIGGER" in sql:
            raise probe_error

    cur.execute.side_effect = execute
    cur.executemany.side_effect = lambda sql, batch: inserts.append(sql)
    cur.fetchall.return_value = []
    cur.fetchone.return_value = (0,)
    return BulkLoader(conn), sent, inserts


def _edge_inserts(inserts):
    return [s for s in inserts if "rdf_edges" in s]


def test_the_noindex_insert_skips_the_trigger_when_the_privilege_is_held():
    loader, sent, inserts = _loader()
    stats = loader.load_edges(EDGE)
    (sql,) = _edge_inserts(inserts)
    assert sql.startswith("INSERT %NOINDEX %NOCHECK %NOTRIGGER INTO"), sql
    assert stats["edges"] == 1
    probes = [s for s in sent if "%NOTRIGGER" in s]
    assert len(probes) == 1 and "WHERE 1 = 0" in probes[0], probes


def test_without_the_privilege_the_load_goes_in_with_the_trigger():
    loader, sent, inserts = _loader(REFUSED)
    stats = loader.load_edges(EDGE)
    (sql,) = _edge_inserts(inserts)
    assert sql.startswith("INSERT %NOINDEX %NOCHECK INTO"), sql
    assert stats["edges"] == 1


def test_the_answer_is_asked_once_per_loader():
    loader, sent, inserts = _loader(REFUSED)
    loader.load_edges(EDGE)
    loader.load_edges([("A", "LIKES", "B", None)])
    assert len([s for s in sent if "%NOTRIGGER" in s]) == 1


def test_another_failure_of_the_probe_is_not_taken_for_a_missing_privilege():
    loader, sent, inserts = _loader(Exception("[SQLCODE: <-30>:<Table or view not found>]"))
    with pytest.raises(Exception, match="-30"):
        loader.load_edges(EDGE)
    assert not _edge_inserts(inserts)


def test_the_plain_insert_asks_nothing_and_keeps_the_trigger():
    loader, sent, inserts = _loader()
    loader.load_edges(EDGE, use_noindex=False)
    (sql,) = _edge_inserts(inserts)
    assert sql.startswith("INSERT INTO"), sql
    assert not [s for s in sent if "%NOTRIGGER" in s]
