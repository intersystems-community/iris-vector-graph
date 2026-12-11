"""Spec 266 gate (test_480_cs_list_plus_e2e `SET n.res = [[1]] + [2]`): TypedSet.Push spreads a list element by element.

%DynamicArray.%Push(value, type) takes a type for a scalar only; a nested list or map element with its iterator type
("array", "object") raised <ILLEGAL VALUE> (Push+4), so `[[1]] + [2]` failed CY_TARITH_X (-149) where 4.8.0 stored
[[1], 2]. An object element is pushed as itself; a scalar keeps its type (a JSON null, boolean, number or string).
The live answer is test_480_cs_list_plus_e2e's `[[1]] + [2]` cell.
"""

from __future__ import annotations

import re
from pathlib import Path

from iris_vector_graph._engine import legacy

SRC = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "Cypher" / "TypedSet.cls"


def _method(name: str) -> str:
    code = legacy._code(SRC.read_text(encoding="utf-8"))
    start = code.index(f"ClassMethod {name}(")
    return code[start:code.index("\n}\n", start)]


def test_the_spread_pushes_an_object_element_without_a_type():
    push = _method("Push")
    spread = push[push.index("If pSpread"):push.index("If pKind = \"null\"")]
    assert "Do pL.%Push(tE, tT)" in spread
    assert re.search(r"If \$IsObject\(tE\) \{\s*Do pL\.%Push\(tE\)\s*\} Else \{\s*Do pL\.%Push\(tE, tT\)\s*\}", spread), spread


def test_no_iterated_element_is_pushed_with_its_type_unguarded():
    """Every %GetNext(.k, .v, .t) loop in the class pushes an object value without its type."""
    code = legacy._code(SRC.read_text(encoding="utf-8"))
    for m in re.finditer(r"%GetNext\(\.\w+, \.(\w+), \.(\w+)\)", code):
        v, t = m.groups()
        body = code[m.end():code.index("\n\t\t}", m.end())]
        for push in re.finditer(rf"%(Push|Set)\([^()]*\b{v}, {t}\)", body):
            assert f"$IsObject({v})" in body[:push.start()], body
