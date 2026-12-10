"""Spec 266: the class behind the SET-from-expression functions (Graph.KG.Cypher.TypedSet) reads no table or global.

legacy.PURE_CLASSES puts it among the classes a routine may name and still read nothing outside the caller's SQL
privileges, so its functions need no privilege check and are on the read path. That holds only while its source names
no global, uses no indirection, and names no class but the dynamic entities, exceptions and the functions of
CREATE FUNCTION that read nothing themselves.
"""

from __future__ import annotations

import re
from pathlib import Path

from iris_vector_graph._engine import legacy

SRC = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "Cypher" / "TypedSet.cls"


def _code():
    return legacy._code(SRC.read_text(encoding="utf-8"))


def test_the_pure_classes_are_this_one():
    assert legacy.PURE_CLASSES == {"Graph.KG.Cypher.TypedSet"}


def test_it_names_no_global_and_uses_no_indirection():
    code = _code()
    assert not legacy._GLOBAL_REF.search(code)
    assert not legacy._INDIRECTION.search(legacy._STRING.sub('""', code))


def test_every_class_it_names_reads_within_privileges():
    bodies = legacy._routine_bodies()
    generated = {"Graph.KG.func" + r.replace("_", ""): r for r in bodies}
    named = set(re.findall(r"##class\(([%\w.]+)\)", _code())) - {"Graph.KG.Cypher.TypedSet"}
    assert named, "the source was read"
    for cls in named:
        if cls in legacy._WITHIN_PRIVILEGES:
            continue
        assert cls in generated, cls
        assert legacy._reads_within_privileges(generated[cls], bodies), cls


def test_its_functions_are_on_the_read_path():
    names = set(legacy.read_path_routines())
    assert {"CY_TMARK_X", "CY_TARITH_X", "CY_TLIST_X", "CY_PVAL_X", "CY_PLETTER_X", "CY_QSET_X",
            "CY_QWRITES_X"} <= names
