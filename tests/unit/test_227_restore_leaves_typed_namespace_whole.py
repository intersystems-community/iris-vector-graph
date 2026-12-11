"""Gate (fa515166, worker gw1): tests/e2e/test_227_migration.py rebuilds the worker's namespace in 3.2.0's shape and
puts it back with `_restore_400`. That ran `initialize_schema()` under `contextlib.suppress(Exception)`, so a setup
that failed left the rebuilt tables (their typed-storage triggers dropped with them) under ^IVG.Typed("on") = 1, and
later files on that worker read every node number as a string. `_restore_400` lets setup raise and then checks the
namespace it leaves: typed storage on means the deployed classes are the ones it was marked for and all four
triggers are declared. The live answer is the solo run of test_227_migration followed by
test_460_node_number_props_e2e and test_460_with_stage_create_e2e.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "test_227_migration.py"


def _function(name: str) -> ast.FunctionDef:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)


def test_restore_lets_setup_raise():
    src = ast.unparse(_function("_restore_400"))
    assert "suppress" not in src and "except" not in src, src
    assert "initialize_schema(" in src, src


def test_restore_checks_the_typed_state_it_leaves():
    src = ast.unparse(_function("_restore_400"))
    assert "_assert_typed_whole(conn)" in src, src
    check = ast.unparse(_function("_assert_typed_whole"))
    for needed in ("'On'", "'Deployed'", "typed_trigger_status"):
        assert needed in check, check
