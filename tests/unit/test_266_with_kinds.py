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
    return f"CASE WHEN {col.rsplit('.', 1)[0]}.__k_{col.rsplit('.', 1)[1]} = 'S' THEN CHAR(1) || 'S' || {col} ELSE Graph_KG.CY_TYPED({col}) END"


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
    sql = _sql("MATCH (n:L) WITH n.p AS x, count(*) AS c RETURN x, c")
    assert "GROUP BY p2.val, " + KIND.format(p="p2") in sql
    sql = _sql("MATCH (n:L) WITH DISTINCT n.p AS x RETURN x")
    assert "SELECT DISTINCT p2.val AS x, " + KIND.format(p="p2") + " AS __k_x" in sql


def test_a_return_that_groups_by_the_column_groups_by_its_marker_too():
    sql = _sql("MATCH (n:L) WITH n.p AS x RETURN x, count(*) AS c")
    assert "GROUP BY Stage1.x, Stage1.__k_x" in sql


def test_a_relationship_value_and_an_untyped_namespace_get_no_companion():
    assert "__k_" not in _sql("MATCH (a)-[r:R]->(b) WITH r.p AS x RETURN x")
    assert "__k_" not in _sql("MATCH (n:L) WITH n.p AS x RETURN x", typed=False)


def test_a_with_star_drops_the_companion():
    """`WITH *` carries the stage's columns by name; the reading falls back to 4.8.0's rather than name a column the
    star stage may not have."""
    sql = _sql("MATCH (n:L) WITH n.p AS x WITH * RETURN x")
    assert "__k_x = 'S'" not in sql.split("\n)\n")[-1]
