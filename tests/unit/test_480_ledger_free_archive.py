"""The E2E helper that takes a snapshot archive without its ledger (tests/e2e/ledger_free_archive.py). No IRIS.

Two E2E tests whose subject is not the ledger restore an archive into a namespace another test left ledger history in.
The helper drops the ledger's global files and nothing else; what it keeps is held to what `restore_snapshot` itself
counts as a ledger, so a ledger file the helper missed would fail here and not only in a live restore.
"""

from __future__ import annotations

import json
import zipfile

import pytest

from iris_vector_graph._engine.snapshot import _archive_holds_ledger, snapshot_globals
from tests.e2e import ledger_free_archive as lfa


def _archive(tmp_path, schema):
    path = str(tmp_path / "a.ivgsnap")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("metadata.json", json.dumps({"tables": {}, "globals": {}}))
        zf.writestr("sql/Graph_KG_rdf_edges.ndjson", "")
        for name, _ in snapshot_globals(schema):
            zf.writestr(f"globals/{name}.ndjson", "")
    return path


@pytest.mark.parametrize("schema", ["Graph_KG", "IVGALT"])
def test_the_ledger_files_go_and_the_registration_and_the_graph_stay(tmp_path, schema):
    path = _archive(tmp_path, schema)
    names_before = zipfile.ZipFile(path).namelist()
    assert "globals/IVG.Ledger.ndjson" in names_before

    dropped = lfa.without_ledger(path)

    kept = zipfile.ZipFile(path).namelist()
    assert set(names_before) - set(kept) == set(dropped)
    assert "globals/IVG.Ledger.ndjson" in dropped
    assert len(dropped) == 4  # ^IVG.Ledger and the two classes' D, I and D storage
    for must_stay in (
        "metadata.json",
        "sql/Graph_KG_rdf_edges.ndjson",
        "globals/KG.ndjson",
        "globals/NKG.ndjson",
        "globals/IVG.TemporalStructural.ndjson",
        "globals/IVG.GraphMode.ndjson",
    ):
        assert must_stay in kept, must_stay
    held = [n.replace("globals/", "").replace(".ndjson", "") for n in kept if n.startswith("globals/")]
    assert not _archive_holds_ledger(held, schema)


def test_an_archive_with_no_ledger_is_left_as_it_is(tmp_path):
    path = str(tmp_path / "b.ivgsnap")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("metadata.json", "{}")
        zf.writestr("globals/KG.ndjson", "x")
    assert lfa.without_ledger(path) == []
    assert sorted(zipfile.ZipFile(path).namelist()) == ["globals/KG.ndjson", "metadata.json"]
