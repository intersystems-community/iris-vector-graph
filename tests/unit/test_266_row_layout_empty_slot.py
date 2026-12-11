"""Spec 266: TypedProps.RowLayout reads a table whose storage holds an empty slot.

`ALTER TABLE ... DROP COLUMN` leaves the column's storage slot in the class's Data node with an empty Value (the
stored rows keep that list position). RowLayout subscripted its slot map by the lower-cased Value, so an empty one
stopped every CY_TYPED_ID / CY_SORT_ID call of the process with <SUBSCRIPT>RowLayout+14 ("Subscript 1 is ''"),
and the layout was never cached, so each call stopped again (seq-gw1, 27 crashes in
test_460_r240_arith_keeps_number_type_e2e after test_props_value_key_index_e2e dropped val_key). The live check is
tests/e2e/test_266_typed_read_layouts_e2e.py::test_a_dropped_column_leaves_the_layout_readable.
"""

from __future__ import annotations

import re

from iris_vector_graph._engine import legacy
from iris_vector_graph._engine.class_deploy import packaged_class_dir, read_class_sources


def _method(cls: str, name: str) -> str:
    src = legacy._code(read_class_sources(packaged_class_dir())[cls])
    start = src.index(f"ClassMethod {name}(")
    nxt = src.find("ClassMethod ", start + 1)
    return src[start:nxt if nxt > 0 else len(src)]


def _loop(body: str) -> str:
    """The body of RowLayout's For loop over the storage Values."""
    start = body.index("For tI = 1:1:tData.Values.Count() {")
    return body[start:body.index("}", start)]


def test_row_layout_skips_an_empty_storage_value_before_subscripting():
    loop = _loop(_method("Graph.KG.Cypher.TypedProps", "RowLayout"))
    guard = re.search(r'Continue:\(?tValue\.Value\s*=\s*""\)?', loop)
    use = loop.index("Set tSlot(")
    assert guard, loop
    assert guard.start() < use, loop


def test_every_subscript_by_a_storage_value_is_guarded():
    """No other storage walk in the packaged classes subscripts by a Value without the same guard."""
    sources = read_class_sources(packaged_class_dir())
    hits = []
    for cls, text in sources.items():
        code = legacy._code(text)
        for m in re.finditer(r"Set \w+\(\$ZConvert\(tValue\.Value|Set \w+\(tValue\.Value", code):
            before = code[max(0, m.start() - 200):m.start()]
            if 'Continue:tValue.Value=""' not in before.replace(" ", ""):
                hits.append(cls)
    assert hits == [], hits
