"""Spec 266 T038 (US2): a typed namespace reads a relationship's properties in SQL, typed, with no Python guess.

`RETURN r.k` reads every leaf through CY_RPROP_T, which answers each as marked text: a JSON number, boolean, list or
map by its JSON kind, a string by its marker, and a string with no marker by 4.8.0's reading of it
(`typed_kinds.rel_reading_480`). The column is a typed-value column (prop_values.read_prop_value decodes the mark),
never a relationship-text column (parse_rel_prop_text's guess, AGENTS.md hard rule 1). No leaf guard sits in front:
CY_REL_PROP, the 4.8.0 reader it would fall back to, cannot read a JSON number such as 1e300 (FR-026 keeps its body). `properties(r)` and `RETURN r` read CY_RPROPS_MAP_T. An untyped
namespace translates as 4.8.0 does.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.prop_values import read_prop_value


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _q(cypher, typed=True):
    return translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine(typed))


def _sql(r):
    return r.sql if isinstance(r.sql, str) else r.sql[-1]


@pytest.fixture(autouse=True)
def _reads_not_forced(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


def test_a_leaf_is_read_typed_in_sql_and_decoded_by_its_mark():
    r = _q("MATCH (a)-[r:R]->(b) RETURN r.k")
    sql = _sql(r)
    assert "Graph_KG.CY_RPROP_T(e2.qualifiers, e2.graph_id, e2.s, e2.p, e2.o_id, e2.ekey, 'k')" in sql
    assert "CY_REL_PROP(" not in sql and "JSON_VALUE(" not in sql
    assert r.rel_prop_text_columns == []
    assert "r_k" in [c.lower() for c in r.typed_value_columns]


#: CY_RPROP_T's answer -> the value the engine answers for it
ANSWERS = [("\x01Strue", "true"), ("\x01S0.95", "0.95"), ("\x01S1", "1"), ("\x01S[1, 2]", "[1, 2]"), ("\x01S", ""),
           ("\x01S\x00", "\x00"), ("\x01SNAN", "NAN"), ("\x01Jtrue", True), ("\x01N7", 7), ("\x01D0.95", 0.95),
           ("\x01D1.0", 1.0), ("\x01DINF", float("inf")), ("\x01J[1, 2]", [1, 2]), ('\x01J{"a": 1}', {"a": 1}),
           (None, None)]


@pytest.mark.parametrize("text, want", ANSWERS)
def test_the_engine_answers_each_marked_leaf_as_its_kind(text, want):
    """Through every pass of _finish_sql_result: none of 4.8.0's text guesses reads a leaf a mark has typed."""
    from iris_vector_graph._engine.query import _finish_sql_result
    from iris_vector_graph.result import IVGResult

    for bolt in (True, False):
        out = _finish_sql_result(IVGResult(columns=["r_k"], rows=[[text]]), _q("MATCH (a)-[r:R]->(b) RETURN r.k"),
                                 bolt_types=bolt)
        got = out.rows[0][0]
        assert got == want and type(got) is type(want), (bolt, got)


@pytest.mark.parametrize(
    "text, want",
    [("\x01D0.95", 0.95), ("\x01N1", 1), ("\x01D1.0", 1.0), ("\x01D1e300", 1e300), ("\x01Jtrue", True),
     ("\x01J[1, 2]", [1, 2]), ("\x01S0.95", "0.95"), ("\x01Strue", "true"), ("\x01S", ""), ("\x01S\x00", "\x00"),
     ("\x01S[1, 2]", "[1, 2]"), (None, None)],
)
def test_the_marks_a_typed_leaf_carries_decode_to_its_kind(text, want):
    got = read_prop_value(text)
    assert got == want and type(got) is type(want)


def test_properties_and_the_whole_relationship_read_the_typed_map():
    sql = _sql(_q("MATCH (a)-[r:R]->(b) RETURN properties(r), r"))
    assert "CY_RETYPE_MAP(" not in sql
    assert sql.count("Graph_KG.CY_RPROPS_MAP_T(e2.qualifiers, e2.graph_id, e2.s, e2.p, e2.o_id, e2.ekey)") == 2


def test_an_untyped_namespace_reads_as_4_8_0():
    r = _q("MATCH (a)-[r:R]->(b) RETURN r.k, properties(r)", typed=False)
    sql = _sql(r)
    assert "CY_RPROP_T" not in sql and "CY_RPROPS_MAP_T" not in sql and "CY_RETYPE_MAP(" in sql
    assert r.rel_prop_text_columns == [0]


#: the row-key arguments CY_RPROP_T, CY_RPJSON_T and CY_RPROPS_MAP_T take after the qualifiers, by where the row is read
DIRECTED = "e2.qualifiers, e2.graph_id, e2.s, e2.p, e2.o_id, e2.ekey"
UNDIRECTED = "e2.qualifiers, e2.graph_id, e2._os, e2._p, e2._oo, e2.ekey"  # the UNION row's stored s, p, o_id
STAGED = ("Stage1.r, Stage1.__edge_r_g, Stage1.__edge_r_ss, Stage1.__edge_r_p, Stage1.__edge_r_so, "
          "Stage1.__edge_r_k")


def test_an_undirected_match_reads_the_stored_row_key():
    sql = _sql(_q("MATCH (a)-[r:R]-(b) RETURN r.k, r"))
    assert "qualifiers, edge_id, graph_id, ekey\n" in sql  # the UNION rows carry the row's ekey
    assert f"Graph_KG.CY_RPROP_T({UNDIRECTED}, 'k')" in sql
    assert f"Graph_KG.CY_RPROPS_MAP_T({UNDIRECTED})" in sql
    assert "CY_REL_PROP(" not in sql and "CY_RETYPE_MAP(" not in sql


@pytest.mark.parametrize("cypher", ["MATCH (a)-[r:R]->(b) WITH r RETURN r.k, properties(r)",
                                    "MATCH (a)-[r:R]->(b) WITH r, a RETURN r.k, properties(r)"])
def test_a_relationship_a_with_carries_reads_typed(cypher):
    r = _q(cypher)
    sql = _sql(r)
    for col in ("__edge_r_g", "__edge_r_k", "__edge_r_ss", "__edge_r_so"):
        assert f" AS {col}" in sql
    assert f"Graph_KG.CY_RPROP_T({STAGED}, 'k')" in sql
    assert f"Graph_KG.CY_RPROPS_MAP_T({STAGED})" in sql
    assert "CY_REL_PROP(" not in sql and "CY_RETYPE_MAP(" not in sql
    assert r.rel_prop_text_columns == [] and "r_k" in [c.lower() for c in r.typed_value_columns]


def test_a_relationship_carried_through_two_withs_reads_typed():
    sql = _sql(_q("MATCH (a)-[r:R]->(b) WITH r AS x WITH x RETURN x.k"))
    assert "CY_RPROP_T(Stage2.x, Stage2.__edge_x_g, Stage2.__edge_x_ss, Stage2.__edge_x_p, Stage2.__edge_x_so, " \
           "Stage2.__edge_x_k, 'k')" in sql
    assert "CY_REL_PROP(" not in sql


def test_a_leaf_inside_collect_a_list_or_a_map_is_its_typed_json():
    sql = _sql(_q("MATCH (a)-[r:R]->(b) RETURN collect(r.t), [r.t], {k: r.t}"))
    select = sql[:sql.index("\nFROM ")]
    assert select.count(f"WHEN e2.qualifiers IS NULL THEN 'null' ELSE Graph_KG.CY_RPJSON_T({DIRECTED}, 't') END") == 3
    assert "CY_REL_PROP(" not in sql and "JSON_VALUE(" not in sql


def test_a_with_column_of_a_leaf_keeps_4_8_0_text_and_carries_the_typed_read():
    """The stage column is 4.8.0's text, which a later WHERE compares as it does today; `__t_<alias>` holds
    CY_RPROP_T's marked text, which a RETURN of the column reads and a WITH of it carries on."""
    r = _q("MATCH (a)-[r:R]->(b) WITH r.t AS t WITH t AS u RETURN u")
    sql = _sql(r)
    assert "Graph_KG.CY_REL_PROP(e2.qualifiers, '$.t') END AS t" in sql
    assert f"Graph_KG.CY_RPROP_T({DIRECTED}, 't') END AS __t_t" in sql
    assert "Stage1.__t_t AS __t_u" in sql
    assert "Stage2.__t_u AS u" in sql
    assert r.rel_prop_text_columns == [] and r.typed_value_columns == ["u"]


def test_an_aggregate_stage_groups_by_the_typed_leaf():
    """The string '1' and the number 1 are two values (as for a node value, _carry_value_kind)."""
    sql = _sql(_q("MATCH (a)-[r:R]->(b) WITH r.t AS t, count(*) AS c RETURN t, c"))
    group = sql[sql.index("GROUP BY"):]
    assert f"Graph_KG.CY_RPROP_T({DIRECTED}, 't')" in group


@pytest.mark.parametrize("cypher", [
    "MATCH (a)-[r:R]-(b) RETURN r.k, r",
    "MATCH (a)-[r:R]->(b) WITH r RETURN r.k, properties(r)",
    "MATCH (a)-[r:R]->(b) RETURN collect(r.t), [r.t], {k: r.t}",
    "MATCH (a)-[r:R]->(b) WITH r.t AS t WITH t AS u RETURN u",
])
def test_an_untyped_namespace_reads_these_as_4_8_0(cypher):
    sql = _sql(_q(cypher, typed=False))
    for name in ("CY_RPROP_T", "CY_RPJSON_T", "CY_RPROPS_MAP_T", "__t_", "__edge_r_g", "__edge_r_ss", ", ekey\n"):
        assert name not in sql, name


# ---------------------------------------------------------------------------------- variable-length paths (T038)

VLP = [
    "MATCH p = (a {node_id: 'x'})-[:R*1..2]->(b) RETURN relationships(p)",
    "MATCH (a {node_id: 'x'})-[rs:R*1..2]->(b) RETURN rs",
    "MATCH p = (a {node_id: 'x'})-[:R*1..2]-(b) RETURN [x IN relationships(p) | properties(x)]",
]


@pytest.mark.parametrize("cypher", VLP)
def test_a_variable_length_walk_reads_each_relationship_through_the_typed_map(cypher):
    """CY_VLP_PATHS_T writes each relationship's properties as CY_RPROPS_MAP_T answers them; no CY_RETYPE_MAP
    re-reads them."""
    sql = _sql(_q(cypher))
    assert "Graph_KG.CY_VLP_PATHS_T(" in sql
    assert "CY_VLP_PATHS(" not in sql and "CY_RETYPE_MAP(" not in sql


@pytest.mark.parametrize("cypher", VLP)
def test_an_untyped_namespace_walks_as_4_8_0(cypher):
    sql = _sql(_q(cypher, typed=False))
    assert "CY_VLP_PATHS_T(" not in sql and "Graph_KG.CY_VLP_PATHS(" in sql


def test_the_typed_walk_is_asked_for_only_the_columns_it_reads():
    sql = _sql(_q("MATCH p = (a {node_id: 'x'})-[:R*1..2]->(b) RETURN relationships(p)"))
    assert "'Graph_KG.rdf_edges', 'r')" in sql


def test_python_routes_read_a_typed_map_with_no_guess():
    from iris_vector_graph._engine.query import _typed_rel_props

    stored = '{"s": "7", "t": "true", "n": 7, "b": true, "z": "", "f": Infinity, "g": -Infinity}'
    assert _typed_rel_props(stored, typed=True) == {"s": "7", "t": "true", "n": 7, "b": True, "z": "", "f": "INF",
                                                    "g": "-INF"}
    stored = '{"s": "7", "t": "true", "n": 7, "b": true, "z": ""}'
    assert _typed_rel_props(stored) == {"s": 7, "t": True, "n": 7, "b": True, "z": ""}


def test_the_python_routes_select_the_typed_map_on_a_typed_namespace():
    from iris_vector_graph._engine.query import _qualifiers_column

    assert _qualifiers_column("Graph_KG", True) == (
        "Graph_KG.CY_RPROPS_MAP_T(qualifiers, graph_id, s, p, o_id, ekey)")
    assert _qualifiers_column("Graph_KG", False) == "qualifiers"


@pytest.mark.parametrize("cypher, fn", [("MATCH (a)-[r:R]->(b) RETURN [r.k, 1 + 1][0]", "CY_RPJSON_T"),
                                        ("MATCH (n) RETURN [n.k, 1 + 1][0]", "CY_PJSON_T")])
def test_an_empty_string_in_a_list_is_iris_empty_string(cypher, fn):
    """JSON_TABLE answers a JSON "" element as SQL '', which IRIS returns as NULL; "\\u0000" is IRIS's '' ($Char(0)),
    which the engine reads as the empty string (4.6.0 R274), as 4.8.0's CY_REL_PROP leaf was. The list holds an
    expression, so it is read through JSON_TABLE (`[r.k][0]` alone is `r.k`: _pick_literal_list_element)."""
    sql = _sql(_q(cypher))
    assert "COALESCE(NULLIF(" in sql and f"Graph_KG.{fn}(" in sql
    assert "'\"\"'), '\"\\u0000\"')" in sql


# ------------------------------------------------------------------------------- a path relationship's leaf in a list


@pytest.mark.parametrize("cypher", [
    "MATCH p = (a {node_id: 'x'})-[:R*1..2]->(b) RETURN [x IN relationships(p) | x.t]",
    "MATCH (a {node_id: 'x'})-[rs:R*1..2]->(b) RETURN [x IN rs | x.t]",
    "MATCH p = (a {node_id: 'x'})-[:R]->(b) RETURN [x IN relationships(p) | x.t]",
])
def test_a_path_relationships_leaf_in_a_list_is_its_json_as_the_typed_path_holds_it(cypher):
    """A typed walk's (and a typed fixed path's) relationship objects hold each leaf with its kind already: the list
    lists the leaf's JSON (CY_JLEAF_T), so a string "true" stays a string."""
    sql = _sql(_q(cypher))
    assert "Graph_KG.CY_JLEAF_T(Graph_KG.JSON_VALUE(" in sql and "'$.props'), 't')" in sql
    assert "CY_REL_PROP(Graph_KG.JSON_VALUE" not in sql


def test_an_untyped_path_relationships_leaf_in_a_list_reads_as_4_8_0():
    sql = _sql(_q("MATCH p = (a {node_id: 'x'})-[:R*1..2]->(b) RETURN [x IN relationships(p) | x.t]", typed=False))
    assert "CY_JLEAF_T" not in sql and "CY_REL_PROP(Graph_KG.JSON_VALUE" in sql
