"""Spec 266 T028 (US1): a WITH column of a stored node value keeps its marker, so `WITH n.p AS x RETURN x` answers a
marked string as the string.

The stage column holds the stored bytes, as 4.8.0's does (later comparisons, sorts and writes read those bytes), and on a
typed namespace a companion column `__k_<name>` holds the value's marker letter (CY_PKIND_T of its row; '' for none).
A WITH of the column carries the companion on; RETURN reads a marked "S" as that string (`CHAR(1) || 'S' || x`, the
typed mark prop_values clause 1 decodes) and anything else through CY_TYPED as before. The companion is part of the
row's value: a DISTINCT stage and a grouping key keep the string 'true' and the boolean true apart. The live answers are
the T010 matrix's `with_column` reader and tests/integration/test_266_direction_symmetry.py's `with` form.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

KIND = 'Graph_KG.CY_PKIND_T({p}.graph_id, {p}.s, {p}."key")'


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _sql(cypher, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))
    return r.sql if isinstance(r.sql, str) else r.sql[-1]


def _read(col):
    k = f"{col.rsplit('.', 1)[0]}.__k_{col.rsplit('.', 1)[1]}"
    return (f"CASE WHEN {k} = 'S' AND {col} = '' THEN CHAR(1) || 'J' || '\"\\u0000\"' "
            f"WHEN {k} = 'S' THEN CHAR(1) || 'S' || {col} WHEN {k} = 'F' THEN CHAR(1) || 'D' || {col} "
            f"WHEN {k} IN ('B', 'L', 'M') THEN CHAR(1) || 'J' || {col} "
            f"ELSE Graph_KG.CY_TYPED({col}) END")


def test_a_list_or_map_marked_l_or_m_reads_as_its_json():
    """A node list holding NaN is marked L: its text is no JSON, so CY_TYPED alone answers the string; marked "J",
    decode_typed_text reads it as the list holding the float, as TypedT marks it."""
    assert "WHEN Stage1.__k_x IN ('B', 'L', 'M') THEN CHAR(1) || 'J' || Stage1.x " in _sql(
        "MATCH (n:L) WITH n.p AS x RETURN x")


def test_a_marked_nul_string_reads_as_its_json():
    """SQL's `||` drops a $Char(0), the bytes of the marked one-character string NUL, so that string is spelled as
    its JSON, "\\u0000", marked "J"."""
    from iris_vector_graph.prop_values import read_prop_value

    assert read_prop_value("\x01J" + '"\\u0000"') == "\x00"


def test_a_float_marked_f_reads_as_the_float():
    """A ledger float, and a Python NaN or infinity (marker F, FloatText), reads as the float its text spells: CY_TYPED
    read 'nan', 'inf' and '0.95' as strings (round10, SC-002 distinct_with cells). Marked "D", as CY_TYPED marks a
    $DOUBLE, it decodes as the float."""
    from iris_vector_graph.prop_values import read_prop_value

    assert [read_prop_value("\x01D" + t) for t in ("0.95", "inf", "-inf")] == [0.95, float("inf"), float("-inf")]
    assert read_prop_value("\x01Dnan") != read_prop_value("\x01Dnan")


@pytest.fixture(autouse=True)
def _reads_not_forced(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


def test_a_with_column_of_a_node_value_carries_its_marker_to_the_return():
    sql = _sql("MATCH (n:L) WITH n.p AS x RETURN x")
    assert "p2.val AS x, " + KIND.format(p="p2") + " AS __k_x" in sql
    assert _read("Stage1.x") + " AS x" in sql


def test_a_later_with_carries_the_marker_on():
    sql = _sql("MATCH (n:L) WITH n.p AS x WITH x AS y RETURN y")
    assert "Stage1.__k_x AS __k_y" in sql
    assert _read("Stage2.y") + " AS y" in sql


def test_a_grouping_key_and_a_distinct_stage_include_the_marker():
    """The value and its marker are one key, the value marked as the reader marks it, under the DISTINCT key
    (test_266_typed_distinct_sql): 1 and 1.0 one group, the string 'true' and true two."""
    k = KIND.format(p="p2")
    key = f"GROUP BY %EXACT(Graph_KG.CY_SORT_T(CASE WHEN {k} IS NULL THEN p2.val WHEN {k} = 'S' AND p2.val = ''"
    sql = _sql("MATCH (n:L) WITH n.p AS x, count(*) AS c RETURN x, c")
    assert key in sql and "GROUP BY p2.val" not in sql
    sql = _sql("MATCH (n:L) WITH DISTINCT n.p AS x RETURN x")
    assert "SELECT p2.val AS x, " + k + " AS __k_x" in sql
    assert key in sql


def test_a_return_that_groups_by_the_column_groups_by_its_marker_too():
    sql = _sql("MATCH (n:L) WITH n.p AS x RETURN x, count(*) AS c")
    assert "GROUP BY %EXACT(Graph_KG.CY_SORT_T(CASE WHEN Stage1.__k_x IS NULL THEN Stage1.x " in sql
    assert "ELSE CHAR(1) || Stage1.__k_x || Stage1.x END, 'd'))" in sql


def test_a_relationship_value_and_an_untyped_namespace_get_no_companion():
    assert "__k_" not in _sql("MATCH (a)-[r:R]->(b) WITH r.p AS x RETURN x")
    assert "__k_" not in _sql("MATCH (n:L) WITH n.p AS x RETURN x", typed=False)


def test_a_with_star_drops_the_companion():
    """`WITH *` carries the stage's columns by name; the reading falls back to 4.8.0's rather than name a column the
    star stage may not have."""
    sql = _sql("MATCH (n:L) WITH n.p AS x WITH * RETURN x")
    assert "__k_x = 'S'" not in sql.split("\n)\n")[-1]


PATH_READ = "(SELECT CHAR(1) || 'J' || Graph_KG.CY_PJSON_T(val, graph_id, s, \"key\") FROM Graph_KG.rdf_props WHERE s = "


def test_a_path_elements_property_in_a_return_is_its_typed_json():
    """`RETURN nodes(p)[0].k` reads the element node's row as CY_PJSON_T's JSON, marked "J", in a typed-value column
    (a string '1' stays the string), not the stored bytes the column guessed from. The column's other branches (a
    map's or a relationship's JSON) answer their text, a text that begins with $Char(1) marked "S" as that string."""
    r = translator.translate_to_sql(parse_query("MATCH p = (n:L)-[:R]->() RETURN nodes(p)[0].k"), {},
                                    engine=_Engine(True))
    sql = r.sql if isinstance(r.sql, str) else r.sql[-1]
    assert PATH_READ in sql
    assert "SELECT val FROM Graph_KG.rdf_props" not in sql
    assert "%STARTSWITH CHAR(1) THEN CHAR(1) || 'S' || " in sql
    assert r.typed_value_columns == ["_nodes_p__0__k"] or len(r.typed_value_columns) == 1


def test_a_path_elements_property_elsewhere_reads_the_stored_bytes():
    """A WHERE or a WITH compares and carries the bytes, as 4.8.0's does; only the RETURN item itself is typed."""
    assert PATH_READ not in _sql("MATCH p = (n:L)-[:R]->() WHERE nodes(p)[0].k = 'a' RETURN n")
    assert PATH_READ not in _sql("MATCH p = (n:L)-[:R]->() WITH nodes(p)[0].k AS x RETURN x")
    assert PATH_READ not in _sql("MATCH p = (n:L)-[:R]->() RETURN nodes(p)[0].k", typed=False)
