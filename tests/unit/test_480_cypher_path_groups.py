"""4.8.0: parenthesised quantified path patterns, `((a)-[:R]->(b)){1,3}` and `(s) (-[:R]->(b)){2} (t)`, translator level
(no database); tests/e2e/test_480_cypher_paths_e2e.py runs the same forms against one.

A group of one plain relationship is the variable-length hop the quantified relationship already is. Any other group is
written out once per repetition count and joined by UNION ALL. Group variables are lists.
"""

from __future__ import annotations

import dataclasses

import pytest

from iris_vector_graph.cypher import ast
from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.quantified_paths import QPP_MAX_REPETITIONS
from iris_vector_graph.cypher.translator import translate_to_sql


def _sql(query, params=None):
    r = translate_to_sql(parse_query(query), params or {})
    return "\n".join(r.sql) if isinstance(r.sql, list) else r.sql


def _rels_of(q):
    return [
        r
        for part in q.query_parts
        for c in part.clauses
        if isinstance(c, ast.MatchClause)
        for p in c.patterns
        for r in p.relationships
    ]


def _rels(query):
    return _rels_of(parse_query(query))


def _walk_nodes(obj):
    stack = [obj]
    while stack:
        cur = stack.pop()
        yield cur
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
        elif dataclasses.is_dataclass(cur) and not isinstance(cur, type):
            stack.extend(getattr(cur, f.name) for f in dataclasses.fields(cur))


# --- one relationship: the variable-length hop --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "group, plain",
    [
        ("(s) ((x)-[:R]->(y)){1,3} (t)", "(s)-[:R]->{1,3}(t)"),
        ("(s) (-[:R]->(y)){2} (t)", "(s)-[:R]->{2}(t)"),
        ("(s) ((x)-[:R]->(y))+ (t)", "(s)-[:R]->+(t)"),
        ("(s) ((x)-[:R]->(y))* (t)", "(s)-[:R]->*(t)"),
        ("(s) ((x)-[:R]->(y))? (t)", "(s)-[:R]->?(t)"),
        ("(s) ((x)<-[:R]-(y)){2,} (t)", "(s)<-[:R]-{2,}(t)"),
        ("(s) ((x)-[:R]-(y)){,2} (t)", "(s)-[:R]-{,2}(t)"),
    ],
)
def test_a_group_of_one_relationship_is_the_quantified_relationship(group, plain):
    """The answers are the same, so the SQL is: a group whose variables nothing reads is the variable-length hop."""
    assert _sql(f"MATCH {group} RETURN s, t") == _sql(f"MATCH {plain} RETURN s, t")


def test_a_group_of_one_relationship_keeps_its_type_alternatives_and_its_variable():
    (rel,) = _rels("MATCH (s) ((x)-[r:R|S]->(y)){1,3} (t) RETURN s, size(r) AS n")
    assert (rel.variable, rel.types, rel.variable_length.min_hops, rel.variable_length.max_hops) == (
        "r", ["R", "S"], 1, 3)


def test_a_group_that_stands_alone_has_anonymous_end_nodes():
    q = parse_query("MATCH ((a)-[:R]->(b)){2} RETURN count(*) AS c")
    (pat,) = q.query_parts[0].clauses[0].patterns
    assert pat.nodes[0].variable is None and pat.nodes[1].variable is None
    assert pat.relationships[0].variable_length.min_hops == 2


def test_the_group_variables_a_query_reads_are_the_lists_of_the_path():
    q = parse_query("MATCH (s) ((x)-[:R]->(y)){1,3} (t) WHERE size(x) > 1 RETURN x, y, t")
    (clause, where) = q.query_parts[0].clauses
    (named,) = clause.named_paths  # a path variable the lists are read from
    exprs = {i.alias: i.expression for i in q.return_clause.items if i.alias}
    assert exprs["x"].function_name == "reverse" and exprs["y"].function_name == "tail"
    reads = [n for n in _walk_nodes(where) if isinstance(n, ast.Variable)]
    assert [v.name for v in reads] == [named.variable]  # the WHERE reads the path, not a variable `x`


def test_a_group_whose_variables_nothing_reads_names_no_path():
    q = parse_query("MATCH (s) ((x)-[:R]->(y)){1,3} (t) WHERE t.k > 1 RETURN t")
    assert q.query_parts[0].clauses[0].named_paths == []


def test_the_path_variable_of_a_group_pattern_is_kept():
    q = parse_query("MATCH p = (s) ((x)-[:R]->(y)){1,3} (t) RETURN length(p), x")
    (named,) = q.query_parts[0].clauses[0].named_paths
    assert named.variable == "p" and named.pattern.relationships[0].variable_length is not None


def test_a_group_with_no_quantifier_repeats_once():
    (rel,) = _rels("MATCH (s) ((x)-[:R]->(y)) (t) RETURN s, t")
    assert (rel.variable_length.min_hops, rel.variable_length.max_hops) == (1, 1)


def test_the_pattern_goes_on_before_and_after_a_group():
    rels = _rels("MATCH (a)-[:E]->(s) ((x)-[:R]->(y)){2} (t)-[:F]->(c) RETURN c")
    assert [r.types for r in rels] == [["E"], ["R"], ["F"]] and rels[1].variable_length.min_hops == 2


def test_an_empty_interval_of_one_relationship_matches_nothing_as_a_star_range_does():
    assert _rels("MATCH (s) ((a)-[:R]->(b)){3,1} (t) RETURN t")[0].types == [ast.EMPTY_INTERVAL_TYPE]


# --- anything else: written out once per repetition count ----------------------------------------------------------------


def test_a_group_of_several_relationships_is_written_out_once_per_count():
    rels = _rels("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){2} (t) RETURN t")
    assert [r.types for r in rels] == [["R"], ["S"], ["R"], ["S"]]


def test_a_range_of_counts_is_a_union_all_of_the_counts():
    q = parse_query("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,3} (t) RETURN t")
    counts = [len(_rels_of(q))] + [len(_rels_of(b["query"])) for b in q.union_queries]
    assert counts == [2, 4, 6] and all(b["all"] for b in q.union_queries)


def test_zero_repetitions_make_the_two_end_nodes_one():
    q = parse_query("MATCH (s:P) ((a)-[:R]->(m)-[:S]->(b)){0,1} (t:Q) RETURN t")
    zero = next(b for b in [q] + [u["query"] for u in q.union_queries] if not _rels_of(b))
    (pat,) = zero.query_parts[0].clauses[0].patterns
    assert len(pat.nodes) == 1 and sorted(pat.nodes[0].labels) == ["P", "Q"]


def test_a_group_with_a_label_or_a_where_is_written_out_even_for_one_relationship():
    assert len(_rels("MATCH (s) ((x)-[:R]->(y:Z)){3} (t) RETURN t")) == 3
    q = parse_query("MATCH (s) ((x)-[:R]->(y) WHERE y.k < 20){2} (t) RETURN t")
    where = q.query_parts[0].clauses[1].expression
    refs = {n.variable for n in _walk_nodes(where) if isinstance(n, ast.PropertyReference)}
    # one per repetition, not the group's `y`: the first repetition's `y` is the node the second starts at, the
    # second's is the pattern's own `t`
    assert refs == {"__ivg_qp1_n1", "t"}


def test_the_group_variables_of_a_written_out_group_are_lists_of_the_repetitions_nodes():
    q = parse_query("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){2} (t) RETURN a, m, b")
    items = {i.alias: i.expression.value for i in q.return_clause.items}
    assert {k: len(v) for k, v in items.items()} == {"a": 2, "m": 2, "b": 2}
    # a's second element is the node where the first repetition ended, which is b's first
    assert items["a"][1].name == items["b"][0].name
    # a starts at the node before the group; b ends at the node after it
    assert items["a"][0].name == "s" and items["b"][1].name == "t"


@pytest.mark.parametrize(
    "query, why",
    [
        ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b))+ (t) RETURN t", "no upper bound"),
        ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,%d} (t) RETURN t" % (QPP_MAX_REPETITIONS + 1), str(QPP_MAX_REPETITIONS)),
        ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,2} (t) RETURN count(*)", "aggregates"),
        ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,2} (t) RETURN t ORDER BY t.k", "ORDER BY"),
        ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,2} (t) RETURN DISTINCT t", "DISTINCT"),
        ("OPTIONAL MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,2} (t) RETURN t", "OPTIONAL MATCH"),
        ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,2} (t) SET s.x = 1", "no RETURN"),
        ("MATCH (s) ((a)-[:R]->(m)-[:S]->(b)){1,2} (t) RETURN t UNION MATCH (u) RETURN u", "UNION"),
        ("MATCH (s) ((a)-[:R]->(b)){1,2} ((c)-[:S]->(d)){1,2} (t) RETURN t", "one per query"),
        ("MATCH (a) ((a)-[:R]->(b)){2} (t) RETURN t", "`a`"),
        ("CREATE (s) ((a)-[:R]->(b)){2} (t)", "MATCH and OPTIONAL MATCH"),
        ("MATCH (s) (((a)-[:R]->(b)){2}-[:S]->(c)){2} (t) RETURN t", "MATCH and OPTIONAL MATCH"),
    ],
)
def test_a_group_that_cannot_be_lowered_is_refused_by_name(query, why):
    with pytest.raises(CypherParseError, match="UnsupportedFeature") as err:
        parse_query(query)
    assert why in str(err.value)


def test_an_optional_group_whose_variables_are_read_is_refused_and_one_that_is_not_translates():
    """The lists come from the path, which is null when the OPTIONAL MATCH found nothing."""
    with pytest.raises(CypherParseError, match="UnsupportedFeature") as err:
        parse_query("MATCH (a) OPTIONAL MATCH (a) ((x)-[:R]->(y)){2} (t) RETURN size(x)")
    assert "OPTIONAL MATCH" in str(err.value)
    assert "LEFT" in _sql("MATCH (a) OPTIONAL MATCH (a) ((x)-[:R]->(y)){2} (t) RETURN a, t").upper()


# --- a list literal of node variables reads their properties ----------------------------------------------------------------


def test_a_comprehension_over_a_list_literal_of_nodes_reads_their_properties_from_the_store():
    """`[n IN [a, b] | n.k]` answered a null for each element: the nodes' ids were read as JSON objects."""
    sql = _sql("MATCH (a:P)-[:R]->(b:P) RETURN [n IN [a, b] | n.k] AS ks")
    assert "rdf_props WHERE s = lc" in sql


# --- a UNION keeps the decoding of the columns every branch decodes ----------------------------------------------------------


def test_a_union_decodes_the_list_columns_its_branches_all_return():
    """A UNION answered a list column as its JSON text."""
    r = translate_to_sql(
        parse_query(
            "MATCH (a:P)-[:R]->(b) RETURN [n IN [a, b] | n.k] AS ks UNION ALL "
            "MATCH (a:Q)-[:R]->(b) RETURN [n IN [a, b] | n.k] AS ks"
        ),
        {},
    )
    assert r.json_value_columns == ["ks"]


# --- size() of tail() and of reverse() of a list counts the list ------------------------------------------------------------


@pytest.mark.parametrize("expr", ["tail(nodes(p))", "reverse(tail(reverse(nodes(p))))", "tail([1, 2, 3])"])
def test_size_of_a_tail_or_a_reversed_list_is_the_length_of_the_list_not_of_its_text(expr):
    sql = _sql(f"MATCH p = (a)-[:R*1..3]->(b) RETURN size({expr}) AS n")
    assert "JSON_ARRAYLENGTH" in sql and "CY_STR_SIZE" not in sql


def test_size_of_a_reversed_string_is_still_a_string_length():
    assert "CY_STR_SIZE" in _sql("MATCH (a) RETURN size(reverse(a.name)) AS n")
