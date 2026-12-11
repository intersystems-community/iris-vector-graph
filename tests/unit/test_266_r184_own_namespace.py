"""4.9.0 gate (seq-gw1): test_460_r184_default_graph_scope_e2e.py empties its namespace (Graph.KG.Eraser.EraseAll)
and left its graph behind. In the primary namespace every primary file on a worker shares, that wiped their data and
left three :R edges that test_480_cm_unwind_merge_e2e.py then counted. It runs in a gate group of its own, exclusive,
and its module fixture removes what it wrote."""

from __future__ import annotations

import ast
from pathlib import Path

from tests.e2e import gate

E2E = Path(__file__).resolve().parents[1] / "e2e"
R184 = E2E / "test_460_r184_default_graph_scope_e2e.py"
CM = E2E / "test_480_cm_unwind_merge_e2e.py"


def test_r184_needs_only_its_own_exclusive_group():
    assert gate.needs(R184.read_text()) == {"r184"}
    assert gate.GROUPS["r184"].exclusive
    assert gate.GROUPS["r184"].kind == "graph_kg"


def test_no_other_file_reads_the_r184_namespace():
    readers = {p.name for p in E2E.glob("test_*.py") if "r184" in gate.needs(p.read_text())}
    assert readers == {R184.name}


def _engine_fixture_teardown_calls() -> set:
    tree = ast.parse(R184.read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "engine")
    after_yield, seen = set(), False
    for node in ast.walk(fn):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Yield):
            seen = True
    assert seen, "the engine fixture yields"
    # every call made in the finally of the try around the yield
    for node in ast.walk(fn):
        if isinstance(node, ast.Try) and any(isinstance(s, ast.Expr) and isinstance(s.value, ast.Yield) for s in node.body):
            for stmt in node.finalbody:
                for c in ast.walk(stmt):
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute):
                        after_yield.add(c.func.attr)
    return after_yield


def test_r184_teardown_removes_its_graph_and_nodes():
    calls = _engine_fixture_teardown_calls()
    assert {"erase_graph", "delete_node", "close"} <= calls, calls


def test_cm_counts_only_its_own_edges():
    src = CM.read_text()
    assert "MATCH ()-[r:R]->()" not in src
    assert "MATCH (:CMA)-[r:R]->(:CMB) RETURN count(r)" in src
