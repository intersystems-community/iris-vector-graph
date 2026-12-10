"""Spec 266 US3: one definition of typed comparison. Graph.KG.Cypher.TypedCmp.Cmp is called by the SQL twin CY_JCMP_T
and by the native executor's typed plans, and by nothing that answers a comparison on its own; its live answers over
every kind pair are tests/e2e/test_266_typed_cmp_e2e.py."""

from __future__ import annotations

import re
from pathlib import Path

from iris_vector_graph._engine.legacy import read_path_routines
from iris_vector_graph.schema import GraphSchema

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "iris_src/src/Graph/KG/Cypher"
CMP = (SRC / "TypedCmp.cls").read_text()
CALL = "##class(Graph.KG.Cypher.TypedCmp).Cmp("


def _code(text: str) -> str:
    """The source without its comments and string literals."""
    text = "\n".join(line.split("//")[0] for line in text.splitlines() if not line.lstrip().startswith("///"))
    return re.sub(r'"(?:[^"]|"")*"', '""', text)


def _ddl(name: str) -> str:
    for ddl in GraphSchema.get_procedures_sql_list("Graph_KG"):
        if re.search(rf"CREATE OR REPLACE FUNCTION Graph_KG\.{name}\(", ddl):
            return ddl
    raise AssertionError(name)


def test_cy_jcmp_t_is_the_class_method():
    body = _ddl("CY_JCMP_T").strip()
    assert body.endswith("LANGUAGE OBJECTSCRIPT { Quit " + CALL + "a, ta, b, tb, op) }"), body[-200:]


def test_it_is_pure_objectscript_and_reads_no_global():
    assert "Language = python" not in CMP and "[ Language" not in CMP
    code = _code(CMP)
    assert "^" not in code, "TypedCmp names a global"
    assert "@" not in code, "TypedCmp uses indirection"


def test_it_names_only_read_path_classes():
    named = set(re.findall(r"##class\(([%\w.]+)\)", _code(CMP)))
    assert named <= {"Graph.KG.Cypher.SortKey", "Graph.KG.funcCYDURATIONFIELD", "%Library.DynamicArray"}, named
    path = set(read_path_routines())
    assert {"CY_SORT_KEY", "CY_DURATION_FIELD", "CY_JCMP_T"} <= path
    # Graph.KG.Cypher.SortKey is CY_SORT_KEY's body (test_257_sort_key_class.py): it reads no global either
    sort_key = _code((SRC / "SortKey.cls").read_text())
    assert "^" not in sort_key and "@" not in sort_key
    assert set(re.findall(r"##class\(([%\w.]+)\)", sort_key)) <= {"%Library.DynamicArray"}


def test_no_other_class_copies_the_comparison():
    """The 4.8.0 CY_JCMP keeps its body (FR-026); no other typed routine or class compares on its own."""
    for cls in SRC.parent.rglob("*.cls"):
        if cls.name == "TypedCmp.cls":
            continue
        assert "CYJCMPT" not in cls.read_text(), cls
    for ddl in GraphSchema.get_procedures_sql_list("Graph_KG"):
        m = re.search(r"CREATE OR REPLACE FUNCTION Graph_KG\.(\w+)\(", ddl)
        if m and m.group(1).endswith("_T") and m.group(1) != "CY_JCMP_T":
            assert "funcCYJCMP" not in ddl, m.group(1)


SORT_CALL = "##class(Graph.KG.Cypher.TypedCmp).SortKey("


def test_cy_sort_t_is_the_sort_key_class_method():
    body = _ddl("CY_SORT_T").strip()
    assert body.endswith("LANGUAGE OBJECTSCRIPT { Quit " + SORT_CALL + "v, kd) }"), body[-200:]


def test_the_executors_typed_sort_key_is_the_same_method():
    exec_cls = (SRC / "Exec.cls").read_text()
    tkey = exec_cls[exec_cls.index("ClassMethod TKey("):]
    tkey = tkey[:tkey.index("\n}\n")]
    assert SORT_CALL + "pV, \"\")" in tkey and "SortKey).Key(" not in tkey, tkey


def test_it_takes_the_sort_key_from_the_class_not_the_udfs_generated_class():
    """Graph.KG.Cypher.SortKey.Key is CY_SORT_KEY's code (test_257_sort_key_class.py); through the UDF's generated class
    one key costs 44.7 us against 1.8 us, and a typed ORDER BY computes one per row (SC-005, native_order_limit)."""
    code = _code(CMP)
    assert "funcCYSORTKEY" not in code
    assert code.count("##class(Graph.KG.Cypher.SortKey).Key(") == 9  # 6, and BareKey's 3


def _body(name: str) -> str:
    body = CMP[CMP.index(f"ClassMethod {name}("):]
    return body[: body.index("\n}\n")]


def test_a_distinct_key_of_a_list_keys_each_element_by_its_kind():
    """Under kind "d" a list keys through DListKey, where a JSON string element is the string ("l" and its text):
    SortKey.Key reads one as CY_SORT_KEY reads text ("x"), so ["1"] and [1], ["true"] and [true] shared a key and
    DISTINCT merged two values. Every element is one $ListBuild item, so no element's text can end another's."""
    sort_key = _body("SortKey")
    assert "..DListKey(" in sort_key and sort_key.index("..DListKey(") < sort_key.index('Quit:pK="L"')
    dlist = _body("DListKey")
    assert '"l" _ tE' in dlist and '"x"' not in dlist and "SortKey).Key(" not in dlist
    assert "$ListBuild(" in dlist and "..DListKey(tE)" in dlist


def test_a_distinct_key_reads_a_float_as_a_double():
    """Under kind "d" a float's text keys as its $DOUBLE, the value the Python API's bytes hold: SortKey.Key spells a
    $DOUBLE 0.95 by its 20 digits (.94999999999999995559) and the text "0.95" by its own, so a ledger float's 0.95 and
    a written 0.95 were two DISTINCT values (round10, test_distinct_keys_are_equal_exactly_for_equivalent_values)."""
    line = next(ln for ln in _body("SortKey").splitlines() if ln.strip().startswith('Quit:pK="F"'))
    assert '$Select(tD || ($ZConvert(pV, "L") [ "n"): $Double(pV), 1: pV)' in line
