"""4.8.0: the quick tier. scripts/dev/quick_tier.py picks the E2E files a change can reach.

A developer runs the quick tier on every commit: the whole unit suite under pytest-xdist, plus the E2E files that
import a changed module (or mention a changed ObjectScript class), plus a small fixed smoke set of E2E files that
cover the main flows. It is a heuristic for fast feedback, and says so: an E2E file that reaches a changed helper only
through the engine is not found, so `scripts/ci-parity.sh` before a push and the full E2E before a release stay
required (docs/dev/TESTING_POLICY.md, "Tiers").

The cases build a small tree to check the rules, then check the real repository: the smoke files exist, a change to a
real module selects the files that import it, and the selection never comes back empty for a source change.
"""

from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("quick_tier", REPO / "scripts" / "dev" / "quick_tier.py")
qt = importlib.util.module_from_spec(_spec)
sys.modules["quick_tier"] = qt
_spec.loader.exec_module(qt)


def _tree(tmp_path: Path, files: dict) -> Path:
    for rel, src in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(src))
    return tmp_path


BASE = {
    "iris_vector_graph/__init__.py": "",
    "iris_vector_graph/engine.py": "",
    "iris_vector_graph/cypher/__init__.py": "",
    "iris_vector_graph/cypher/translator.py": "",
    "iris_vector_graph/text_search.py": "",
    "iris_src/src/Graph/KG/Eraser.cls": "Class Graph.KG.Eraser {}",
    "tests/e2e/test_a_e2e.py": "from iris_vector_graph.cypher.translator import T\n",
    "tests/e2e/test_b_e2e.py": "from iris_vector_graph.cypher import translator\n",
    "tests/e2e/test_c_e2e.py": "import iris_vector_graph.text_search as ts\n",
    "tests/e2e/test_d_e2e.py": "from iris_vector_graph import IRISGraphEngine\nnative.classMethodValue('Graph.KG.Eraser', 'EraseAll')\n",
    "tests/e2e/test_e_e2e.py": "x = 1\n",
    "tests/e2e/test_smoke_e2e.py": "x = 1\n",
}


@pytest.fixture
def tree(tmp_path):
    return _tree(tmp_path, BASE)


def _sel(tree, changed, **kw):
    return qt.select(changed, tree, smoke=["tests/e2e/test_smoke_e2e.py"], **kw)


def test_imports_of_reads_dotted_modules_and_from_imports_of_submodules():
    src = ("import iris_vector_graph.text_search as ts\nfrom iris_vector_graph.cypher import translator\n"
           "from iris_vector_graph.cypher.translator import T\nfrom iris_vector_graph import engine, IRISGraphEngine\n"
           "import os\n")
    got = qt.imports_of(src)
    assert {"iris_vector_graph.text_search", "iris_vector_graph.cypher.translator", "iris_vector_graph.cypher",
            "iris_vector_graph.engine", "iris_vector_graph"} <= got
    assert "os" not in got


def test_a_changed_module_selects_the_files_that_import_it_and_the_smoke_set(tree):
    sel = _sel(tree, ["iris_vector_graph/cypher/translator.py"])
    assert sel.files == ["tests/e2e/test_a_e2e.py", "tests/e2e/test_b_e2e.py", "tests/e2e/test_smoke_e2e.py"]
    assert sel.unmapped == []


def test_a_changed_e2e_file_selects_itself(tree):
    assert _sel(tree, ["tests/e2e/test_e_e2e.py"]).files == ["tests/e2e/test_e_e2e.py"]


def test_a_changed_class_selects_the_files_that_name_it(tree):
    sel = _sel(tree, ["iris_src/src/Graph/KG/Eraser.cls"])
    assert "tests/e2e/test_d_e2e.py" in sel.files and "tests/e2e/test_smoke_e2e.py" in sel.files


def test_a_source_module_nothing_imports_falls_back_to_the_smoke_set_and_says_so(tree):
    (tree / "iris_vector_graph" / "lonely.py").write_text("")
    sel = _sel(tree, ["iris_vector_graph/lonely.py"])
    assert sel.files == ["tests/e2e/test_smoke_e2e.py"]
    assert sel.unmapped == ["iris_vector_graph/lonely.py"]


def test_a_module_most_files_import_is_central_and_runs_the_smoke_set_only(tree):
    sel = _sel(tree, ["iris_vector_graph/cypher/translator.py"], central_over=1)
    assert sel.files == ["tests/e2e/test_smoke_e2e.py"]
    assert sel.central == ["iris_vector_graph/cypher/translator.py"]


@pytest.mark.parametrize("changed", [["docs/USER_GUIDE.md"], ["scripts/dev/foo.sh"], ["README.md"], []])
def test_changes_with_no_code_behind_them_select_no_e2e(tree, changed):
    assert _sel(tree, changed).files == []


@pytest.mark.parametrize("changed", [["pyproject.toml"], ["tests/conftest.py"], ["tests/e2e/gate.py"],
                                     ["tests/e2e/conftest.py"], ["tests/xdist_ivg.py"]])
def test_a_change_to_what_every_test_runs_through_asks_for_the_full_tier(tree, changed):
    sel = _sel(tree, changed)
    assert sel.needs_full is True
    assert sel.files == ["tests/e2e/test_smoke_e2e.py"]


def test_files_are_sorted_and_unique(tree):
    sel = _sel(tree, ["iris_vector_graph/cypher/translator.py", "iris_vector_graph/cypher/translator.py",
                      "tests/e2e/test_a_e2e.py"])
    assert sel.files == sorted(set(sel.files))


# --------------------------------------------------------------------------- the real repository


def test_every_smoke_file_exists_and_is_an_e2e_file():
    assert len(qt.SMOKE) >= 10
    for rel in qt.SMOKE:
        assert (REPO / rel).is_file(), rel
        assert rel.startswith("tests/e2e/test_")


def test_the_smoke_set_is_small_enough_to_run_on_every_commit():
    """Test counts from collection: the smoke set must stay a few hundred tests, not thousands."""
    total = sum((REPO / rel).read_text().count("\ndef test_") + (REPO / rel).read_text().count("\n    def test_")
                for rel in qt.SMOKE)
    assert 20 <= total <= 400, total


def test_a_real_module_selects_the_real_files_that_import_it():
    sel = qt.select(["iris_vector_graph/text_search.py"], REPO)
    importers = [p.relative_to(REPO).as_posix() for p in (REPO / "tests" / "e2e").glob("test_*.py")
                 if "iris_vector_graph.text_search" in qt.imports_of(p.read_text())]
    assert importers, "pick another module: nothing imports text_search"
    assert set(importers) <= set(sel.files)
    assert set(qt.SMOKE) <= set(sel.files)


def test_every_source_module_gets_a_selection_never_an_empty_one():
    mods = [p.relative_to(REPO).as_posix() for p in (REPO / "iris_vector_graph").rglob("*.py")]
    assert len(mods) > 100
    for m in mods:
        assert qt.select([m], REPO).files, m


def test_every_objectscript_class_gets_a_selection_never_an_empty_one():
    classes = [p.relative_to(REPO).as_posix() for p in (REPO / "iris_src").rglob("*.cls")]
    assert len(classes) > 50
    for c in classes:
        assert qt.select([c], REPO).files, c


def test_a_class_selects_the_e2e_files_that_name_it():
    sel = qt.select(["iris_src/src/Graph/KG/PageRank.cls"], REPO)
    named = [p.relative_to(REPO).as_posix() for p in (REPO / "tests" / "e2e").glob("test_*.py")
             if "Graph.KG.PageRank" in p.read_text()]
    assert named and set(named) <= set(sel.files)
