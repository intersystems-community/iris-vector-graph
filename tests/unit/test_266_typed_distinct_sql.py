"""Spec 266 US3 (SC-002 distinct cells): on a typed namespace, DISTINCT keeps one row per openCypher value. 1, 1.0 and
a ledger float's "1.0" (its FloatText, marker F) are one value, -0.0 and 0.0 are one, NaN is one; the row readers
answer them as different text, which SELECT DISTINCT told apart. So a typed DISTINCT groups by each item's typed
DISTINCT key, CY_SORT_T under kind 'd': the sort key ORDER BY reads ('v'), which encodes a number by its value, except
that text read as a time or datetime keeps its spelling (TypedCmp.SortKey). Each group answers its items from one of
its rows. A WITH stage's value and the marker letter carried beside it (`__k_x`) are one key, and a relationship leaf
keys by its marked reading (`__t_x`). A DISTINCT over anything else (a node, a computed value), an aggregate's and
an untyped translation's are 4.8.0's SELECT DISTINCT. The live answers are the T010 filter matrix's distinct cells
(tests/e2e/test_266_filter_matrix_e2e.py).
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, *_args):
        return None


def _stage(sql):
    """Stage1's body: a grouping stage reads as a derived table (`_demote_agg_stages_to_subqueries`)."""
    start = sql.index("(SELECT ", sql.index("FROM"))
    return sql[start + 1 : sql.rindex(") Stage1")]


def _sqls(cypher, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))
    return r.sql if isinstance(r.sql, str) else r.sql[-1]


NODE_KEY = "%EXACT(Graph_KG.CY_SORT_T(Graph_KG.CY_TYPED_ID(p2.%ID), 'd'))"
NODE_ORDER = "%EXACT(Graph_KG.CY_SORT_T(Graph_KG.CY_TYPED_ID(p2.%ID), 'v'))"


def test_return_distinct_groups_by_the_typed_sort_key():
    sql = _sqls("MATCH (n:L) RETURN DISTINCT n.p AS v")
    assert "SELECT DISTINCT" not in sql
    assert sql.startswith("SELECT Graph_KG.CY_TYPED_ID(p2.%ID) AS v\n")
    assert sql.rstrip().endswith("GROUP BY " + NODE_KEY)


def test_each_item_is_a_key():
    sql = _sqls("MATCH (n:L) RETURN DISTINCT n.node_id AS i, n.p AS v")
    assert "GROUP BY %EXACT(Graph_KG.CY_SORT_T(Graph_KG.CY_TYPED(n0.node_id), 'd')), " + NODE_KEY in sql


def test_order_by_and_limit_follow_the_grouping_and_order_by_the_sort_key():
    sql = _sqls("MATCH (n:L) RETURN DISTINCT n.p AS v ORDER BY v LIMIT 3")
    group = sql.index("GROUP BY " + NODE_KEY)
    order = sql.index("ORDER BY " + NODE_ORDER)
    assert group < order and "SELECT DISTINCT" not in sql
    assert re.search(r"FETCH FIRST 3 ROWS ONLY|SELECT TOP 3 ", sql)


def test_a_relationship_leaf_groups_by_its_marked_reading():
    sql = _sqls("MATCH (a)-[r:R]->(b) RETURN DISTINCT r.p AS v")
    assert "SELECT DISTINCT" not in sql
    leaf = "Graph_KG.CY_RPROP_T(e2.qualifiers, e2.graph_id, e2.s, e2.p, e2.o_id, e2.ekey, 'p')"
    m = re.search(r"GROUP BY %EXACT\(Graph_KG\.CY_SORT_T\((.*), 'd'\)\)\s*$", sql, re.S)
    assert m and leaf in m.group(1), sql


def test_a_with_stage_groups_its_value_by_the_marker_carried_beside_it():
    sql = _sqls("MATCH (n:L) WITH DISTINCT n.p AS v RETURN v")
    stage = _stage(sql)
    assert "SELECT DISTINCT" not in sql and stage.startswith("SELECT p2.val AS v, ")
    kind = 'Graph_KG.CY_PKIND_T(p2.graph_id, p2.s, p2."key")'
    # marked as the reader marks it, so a marked value keys under "d" too (a marker letter as the kind is the sort key)
    assert stage.rstrip().endswith(f"GROUP BY %EXACT(Graph_KG.CY_SORT_T({_marked('p2.val', kind)}, 'd'))"), stage


@pytest.mark.parametrize("cypher", [
    "MATCH (n:L) RETURN DISTINCT n.p AS v",
    "MATCH (n:L) WITH DISTINCT n.p AS v RETURN v",
    "MATCH (a)-[r:R]->(b) RETURN DISTINCT r.p AS v",
])
def test_untyped_distinct_is_4_8_0s(cypher):
    sql = _sqls(cypher, typed=False)
    assert "SELECT DISTINCT" in sql and "GROUP BY" not in sql


def test_a_with_stage_of_a_relationship_leaf_groups_by_its_marked_reading():
    sql = _sqls("MATCH (a)-[r:R]->(b) WITH DISTINCT r.p AS v RETURN v")
    stage = _stage(sql)
    assert "SELECT DISTINCT" not in sql
    m = re.search(r"GROUP BY %EXACT\(Graph_KG\.CY_SORT_T\((.*), 'd'\)\)\s*$", stage, re.S)
    assert m and "CY_RPROP_T(" in m.group(1) and "__t_v" not in m.group(1), stage


@pytest.mark.parametrize("cypher", [
    "MATCH (n:L) RETURN DISTINCT n.p AS v, count(*) AS c",
    "MATCH (n:L) RETURN DISTINCT count(*) AS c",
    "MATCH (n:L) RETURN DISTINCT n",
    "MATCH (n:L) RETURN DISTINCT n.p AS v, n AS m",
])
def test_a_distinct_over_an_aggregate_or_a_node_is_4_8_0s(cypher):
    """SELECT DISTINCT stays; an aggregate's own grouping keys are typed (below), a node's are 4.8.0's."""
    typed, untyped = _sqls(cypher), _sqls(cypher, typed=False)
    assert "SELECT DISTINCT" in typed
    assert typed.count("GROUP BY") == untyped.count("GROUP BY")
    if "count" not in cypher:
        assert "'d')" not in typed


# An aggregate's grouping keys: the same 'd' key, marked, so 1 and 1.0 are one group and 'true' and true two. A RETURN
# grouped by the bytes (`%EXACT(p2.val)`) put the string 'true' and the boolean true, '1.0' and 1.0 in one group.
NUL_SAFE = "WHEN {k} = 'S' AND {v} = '' THEN CHAR(1) || 'J' || '\"\\u0000\"'"


def _marked(v, k):
    return f"CASE WHEN {k} IS NULL THEN {v} {NUL_SAFE.format(k=k, v=v)} ELSE CHAR(1) || {k} || {v} END"


def test_a_return_aggregate_groups_a_node_value_by_its_distinct_key():
    sql = _sqls("MATCH (n:L) RETURN n.p AS v, count(*) AS c")
    assert sql.rstrip().endswith("GROUP BY " + NODE_KEY), sql
    assert "GROUP BY %EXACT(p2.val)" in _sqls("MATCH (n:L) RETURN n.p AS v, count(*) AS c", typed=False)


def test_a_with_aggregate_groups_its_value_by_the_marked_distinct_key():
    kind = 'Graph_KG.CY_PKIND_T(p2.graph_id, p2.s, p2."key")'
    stage = _stage(_sqls("MATCH (n:L) WITH n.p AS v, count(*) AS c RETURN v, c"))
    assert stage.rstrip().endswith(f"GROUP BY %EXACT(Graph_KG.CY_SORT_T({_marked('p2.val', kind)}, 'd'))"), stage


def test_a_with_distinct_marks_a_nul_string_by_its_json():
    """SQL's `||` drops a $Char(0), so a marked "S" NUL would key as the empty string: it keys by its JSON, as the
    RETURN reads it (`_typed_stage_value_sql`)."""
    kind = 'Graph_KG.CY_PKIND_T(p2.graph_id, p2.s, p2."key")'
    stage = _stage(_sqls("MATCH (n:L) WITH DISTINCT n.p AS v RETURN v"))
    assert f"GROUP BY %EXACT(Graph_KG.CY_SORT_T({_marked('p2.val', kind)}, 'd'))" in stage, stage


def test_a_relationship_aggregate_groups_by_the_distinct_key_of_its_marked_reading():
    sql = _sqls("MATCH (a)-[r:R]->(b) RETURN r.p AS v, count(*) AS c")
    m = re.search(r"GROUP BY %EXACT\(Graph_KG\.CY_SORT_T\((.*), 'd'\)\)\s*$", sql, re.S)
    assert m and "CY_RPROP_T(" in m.group(1), sql


def test_a_return_aggregate_of_a_with_column_groups_by_its_marked_distinct_key():
    sql = _sqls("MATCH (n:L) WITH n.p AS v RETURN v, count(*) AS c")
    assert sql.rstrip().endswith(f"GROUP BY %EXACT(Graph_KG.CY_SORT_T({_marked('Stage1.v', 'Stage1.__k_v')}, 'd'))"), sql
