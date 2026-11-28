"""4.7.2: the E2E files that load the synthetic typed graph run in a `Graph_KG` namespace.

`tests/helpers/typed_graph_472.py` writes `Graph_KG.*` tables. Two 4.7.2 files used `ns460alt.requires_namespace`, which
is the gate's "rag" group (IVG set up with `schema_prefix="RAG"`), then skipped themselves with "the synthetic graph
loader writes the Graph_KG schema"; in gate mode an unlisted skip is an error, so they never ran. A file that uses the
loader needs the gate's "primary" group (`ns463.requires_namespace`) and no other, and must not skip for the schema.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e import gate

E2E = Path(__file__).resolve().parents[1] / "e2e"
LOADER_FILES = sorted(p for p in E2E.glob("test_*.py") if "typed_graph_472" in p.read_text())
NAMED = ("test_472_label_or_hop_e2e.py", "test_472_vlp_five_hops_e2e.py")


def test_the_loader_files_include_the_two_that_never_ran():
    assert {p.name for p in LOADER_FILES} >= set(NAMED)


@pytest.mark.parametrize("path", LOADER_FILES, ids=lambda p: p.name)
def test_a_file_that_uses_the_graph_kg_loader_is_in_the_primary_group_only(path):
    assert gate.needs(path.read_text()) == {"primary"}


@pytest.mark.parametrize("path", LOADER_FILES, ids=lambda p: p.name)
def test_and_does_not_use_the_rag_helper(path):
    assert "ns460alt" not in path.read_text()
