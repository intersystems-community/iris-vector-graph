"""test_234's pre-234 downgrade turns typed storage off in the namespace it runs in (``^IVG.Typed("on")``) and its
``finally`` turns it back on. In gate 1 on fa515166 the downgrade's assert failed ("could not drop ekey") before
``typed`` was bound, so the ``finally`` raised UnboundLocalError and the namespace was left untyped for every file
after it. Pinned on the source: ``typed`` is read before the ``try``, and the restore runs even when the
``finally``'s migration back raises."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "test_234_multigraph_storage_e2e.py"


def _test_fn() -> ast.FunctionDef:
    tree = ast.parse(SRC.read_text())
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "test_upgrade_from_pre_234")


def _assigns(node, name: str) -> bool:
    return any(isinstance(t, ast.Name) and t.id == name for n in ast.walk(node) if isinstance(n, ast.Assign)
               for t in n.targets)


def test_typed_is_bound_before_the_try_whose_finally_restores_it():
    fn = _test_fn()
    tries = [i for i, s in enumerate(fn.body) if isinstance(s, ast.Try)]
    assert tries, "test_upgrade_from_pre_234 has no try/finally"
    first_try = tries[0]
    assert any(_assigns(s, "typed") for s in fn.body[:first_try]), "typed is bound only inside the try"
    assert not any(_assigns(s, "typed") for s in fn.body[first_try:]), "typed is bound again inside the try"


def test_the_restore_runs_even_when_the_migration_back_raises():
    fn = _test_fn()
    outer = next(s for s in fn.body if isinstance(s, ast.Try))
    inner = [s for s in outer.finalbody if isinstance(s, ast.Try)]
    assert inner, "the finally has no try/finally of its own around the migration back"
    restore = ast.unparse(ast.Module(body=inner[0].finalbody, type_ignores=[]))
    assert "_restore_adjacency_index(conn, typed)" in restore, restore
