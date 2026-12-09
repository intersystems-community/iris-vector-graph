"""Spec 266 US3 (T042, T043, T045): on a typed namespace a comparison of a stored value is openCypher's, through the
SQL twin CY_JCMP_T, which calls Graph.KG.Cypher.TypedCmp.Cmp, the comparison the native executor's typed plans make.

A node row's value goes to CY_JCMP_T as its stored text with its marker letter as the type tag (`val`,
`COALESCE(CY_PKIND_T(graph_id, s, "key"), 'v')`; no marker reads the bytes as 4.8.0 does), a relationship leaf as
CY_RPROP_T reads it (marked), a value known before the query runs as its JSON (a NaN or an infinity as its FloatText,
tag "n"). The number spellings (`number_spellings`), the `$LISTBUILD` type test, the boolean legacy spellings
('1', 'True') and the 'inf' text rule are not emitted for those comparisons; a string or boolean equality on a node keeps
a `val = ?` prefilter for the index. Without typed storage the SQL is 4.8.0's. The live answers are the T010 filter
matrix (tests/e2e/test_266_filter_matrix_e2e.py) and the kind-pair matrix (tests/e2e/test_266_typed_cmp_e2e.py).
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

JCMP = "Graph_KG.CY_JCMP_T("
KIND = "COALESCE(Graph_KG.CY_PKIND_T({p}.graph_id, {p}.s, {p}.\"key\"), 'v')"
LEGACY = ("ASCII($LISTBUILD", "'True'", "'Infinity'", "'inf'", "'1.0'", "Graph_KG.CY_JCMP(")


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None

    def get_rel_mapping(self, *_args):
        return None


def _q(cypher, params=None, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), params or {}, engine=_Engine(typed))
    sql = r.sql if isinstance(r.sql, str) else r.sql[-1]
    return sql, [p for group in (r.parameters or []) for p in (group if isinstance(group, list) else [group])]


NODE = [
    ("MATCH (n:L) WHERE n.p = 1 RETURN n.node_id", {}, "'1', 'j', '='"),
    ("MATCH (n:L) WHERE n.p > 3 RETURN n.node_id", {}, "'3', 'j', '>'"),
    ("MATCH (n:L) WHERE n.p <= $v RETURN n.node_id", {"v": 0.95}, "'0.95', 'j', '<='"),
    ("MATCH (n:L) WHERE n.p <> $v RETURN n.node_id", {"v": [1, 2]}, "'[1,2]', 'j', '<>'"),
    ("MATCH (n:L) WHERE n.p = $v RETURN n.node_id", {"v": float("nan")}, "'nan', 'n', '='"),
    ("MATCH (n:L) WHERE n.p >= $v RETURN n.node_id", {"v": float("-inf")}, "'-inf', 'n', '>='"),
    ("MATCH (n:L) WHERE n.p < {a: 1} RETURN n.node_id", {}, "'{\"a\":1}', 'j', '<'"),
    ("MATCH (n:L) WHERE n.p = 'a' RETURN n.node_id", {}, "'\"a\"', 'j', '='"),
    ("MATCH (n:L) WHERE n.p = true RETURN n.node_id", {}, "'true', 'j', '='"),
    ("MATCH (n:L) WHERE 1 < n.p RETURN n.node_id", {}, None),
    ("MATCH (n:L {p: 1}) RETURN n.node_id", {}, "'1', 'j', '='"),
    ("MATCH (n:L {p: $v}) RETURN n.node_id", {"v": True}, "'true', 'j', '='"),
    ("MATCH (n:L) WITH n.node_id AS i, n.p AS w WHERE w = $v RETURN i", {"v": 1}, "'1', 'j', '='"),
]


@pytest.mark.parametrize("cypher, params, tail", NODE, ids=[c[0] for c in NODE])
def test_a_node_value_compares_through_cy_jcmp_t_by_its_marker(cypher, params, tail):
    sql, _ = _q(cypher, params)
    assert JCMP in sql, sql
    assert "Graph_KG.CY_PKIND_T(" in sql and ", 'v')" in sql, sql
    if tail:
        assert tail + ")" in sql, sql
    where = sql[sql.rindex("WHERE"):]
    for legacy in LEGACY:
        assert legacy not in where, (legacy, where)


@pytest.mark.parametrize("cypher, params, value", [
    ("MATCH (n:L) WHERE n.p = 'a' RETURN n.node_id", {}, "a"),
    ("MATCH (n:L) WHERE n.p = $v RETURN n.node_id", {"v": "true"}, "true"),
    ("MATCH (n:L {p: 'x'}) RETURN n.node_id", {}, "x"),
    ("MATCH (n:L) WHERE n.p = true RETURN n.node_id", {}, "true"),
])
def test_a_string_or_boolean_equality_keeps_a_val_prefilter(cypher, params, value):
    sql, binds = _q(cypher, params)
    assert ".val = ?" in sql, sql
    assert value in binds, binds


def test_a_cross_filter_compares_both_rows_by_their_markers():
    sql, _ = _q("MATCH (a:L)-[:R]->(b:L) WHERE a.k < b.k RETURN a.node_id")
    assert sql.count("Graph_KG.CY_PKIND_T(") == 2 and JCMP in sql, sql
    assert "'<')" in sql, sql


@pytest.mark.parametrize("cypher, params", [
    ("MATCH (n:L) WHERE n.p IN [1, 'a'] RETURN n.node_id", {}),
    ("MATCH (n:L) WHERE n.p IN $v RETURN n.node_id", {"v": [True, 0.95]}),
])
def test_in_is_an_equality_per_element(cypher, params):
    sql, _ = _q(cypher, params)
    assert sql.count(JCMP) == 2, sql
    assert "'True'" not in sql and "ASCII($LISTBUILD" not in sql[sql.rindex("WHERE"):], sql


def test_in_with_a_null_element_is_null_where_nothing_matches():
    sql, _ = _q("MATCH (n:L) WHERE n.p IN [1, null] RETURN n.node_id")
    assert sql.count(JCMP) == 1 and "NULL" in sql[sql.rindex("WHERE"):], sql


@pytest.mark.parametrize("cypher, params", [
    ("MATCH ()-[r:R]->() WHERE r.p = 1 RETURN 1", {}),
    ("MATCH ()-[r:R]->() WHERE r.p > $v RETURN 1", {"v": "a"}),
    ("MATCH ()-[r:R {p: 1}]->() RETURN 1", {}),
    ("MATCH ()-[r:R {p: $v}]->() RETURN 1", {"v": [1, 2]}),
    ("MATCH ()-[r:R]->() WHERE r.p IN [true] RETURN 1", {}),
    ("MATCH ()-[r:R]->() WITH r.p AS w WHERE w <> $v RETURN w", {"v": 1.0}),
])
def test_a_relationship_leaf_compares_through_cy_jcmp_t_as_cy_rprop_t_reads_it(cypher, params):
    sql, _ = _q(cypher, params)
    assert JCMP in sql and "Graph_KG.CY_RPROP_T(" in sql, sql
    where = sql[sql.index("WHERE"):]
    assert "IN ('1', '1.0')" not in where and "'True'" not in where, where


@pytest.mark.parametrize("cypher, params", [c[:2] for c in NODE] + [
    ("MATCH ()-[r:R]->() WHERE r.p = 1 RETURN 1", {}),
    ("MATCH ()-[r:R {p: 1}]->() RETURN 1", {}),
    ("MATCH (n:L) WHERE n.p IN [1, 'a'] RETURN n.node_id", {}),
])
def test_without_typed_storage_the_sql_is_4_8_0s(cypher, params):
    sql, _ = _q(cypher, params, typed=False)
    assert JCMP not in sql and "CY_PKIND_T" not in sql, sql


def test_a_null_probe_is_null_before_the_query_runs():
    sql, _ = _q("MATCH (n:L) WHERE n.p = $v RETURN n.node_id", {"v": None})
    assert JCMP not in sql, sql


@pytest.mark.parametrize("cypher, params", [c[:2] for c in NODE] + [
    ("MATCH (n:L {p: $v}) RETURN n.node_id", {"v": "true"}),
    ("MATCH (n:L {p: $v}) RETURN n.node_id", {"v": ""}),
    ("MATCH (n:L {p: $v}) RETURN n.node_id", {"v": [1, 2]}),
    ("MATCH (n:L {p: $v}) RETURN n.node_id", {"v": {"a": 1}}),
    ("MATCH (n:L) WHERE n.p IN $v RETURN n.node_id", {"v": ["a", None]}),
    ("MATCH ()-[r:R {p: $v}]->() RETURN 1", {"v": "x"}),
])
def test_every_marker_has_its_value(cypher, params):
    """A parameter the comparison binds is bound once: as many values as markers (a value bound and left unused
    shifted every later one)."""
    sql, binds = _q(cypher, params)
    assert sql.count("?") == len(binds), (sql, binds)


@pytest.mark.parametrize("v", [[1, 2], {"a": 1}])
def test_an_inline_list_or_map_parameter_is_compared_as_its_json(v):
    sql, binds = _q("MATCH (n:L {p: $v}) RETURN n.node_id", {"v": v})
    assert JCMP in sql and "?, 'j', '=')" in sql, sql


def test_a_missing_value_sorts_as_null():
    """`ORDER BY n.p` of a node without p: CY_SORT_ID of no row is CY_SORT_KEY's null key 'z' (after every value, as
    openCypher orders null), where SQL's NULL sorted it first."""
    from iris_vector_graph.schema import GraphSchema

    ddl = next(d for d in GraphSchema.get_procedures_sql_list("Graph_KG") if "FUNCTION Graph_KG.CY_SORT_ID(" in d)
    assert 'If id = "" { Quit "z" }' in ddl


@pytest.mark.parametrize("cypher", [
    "MATCH ()-[r:R]->() WHERE r.p = 0.0 / 0.0 RETURN 1",
    "MATCH ()-[r:R {p: 0.0 / 0.0}]->() RETURN 1",
    "MATCH ()-[r:R]->() WHERE r.p IN [0.0 / 0.0] RETURN 1",
    "MATCH (n:L) WHERE n.p = 0.0 / 0.0 RETURN n.node_id",
    "MATCH (n:L) WHERE n.p < 1.0 / 0.0 RETURN n.node_id",
    "MATCH (n:L) WHERE n.p > -1.0 / 0.0 RETURN n.node_id",
])
def test_float_arithmetic_of_literals_is_its_value(cypher):
    """`0.0 / 0.0` is NaN before the query runs: compared as FloatText under tag "n", where SQL's CAST('NaN' AS
    DOUBLE) compared as text (edge `r.p = 0.0 / 0.0` matched a stored NaN; `{p: 0.0 / 0.0}` failed with -149)."""
    sql, _ = _q(cypher)
    assert JCMP in sql, sql
    assert "'n', " in sql and "CAST('NaN' AS DOUBLE)" not in sql and "CAST('INF' AS DOUBLE)" not in sql, sql


def test_integer_arithmetic_is_not_folded():
    """1 / 0 is an error in openCypher; it stays as the query computes it."""
    sql, _ = _q("MATCH (n:L) WHERE n.p = 1 / 0 RETURN n.node_id")
    assert "'n', " not in sql, sql


@pytest.mark.parametrize("q", [
    "MATCH ()-[r:R]->() RETURN r.p AS v ORDER BY v",
    "MATCH ()-[r:R]->() WITH r.p AS w RETURN w ORDER BY w",
    "MATCH (n:L) WITH n.node_id AS i, n.p AS w RETURN i ORDER BY w",
])
def test_a_typed_sort_key_reads_the_values_marker(q):
    """A value carried as marked text (CY_RPROP_T's, a WITH column's) sorts by its marker through CY_SORT_T, the key
    the native executor's TKey makes (TypedCmp.SortKey): CY_SORT_KEY read a string spelling a map as a map."""
    sql, _ = _q(q)
    order = sql[sql.rindex("ORDER BY"):]
    assert "Graph_KG.CY_SORT_T(" in order and "CY_SORT_KEY(" not in order, order


def test_without_typed_storage_the_sort_key_is_4_8_0s():
    sql, _ = _q("MATCH ()-[r:R]->() RETURN r.p AS v ORDER BY v", typed=False)
    assert "CY_SORT_T(" not in sql, sql


def test_a_computed_sort_key_reads_its_text_as_cy_sort_key():
    """An UNWIND element is JSON_TABLE's text ('3'): kind 'x' reads number text as the number; 'v' (a stored value's
    bytes, where string text spelling a number is a string) is for a node value only."""
    sql, _ = _q("UNWIND [3, 1, 2] AS x RETURN x ORDER BY x")
    order = sql[sql.rindex("ORDER BY"):]
    assert "'x'))" in order and "'v'" not in order, order


@pytest.mark.parametrize("q", [
    "MATCH (a:L)-[:R]->(m) RETURN m.p AS p, count(*) AS c ORDER BY p",
    "MATCH (n:L) WITH n.p AS w RETURN w ORDER BY w",
])
def test_a_row_readers_answer_sorts_by_its_bytes(q):
    """CY_TYPED_ID and CY_TYPED mark every number, so unmarked text from them is a string, a boolean or JSON: kind
    'v' (a number's text is a string), where 'x' sorted the string '1' with the numbers."""
    sql, _ = _q(q)
    order = sql[sql.rindex("ORDER BY"):]
    assert "Graph_KG.CY_SORT_T(" in order and "'v'))" in order, order


def test_a_typed_reader_inside_an_expression_is_computed():
    assert not translator._is_typed_reader_text("Graph_KG.CY_TYPED_ID(p4.%ID) || 'x'")
    assert not translator._is_typed_reader_text("Graph_KG.CY_TYPED(a) + Graph_KG.CY_TYPED(b)")
    assert translator._is_typed_reader_text("Graph_KG.CY_TYPED_ID(p4.%ID)")


@pytest.mark.parametrize("q, leaf", [
    ("MATCH (a:L)-[r:R]->(b) RETURN a.node_id ORDER BY r.p", "Graph_KG.CY_RPROP_T("),
    ("MATCH (a:L)-[r:R]->(b) WITH a.node_id AS i, r.p AS w RETURN i ORDER BY w", "__t_w"),
])
def test_a_relationship_value_sorts_by_its_marked_form(q, leaf):
    """`ORDER BY r.p` (not returned) and a WITH column of one sort by the leaf as CY_RPROP_T reads it, not by
    JSON_VALUE's or CY_REL_PROP's text (a string spelling a map sorted as the map)."""
    sql, _ = _q(q)
    order = sql[sql.rindex("ORDER BY"):]
    assert "Graph_KG.CY_SORT_T(" in order and leaf in order and "JSON_VALUE" not in order, order


def _q_as_of(cypher, params=None, marked=True):
    """An as-of read's SQL (spec 265: the four data tables in a scratch schema), of a typed namespace (`marked`: its
    scratch rows carry the revision's markers, rdf_props.vmark)."""
    with translator.data_schema("IVGAsOf1"), translator.as_of_marks(marked):
        return _q(cypher, params)


VMARK = "COALESCE({p}.vmark, 'v')"


@pytest.mark.parametrize("cypher, params", [
    ("MATCH (n:L) WHERE n.p = 0.5 RETURN n.node_id", {}),
    ("MATCH (n:L) WHERE n.p < $v RETURN n.node_id", {"v": 1.0}),
    ("MATCH (n:L) WHERE n.p = -0.0 RETURN n.node_id", {}),
    ("MATCH (n:L) WHERE n.p >= $v RETURN n.node_id", {"v": float("-inf")}),
    ("MATCH (n:L {p: 0.5}) RETURN n.node_id", {}),
    ("MATCH (n:L) WHERE n.p IN [0.5, 0.25] RETURN n.node_id", {}),
])
def test_an_as_of_comparison_reads_the_scratch_rows_marker(cypher, params):
    """Inside an as-of read a ledger float is FloatText marked F in the scratch row's vmark: it compares through
    CY_JCMP_T (TypedCmp.Cmp) with that marker as the tag, as on the live namespace; the live markers are not the
    revision's, so CY_PKIND_T is not read."""
    sql, binds = _q_as_of(cypher, params)
    assert JCMP in sql and ".vmark, 'v')" in sql and "CY_PKIND_T" not in sql, sql
    assert "IVGAsOf1.rdf_props" in sql, sql
    assert sql.count("?") == len(binds), (sql, binds)


@pytest.mark.parametrize("cypher", [
    "MATCH (n:L) RETURN n.node_id ORDER BY n.p",
    "MATCH (n:L) RETURN n.node_id ORDER BY n.p DESC LIMIT 3",
])
def test_an_as_of_sort_reads_the_scratch_rows_marker(cypher):
    """ORDER BY of an as-of node value: CY_SORT_T of the scratch row's text and vmark (TypedCmp.SortKey: FloatText
    nan, inf, -inf and -0.0 as the numbers), where CY_SORT_KEY sorted the FloatText as strings."""
    sql, _ = _q_as_of(cypher)
    order = sql[sql.rindex("ORDER BY"):]
    assert "Graph_KG.CY_SORT_T(" in order and ".vmark, 'v')" in order and "CY_SORT_ID" not in order, order


def test_an_untyped_namespaces_as_of_read_is_4_8_0s():
    sql, _ = _q_as_of("MATCH (n:L) WHERE n.p = 0.5 RETURN n.node_id ORDER BY n.p", marked=False)
    assert JCMP not in sql and "CY_SORT_T" not in sql and "vmark" not in sql, sql
