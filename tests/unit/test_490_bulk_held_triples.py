"""4.9.0 item 11, the bulk route: ``BulkLoader.load_edges`` never writes a second row for a triple its graph holds.

``skip_existing=False`` used to skip the read of the graph's triples, and with ``use_noindex=True`` its
``INSERT %NOINDEX %NOCHECK`` then wrote a second row at ekey 0 for a held triple, a pair the unique key cannot tell apart
(tests/e2e/test_490_one_ekey_pair_reads_e2e.py). Every path reads the held triples now, and a held one, like a
duplicate inside the call, is skipped and counted in ``stats["skipped"]``. Against IRIS:
tests/e2e/test_490_bulk_no_pair_e2e.py.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph.bulk_loader import BulkLoader

HELD = ("n1", "TREATS", "n2")


def _loader(held=(HELD,)):
    """A loader whose cursor answers the held-triple read with ``held`` and every other read with nothing; ``sqls``
    lists the statements it ran."""
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    sqls = []
    state = {"last": ""}

    def execute(sql, params=None):
        sqls.append(sql)
        state["last"] = sql

    def fetchall():
        return list(held) if state["last"].startswith("SELECT s, p, o_id") else []

    cursor.execute.side_effect = execute
    cursor.fetchall.side_effect = fetchall
    cursor.fetchone.return_value = (0,)
    loader = BulkLoader(conn, batch_size=100)
    return loader, sqls


def _load(loader, edges, **kw):
    written = []

    def batch(cursor, sql, params, label="", commit_per_batch=True):
        if label == "Edges":
            written.extend(tuple(p[1:4]) for p in params)
        return len(params)

    with patch.object(loader, "_executemany_batched", side_effect=batch), \
            patch.object(loader, "_refuse_in_caller_transaction"):
        stats = loader.load_edges(edges, **kw)
    return stats, written


@pytest.mark.parametrize("use_noindex", [True, False], ids=["noindex-nocheck", "plain-insert"])
@pytest.mark.parametrize("skip_existing", [True, False])
def test_a_held_triple_is_skipped_and_counted_on_every_path(use_noindex, skip_existing):
    loader, sqls = _loader()
    edges = [("n1", "TREATS", "n2", {"since": 2021}), ("n1", "TARGETS", "n3", None)]
    stats, written = _load(loader, edges, use_noindex=use_noindex, skip_existing=skip_existing)
    assert written == [("n1", "TARGETS", "n3")]
    assert stats["edges"] == 1
    assert stats["skipped"] == 1
    assert any(s.startswith("SELECT s, p, o_id") for s in sqls), "the held triples were not read"


@pytest.mark.parametrize("use_noindex", [True, False], ids=["noindex-nocheck", "plain-insert"])
def test_two_equal_triples_in_one_call_write_one_row(use_noindex):
    loader, _ = _loader(held=())
    edges = [("a", "R", "b", {"since": 2020}), ("a", "R", "b", {"since": 2021}), ("a", "R", "c", None)]
    stats, written = _load(loader, edges, use_noindex=use_noindex, skip_existing=False)
    assert written == [("a", "R", "b"), ("a", "R", "c")]
    assert (stats["edges"], stats["skipped"]) == (2, 1)


def test_a_duplicate_in_the_call_and_a_held_triple_both_count():
    loader, _ = _loader()
    edges = [HELD + (None,), HELD + ({"w": 1},), ("n1", "R", "n4", None), ("n1", "R", "n4", None)]
    stats, written = _load(loader, edges, skip_existing=False)
    assert written == [("n1", "R", "n4")]
    assert (stats["edges"], stats["skipped"]) == (1, 3)


def test_a_duplicate_the_insert_refuses_counts_as_skipped_too():
    """The plain INSERT's path: a row the unique key refuses (a writer that won the race) is skipped by the batch
    executor, and counted with the rest."""
    loader, _ = _loader(held=())

    def batch(cursor, sql, params, label="", commit_per_batch=True):
        if label == "Edges":
            loader._skipped = 1
            return len(params) - 1
        return len(params)

    with patch.object(loader, "_executemany_batched", side_effect=batch), \
            patch.object(loader, "_refuse_in_caller_transaction"):
        stats = loader.load_edges([("a", "R", "b", None), ("a", "R", "c", None)], use_noindex=False)
    assert (stats["edges"], stats["skipped"]) == (1, 1)
