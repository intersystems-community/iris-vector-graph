"""Spec 266 (census open item 6): the SQL a typed namespace writes for a Cypher SET from an expression.

A value whose kind the query fixes (a string function, a predicate, toInteger) is the expression as 4.8.0 translates
it, marked with that kind (CY_TMARK_X). One the row decides (`+` over a property or parameter, coalesce, CASE, a list
of row values) is worked out per row as typed text: CY_TARITH_X, typed branches, CY_TLIST_X, over the row's values as
CY_TYPED_ID reads them. A node row is written through Prop_SetT (UPDATE) or CY_MARK_PROP_T (INSERT) with the bytes
CY_PVAL_X and the letter CY_PLETTER_X give. These tests pin the SQL's shape and binds; the answers are held by
tests/e2e/test_266_set_expression_e2e.py.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.typed_set import typed_text


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, *args):
        return None


@pytest.fixture(autouse=True)
def _reads_not_forced(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


_MATCH_N = "MATCH (n:T266 {id: $a}) "


def _dml(cypher, params=None, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), {"a": "a", **(params or {})}, engine=_Engine(typed))
    sqls = r.sql if isinstance(r.sql, list) else [r.sql]
    binds = r.parameters if isinstance(r.sql, list) else [r.parameters]
    return list(zip(sqls, binds))


def _writes(cypher, params=None, typed=True):
    """(update, insert) of the node property written: the UPDATE and INSERT of rdf_props."""
    dml = _dml(cypher, params, typed)
    ups = [(s, b) for s, b in dml if s.lstrip().startswith(("UPDATE Graph_KG.rdf_props", "WITH")) and
           "UPDATE Graph_KG.rdf_props SET val" in s]
    ins = [(s, b) for s, b in dml if 'INSERT INTO Graph_KG.rdf_props (' in s]
    assert len(ups) == 1 and len(ins) == 1, dml
    return ups[0], ins[0]


def _typed_write(cypher, params=None):
    (up, up_b), (ins, ins_b) = _writes(cypher, params)
    assert "Prop_SetT(%ID, val, Graph_KG.CY_PVAL_X(" in up and "CY_PLETTER_X(" in up, up
    assert "CY_MARK_PROP_T(" in ins and "CY_PVAL_X(" in ins and "CY_PLETTER_X(" in ins, ins
    return up, up_b, ins, ins_b


# ----------------------------------------------------------------------------------------- a kind the query fixes


@pytest.mark.parametrize("expr, kind", [
    ("toString(n.w)", "string"), ("toLower(n.w)", "string"), ("toUpper(n.s)", "string"), ("trim(n.s)", "string"),
    ("n.w > 1", "boolean"), ("NOT n.b", "boolean"), ("n.w IS NULL", "boolean"), ("toInteger(n.s)", "integer"),
    ("toFloat(n.w)", "float"), ("toBoolean(n.s)", "boolean"), ("size(n.s)", "integer"),
])
def test_a_value_of_one_kind_is_the_expression_marked_with_it(expr, kind):
    up, _, ins, _ = _typed_write(_MATCH_N + f"SET n.p = {expr}")
    assert up.count(f"'{kind}')") == 2 and ins.count(f"'{kind}')") == 2
    assert "CY_TMARK_X(" in up and "CY_TARITH_X(" not in up


def test_a_list_function_is_written_as_before():
    """A node stores a list as its JSON text, which reads as that list with no marker."""
    (up, _), _ = _writes(_MATCH_N + "SET n.p = split(n.s, ',')")
    assert "CY_TMARK_X(" not in up and "CY_PVAL_X(" not in up


# ----------------------------------------------------------------------------------------- a kind the row decides


@pytest.mark.parametrize("expr, op, binds", [
    ("n.w + 1", "+", [typed_text(1)]), ("n.w - 1.5", "-", [typed_text(1.5)]), ("n.w * $v", "*", [typed_text(3)]),
    ("n.w / 2", "/", [typed_text(2)]), ("n.w % 2", "%", [typed_text(2)]), ("n.w + 'x'", "+", [typed_text("x")]),
    ("$v + n.w", "+", [typed_text(3)]), ("n.w + n.q", "+", []), ("n.l + [1]", "+", [typed_text([1])]),
])
def test_arithmetic_over_row_values_is_worked_out_per_row(expr, op, binds):
    """`x + y` with a property or parameter operand is a number, a string or a list by what the row holds: never one
    fixed kind (the lead's caution 1)."""
    up, up_b, ins, ins_b = _typed_write(_MATCH_N + f"SET n.p = {expr}", {"v": 3})
    assert "CY_TARITH_X(" in up and f"'{op}'" in up and "CY_TMARK_X(" not in up
    assert "CY_TYPED_ID(_upd.%ID)" in up and "_upd.s = Graph_KG.rdf_props.s" in up
    assert "_upd.s = Graph_KG.nodes.node_id" in ins
    assert up_b == binds + binds + ["p"]


def test_unary_minus_is_worked_out_per_row():
    up, _, _, _ = _typed_write(_MATCH_N + "SET n.p = -n.w")
    assert "CY_TARITH_X(" in up and "'-'" in up


def test_nested_arithmetic_keeps_each_step_typed():
    up, up_b, _, _ = _typed_write(_MATCH_N + "SET n.p = (n.w + 1) * 2")
    assert up.count("CY_TARITH_X(") == 4  # two steps, the value read twice (bytes and letter)
    assert up_b[:2] == [typed_text(1), typed_text(2)]


def test_coalesce_picks_a_typed_branch():
    up, up_b, _, _ = _typed_write(_MATCH_N + "SET n.p = coalesce(n.nokey, $v)", {"v": 7})
    assert "COALESCE((SELECT Graph_KG.CY_TYPED_ID(_upd.%ID)" in up and "_upd.\"key\" = 'nokey'" in up
    assert up_b[0] == typed_text(7)


def test_coalesce_with_mixed_branches_marks_the_fixed_one_only():
    up, _, _, _ = _typed_write(_MATCH_N + "SET n.p = coalesce(n.nokey, toString(n.w))")
    assert "COALESCE((SELECT Graph_KG.CY_TYPED_ID(" in up and ", 'string'))" in up


def test_case_with_mixed_branches_is_typed_branch_by_branch():
    up, up_b, _, _ = _typed_write(_MATCH_N + "SET n.p = CASE WHEN n.w > 1 THEN n.w ELSE 'x' END")
    assert "CASE WHEN Graph_KG.CY_TMARK_X(" in up and "'boolean') = ?" in up
    assert "THEN (SELECT Graph_KG.CY_TYPED_ID(" in up and "ELSE ?" in up
    assert "\x01Jtrue" in up_b and typed_text("x") in up_b


def test_a_list_of_row_values_is_built_element_by_element():
    """Each element's kind comes when the statement runs (the lead's caution 1)."""
    up, up_b, _, _ = _typed_write(_MATCH_N + "SET n.p = [n.w, 1, 'a']")
    assert up.count("CY_TLIST_X(") == 6  # three elements, the value read twice
    assert up_b[:4] == [typed_text([]), typed_text(1), typed_text("a"), typed_text([])]


_MATCH_NM = "MATCH (n:T266 {id: $a}), (m:T266 {id: $b}) "


def _one_key(sql):
    """The one capture key `sql` reads: its rows (`__IDS_`) and every pair it reads (`__PAIR_`)."""
    pairs, ids = set(re.findall(r"__PAIR_(\w+?)__\[", sql)), set(re.findall(r"__IDS_(\w+?)__", sql))
    assert len(ids) == 1 and pairs <= ids, sql
    return ids.pop()


@pytest.mark.parametrize("expr", ["m.q", "m.q + 1", "toString(m.q) + 'x'", "coalesce(m.nokey, n.w)", "m.q + m.w"])
def test_another_nodes_property_is_read_typed_through_its_pair(expr):
    """`SET n.p = m.q` copies m's value with its kind: m's row as CY_TYPED_ID reads it (marker and all), found by the
    pair capture of (n, m), whose ids name the rows written."""
    up, _, ins, _ = _typed_write(_MATCH_NM + f"SET n.p = {expr}", {"b": "b"})
    if "m.q" in expr and "toString" not in expr:
        assert "(SELECT Graph_KG.CY_TYPED_ID(_upd.%ID) FROM Graph_KG.rdf_props _upd WHERE _upd.s = __PAIR_" in up
        assert "[Graph_KG.rdf_props.s] AND _upd.graph_id = Graph_KG.rdf_props.graph_id AND _upd.\"key\" = 'q')" in up
    assert _one_key(up) == _one_key(ins)


def test_two_other_variables_are_refused_as_before():
    """Two pairs are two capture keys; the executor chunks a statement by one."""
    with pytest.raises(SyntaxError, match="more than one other variable"):
        _dml("MATCH (n:T266 {id: $a}), (m:T266 {id: $b}), (o:T266 {id: $c}) SET n.p = m.q + o.q", {"b": "b", "c": "c"})


def test_a_null_result_removes_the_property():
    dml = _dml(_MATCH_N + "SET n.p = n.w + 1")
    assert any(s.startswith("DELETE FROM Graph_KG.rdf_props") and "val IS NULL" in s for s, _ in dml), dml


# ----------------------------------------------------------------------------------------- unchanged writes


@pytest.mark.parametrize("cypher", [_MATCH_N + "SET n.p = n.w + 1", _MATCH_N + "SET n.p = toString(n.w)",
                                    _MATCH_N + "SET n.p = coalesce(n.nokey, $v)", _MATCH_N + "SET n.p = [n.w, 1]"])
def test_an_untyped_namespace_writes_as_4_8_0(cypher):
    for sql, _ in _dml(cypher, {"v": 1}, typed=False):
        assert "_X(" not in sql and "Prop_SetT" not in sql, sql


@pytest.mark.parametrize("cypher", [_MATCH_N + "SET n.p = 1 + 2", _MATCH_N + "SET n.p = $v", _MATCH_N + "SET n.p = 'x'"])
def test_a_value_known_before_the_query_runs_takes_no_expression_function(cypher):
    for sql, _ in _dml(cypher, {"v": 1}):
        assert "CY_TARITH_X(" not in sql and "CY_TMARK_X(" not in sql, sql


def test_a_case_condition_is_read_through_one_capture_whose_ids_name_the_rows():
    """The executor chunks a statement by its ids' key; a `__PAIR_` of another key would read none of a chunk's ids."""
    up, _, ins, _ = _typed_write(_MATCH_N + "SET n.p = CASE WHEN n.w > 1 THEN n.w ELSE 'x' END")
    for sql in (up, ins):
        pairs = set(re.findall(r"__PAIR_(\w+?)__\[", sql))
        ids = set(re.findall(r"__IDS_(\w+?)__", sql))
        assert len(pairs) == 1 and pairs == ids, sql


def test_two_captured_conditions_are_written_as_before():
    (up, _), _ = _writes(_MATCH_N + "SET n.p = CASE WHEN n.w > 1 THEN 1 WHEN n.w < 0 THEN 2 ELSE n.w END")
    assert "CY_PVAL_X(" not in up


# ----------------------------------------------------------------------------------------- a relationship


_MATCH_R = "MATCH (:T266 {id: $a})-[r:T266R]->(:T266 {id: $b}) "
_MERGE_R = "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) MERGE (x)-[r:T266R]->(y) "
_ROW = ("Graph_KG.rdf_edges.qualifiers, Graph_KG.rdf_edges.graph_id, Graph_KG.rdf_edges.s, Graph_KG.rdf_edges.p, "
        "Graph_KG.rdf_edges.o_id, Graph_KG.rdf_edges.ekey")


def _rel_update(cypher, params=None, typed=True):
    ups = [(s, b) for s, b in _dml(cypher, {"b": "b", **(params or {})}, typed)
           if "UPDATE Graph_KG.rdf_edges" in s and "SET qualifiers = NULL" not in s]
    assert len(ups) == 1, ups
    return ups[0]


def _typed_rel(cypher, params=None):
    sql, binds = _rel_update(cypher, params)
    assert "CY_QSET_X(" in sql and "CY_QWRITES_X(" in sql and "IVGJSONSET" not in sql, sql
    assert "CY_STAGE_QUAL_T(" in sql and "CY_QMERGE_T(" in sql, sql
    return sql, binds


@pytest.mark.parametrize("set_clause", [_MATCH_R + "SET r.w = r.w + 1", _MERGE_R + "ON MATCH SET r.w = r.w + 1",
                                        _MERGE_R + "ON CREATE SET r.w = r.w + 1"])
def test_relationship_arithmetic_reads_the_leaf_typed_and_writes_its_kind(set_clause):
    sql, binds = _typed_rel(set_clause)
    assert f"CY_TARITH_X(Graph_KG.CY_RPROP_T({_ROW}, 'w'), '+', ?)" in sql
    assert binds.count(typed_text(1)) == 2  # the leaf and its letter
    assert binds.index("w") < binds.index(typed_text(1))


def test_a_relationship_value_may_read_another_leaf_of_its_own_row():
    """CY_RPROP_T reads any leaf of the row the UPDATE writes; the 4.8.0 write could read only the key it set."""
    sql, _ = _typed_rel(_MATCH_R + "SET r.p = r.q + 1")
    assert f"CY_RPROP_T({_ROW}, 'q')" in sql


_W_PATH = "(Graph_KG.rdf_edges.qualifiers, '$.w')"
_W_TYPED = f"CY_RPROP_T({_ROW}, 'w')"


@pytest.mark.parametrize("expr, kind, reads", [("toString(r.w)", "string", (_W_PATH,)),
                                               ("toLower(r.w)", "string", (_W_PATH,)),
                                               ("r.w > 1", "boolean", ("CY_JCMP_T(", _W_TYPED)),
                                               ("NOT r.w", "boolean", (_W_PATH,)),
                                               ("toInteger(r.w)", "integer", (_W_PATH,))])
def test_a_relationship_value_of_one_kind_is_the_expression_marked_with_it(expr, kind, reads):
    sql, _ = _typed_rel(_MATCH_R + f"SET r.w = {expr}")
    set_part = sql.split(" WHERE edge_id IN (")[0]
    # the operand is the row's own leaf w; a comparison reads it typed (US3's CY_JCMP_T over CY_RPROP_T), never as text
    assert "CY_TMARK_X(" in set_part and all(r in set_part for r in reads), sql
    assert not re.search(r"\b[a-z]\d+\.", set_part), "the UPDATE reads its own row, not the MATCH's alias"
    assert sql.count(f"'{kind}')") == 2


@pytest.mark.parametrize("expr, fn", [("coalesce(r.nokey, $v)", "COALESCE("), ("[r.w, 1]", "CY_TLIST_X("),
                                      ("-r.w", "CY_TARITH_X("), ("r.w + 'x'", "CY_TARITH_X("),
                                      ("CASE WHEN r.w > 1 THEN r.w ELSE 'x' END", "CASE WHEN ")])
def test_a_relationship_value_the_row_decides_is_worked_out_per_row(expr, fn):
    sql, _ = _typed_rel(_MATCH_R + f"SET r.w = {expr}", {"v": 7})
    assert fn in sql and "CY_RPROP_T(" in sql


def test_a_relationship_map_set_is_written_as_before():
    sql, _ = _rel_update(_MATCH_R + "SET r += {w: r.w + 1}")
    assert "CY_QSET_X(" not in sql


@pytest.mark.parametrize("cypher", [_MATCH_R + "SET r.w = r.w + 1", _MERGE_R + "ON MATCH SET r.w = r.w + 1"])
def test_an_untyped_relationship_set_writes_as_4_8_0(cypher):
    sql, _ = _rel_update(cypher, typed=False)
    assert "_X(" not in sql and "IVGJSONSET" in sql, sql


@pytest.mark.parametrize("expr", ["toString(r.w)"])
def test_an_untyped_relationship_set_refuses_what_4_8_0_refuses(expr):
    with pytest.raises(SyntaxError, match="can read only its own"):
        _rel_update(_MATCH_R + f"SET r.w = {expr}", typed=False)


_MATCH_NR = "MATCH (n:T266 {id: $a})-[r:T266R]->(:T266 {id: $b}) "


@pytest.mark.parametrize("expr", ["n.q", "n.q + 1", "coalesce(r.nokey, n.q)", "n.q + r.w", "[n.q, r.w]"])
def test_a_relationship_value_read_from_a_node_is_typed_through_its_pair(expr):
    """`SET r.p = n.q` copies n's value with its kind (CY_TYPED_ID of n's row, found by the pair of (r, n)); the
    4.8.0 copy stored a node's 'true' as the JSON boolean."""
    sql, _ = _typed_rel(_MATCH_NR + f"SET r.p = {expr}")
    set_part, _ = sql.split(" WHERE edge_id IN (")
    assert "(SELECT Graph_KG.CY_TYPED_ID(_upd.%ID) FROM Graph_KG.rdf_props _upd WHERE _upd.s = __PAIR_" in set_part
    assert "[Graph_KG.rdf_edges.edge_id] AND _upd.graph_id = Graph_KG.rdf_edges.graph_id" in set_part
    assert _one_key(sql)


def test_a_relationship_map_copy_from_a_node_is_written_as_before():
    sql, _ = _rel_update(_MATCH_NR + "SET r += {p: n.q}")
    assert "CY_QSET_X(" not in sql


def test_a_node_value_read_from_a_relationship_is_typed():
    """`SET n.p = r.w`: the leaf as CY_RPROP_T reads it, stored with its kind and letter (the 4.8.0 copy stored a
    leaf's string 'true' as the node text 'true', which reads as a boolean)."""
    dml = _dml(_MATCH_NR + "SET n.p = r.w", {"b": "b"})
    ins = [s for s, _ in dml if s.startswith('INSERT INTO Graph_KG.rdf_props (')]
    assert len(ins) == 1, dml
    assert "CY_MARK_PROP_T(Graph_KG.nodes.graph_id, Graph_KG.nodes.node_id, ?, Graph_KG.CY_PLETTER_X(" in ins[0]
    assert "(SELECT Graph_KG.CY_RPROP_T(_e.qualifiers, _e.graph_id, _e.s, _e.p, _e.o_id, _e.ekey, 'w') FROM " in ins[0]
    assert _one_key(ins[0])
    untyped = [s for s, _ in _dml(_MATCH_NR + "SET n.p = r.w", {"b": "b"}, typed=False)
               if s.startswith('INSERT INTO Graph_KG.rdf_props (')]
    assert len(untyped) == 3 and not any("_T(" in s or "_X(" in s for s in untyped)


@pytest.mark.parametrize("v", [float("inf"), float("-inf"), float("nan"), "x'y"])
def test_a_value_worked_out_per_row_takes_no_capture_of_the_whole_value(v):
    """The 4.8.0 translation reads `coalesce(n.nokey, $v)` through a capture of the whole value, with $v inlined as
    a literal (inf was the identifier INF: SQLCODE -29 on the container). The typed write needs none."""
    dml = _dml(_MATCH_N + "SET n.p = coalesce(n.nokey, $v)", {"v": v})
    assert not any(s.startswith("__capture_pairs__") for s, _ in dml), [s[:80] for s, _ in dml]
    assert any("COALESCE((SELECT Graph_KG.CY_TYPED_ID(" in s for s, _ in dml)


@pytest.mark.parametrize("v", [[1, 2], {"a": 1}, [], 1.5])
def test_head_of_a_list_parameter_is_written_as_the_parameter(v):
    """E14 `SET r.p = head([$v])` with $v a list or map: the element is $v, written as `SET r.p = $v` writes it (the
    4.8.0 JSON_ARRAYGET read it back as text)."""
    def unspaced(binds):
        return [b.replace(" ", "") if isinstance(b, str) else b for b in binds]

    got = _rel_update(_MATCH_R + "SET r.p = head([$v])", {"v": v})
    want = _rel_update(_MATCH_R + "SET r.p = $v", {"v": v})
    assert "JSON_ARRAYGET" not in got[0]
    assert got[0] == want[0] and unspaced(got[1]) == unspaced(want[1])


@pytest.mark.parametrize("v", [[1, 2], {"a": 1}])
def test_coalesce_of_a_list_parameter_is_worked_out_typed(v):
    _, binds = _typed_rel(_MATCH_R + "SET r.p = coalesce(r.nokey, $v)", {"v": v})
    assert typed_text(v) in binds
