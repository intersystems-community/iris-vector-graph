"""Cypher that public projects write and IVG 4.7.2 does not translate, or translates wrongly.

One strict xfail per root cause; the xfail reason is the root-cause id. Each query is a minimal one written for this
file. A test that starts to pass fails the run (strict), which is the cue to remove its marker and the id from the
list: the fix landed.

Three kinds of root cause, by what the translator does today:

* translate errors (a parse error, an unsupported-feature error, an unknown-variable error, a crash): the test asks
  for a translation and gets an exception;
* placeholder/parameter arity: the translation succeeds but the SQL has a different number of `?` than bound values.
  The repository has met this class before (`Incorrect number of parameters`, see
  tests/unit/test_comparison_parameter_binding.py); nothing here runs the SQL;
* a bound parameter that vanishes from the statement.

"Grounded" in a test's comment means the construct is in the vendored openCypher grammar (vendor/opencypher/grammar)
or the vendored TCK. "Semantics unknown" means neither source defines it: the test then asks only that the text is
accepted, and says nothing about what it should answer.
"""

from __future__ import annotations

import json
import re

import pytest

from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql
from iris_vector_graph.errors import GraphWriteError

_TRANSLATE_ERRORS = (CypherParseError, SyntaxError, ValueError, TypeError, GraphWriteError)


def _translate(query, params=None):
    return translate_to_sql(parse_query(query), params or {})


def _placeholders(sql):
    """`?` outside string literals and quoted identifiers."""
    text = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return re.sub(r'"[^"]*"', '""', text).count("?")


def _arity_gaps(query, params=None):
    """[(statement index, placeholders, bound values)] for each statement whose two counts differ."""
    r = _translate(query, params)
    sql = r.sql if isinstance(r.sql, list) else [r.sql]
    bound = r.parameters if isinstance(r.sql, list) else [r.parameters]
    gaps = []
    for i, (s, p) in enumerate(zip(sql, bound)):
        if s.startswith("__"):
            s = s.split("\n", 1)[-1]  # a marker line, then the statement
        if _placeholders(s) != len(p):
            gaps.append((i, _placeholders(s), len(p)))
    return gaps


def _xfail(root_cause, raises):
    return pytest.mark.xfail(strict=True, reason=root_cause, raises=raises)


# --- translate errors: (root cause, minimal query, parameters, what the grammar sources say) -----------------------

TRANSLATE_CASES = [
    # grounded: vendor/opencypher/grammar, <identifier> includes the words of <non-reserved word> (ORDER, END, LIMIT ...)
    ("keyword-identifier", "MATCH (n:X) RETURN n.order", {}),
    # grounded: <map projection element> has <literal map field> and <all fields selector>
    ("map-projection", "MATCH (n:X) RETURN n {.a, b: 1} AS m", {}),
    # grounded: <element pattern where clause>
    ("inline-where", "MATCH (n:X WHERE n.a > 1) RETURN n", {}),
    # grounded: <label expression> (and, or, not, wildcard)
    ("label-expression", "MATCH (n:A&B) RETURN n", {}),
    # grounded: <graph pattern quantifier>
    ("quantified-path", "MATCH (a:X)-[:R]->+(b:X) RETURN b", {}),
    # grounded: <exists expression> takes a <procedure specification>, and a statement may hold UNION
    ("union-in-braces", "MATCH (p:P) WHERE EXISTS { MATCH (p)-[:R]->(q) UNION MATCH (p)<-[:S]-(q) } RETURN p", {}),
    # grounded: a WITH's WHERE reads the projected names; `=` works, `IN` does not
    ("with-alias-where-in", "MATCH (a:V) WITH a.label AS al WHERE al IN ['x', 'y'] RETURN al", {}),
    # grounded: a variable a WITH does not carry is out of scope, so a later clause may bind the name again
    ("var-rebind-after-with", "MATCH (n:X) WITH n.id AS i UNWIND [1, 2] AS n RETURN i, n", {}),
    # grounded: relationships(p) on a path a WITH carries (nodes(p) and length(p) work there)
    ("rel-fn-after-with", "MATCH p = (a:A)-[:R]->(b:B) WITH p RETURN relationships(p) AS rs", {}),
    # a list literal that holds a property reference is a plain value (crash: TypeError, not a CypherError)
    ("list-propref-crash", "MATCH (n:X) SET n.x = [n.y]", {}),
    # refused on purpose today; the SET value is an ordinary expression, so a parameter inside one is plain Cypher
    ("set-param-in-expression", "MATCH (n:X {id: 1}) SET n.k = coalesce($v, n.k)", {"v": 1}),
    # refused on purpose (4.6.0 R305); the TCK's Set4/Set5 use map literals only, a map read from a row is not covered
    ("set-map-computed", "UNWIND $rows AS row MERGE (n:X {id: row.id}) SET n += row.props", {"rows": [{"id": 1, "props": {"a": 1}}]}),
    # refused on purpose (docs/KNOWN_ISSUES.md); the TCK's Create2 stores relationship properties
    ("rel-prop-computed", "MATCH (a:X), (b:X) CREATE (a)-[:R {at: datetime()}]->(b)", {}),
    # the guard refuses a write after a WITH when an earlier SET changed the rows; here the SET writes `title`, and
    # the MATCH after the WITH reads neither `title` nor the merge key
    (
        "write-after-with-guard",
        "UNWIND $rows AS row MERGE (m:M {id: row.id}) SET m.title = row.t "
        "WITH m, row OPTIONAL MATCH (m)-[old:G]->(:Genre) DELETE old",
        {"rows": [{"id": 1, "t": "a"}]},
    ),
    # semantics unknown: neither source has a CALL subquery, a FOREACH, COUNT/COLLECT subqueries, dynamic labels,
    # a type predicate, `||`, parameters as pattern properties, a semicolon, OPTIONAL CALL, or exists(pattern)
    ("scoped-call", "MATCH (n:X) CALL (n) { MATCH (n)-[:R]->(m) RETURN m } RETURN n, m", {}),
    # a subquery with no RETURN (a write-only body), alone or followed by IN TRANSACTIONS
    ("call-subquery-unit", "MATCH (n:X) CALL { WITH n SET n.x = 1 } RETURN n", {}),
    ("count-collect-subquery", "MATCH (n:X) WHERE COUNT { (n)-[:R]->() } > 1 RETURN n", {}),
    ("dynamic-label", "MATCH (n:$($label)) RETURN n", {"label": "X"}),
    ("trailing-semicolon", "MATCH (n) RETURN n;", {}),
    ("concat-operator", "RETURN 'a' || 'b' AS s", {}),
    ("namespaced-function", "RETURN a.b.c(1) AS v", {}),
    ("param-properties", "MATCH (n:X $p) RETURN n", {"p": {"a": 1}}),
    ("optional-call", "OPTIONAL CALL db.labels() YIELD label RETURN label", {}),
    ("type-predicate", "MATCH (n:X) WHERE n.v IS :: INTEGER RETURN n", {}),
    ("foreach-binding", "MATCH (n:X) FOREACH (x IN [1, 2] | SET n.v = x)", {}),
    ("set-dynamic-property", "MATCH (n:X) SET n[$k] = $v", {"k": "a", "v": 1}),
    ("pattern-expression", "MATCH (p:P) WHERE exists((p)-[:R]->()) RETURN p", {}),
]


@pytest.mark.parametrize(
    "query, params",
    [pytest.param(q, p, id=rc, marks=_xfail(rc, _TRANSLATE_ERRORS)) for rc, q, p in TRANSLATE_CASES],
)
def test_the_query_translates(query, params):
    assert _translate(query, params).sql


# --- arity: the SQL has as many `?` as there are bound values -------------------------------------------------------

ARITY_CASES = [
    # any/all/none/single and a list comprehension repeat the predicate's SQL, and its parameter is bound once
    ("arity-quantifier-param", "MATCH (n:X) WHERE any(k IN n.refs WHERE k = $p) RETURN n.id AS id", {"p": "a"}),
    # XOR over label predicates
    ("arity-xor", "MATCH (n:L1) WHERE n:A XOR n:B RETURN n.id AS id", {}),
    # a grouping key that holds a parameter beside an aggregate
    ("arity-group-key-param", "MATCH (n:Node) RETURN n.value + $x AS v, count(*) AS c", {"x": 1}),
    # ORDER BY an alias whose expression holds a parameter
    ("arity-order-alias-param", "MATCH (n:Node) RETURN n.value + $x AS v ORDER BY v", {"x": 1}),
    # `$p IS NULL OR k.p = $p` in the WHERE of a statement that writes (the same WHERE with a RETURN is fine)
    ("arity-null-guard-write", "MATCH (k:Keyword) WHERE $p IS NULL OR k.p = $p SET k.x = 1", {"p": "a"}),
    # a parameter used twice in a CASE inside ON MATCH SET
    ("arity-merge-case", "MERGE (n:N {k: $k}) ON MATCH SET n.c = CASE WHEN n.c > $c THEN n.c ELSE $c END", {"k": "a", "c": 1}),
    # an undirected hop whose far node's property map names an UNWIND variable, with a parameter on the near node
    (
        "arity-undirected-unwind",
        "UNWIND $ids AS i MATCH (c:Entity {uuid: $c})-[:R]-(n:Entity {uuid: i}) RETURN n.uuid AS u",
        {"ids": ["a", "b"], "c": "x"},
    ),
    # more values bound than placeholders (ON CREATE SET and ON MATCH SET both write `a`)
    (
        "arity-merge-set-extra-param",
        "MERGE (u:User {email: $email}) ON CREATE SET u.a = $a, u.t = datetime() "
        "ON MATCH SET u.a = coalesce(u.a, $a), u.t = datetime() RETURN u",
        {"email": "e", "a": 1},
    ),
]


@pytest.mark.parametrize(
    "query, params",
    [pytest.param(q, p, id=rc, marks=_xfail(rc, AssertionError)) for rc, q, p in ARITY_CASES],
)
def test_every_placeholder_has_a_bound_value(query, params):
    assert _arity_gaps(query, params) == []


# --- a parameter that vanishes ---------------------------------------------------------------------------------------


@_xfail("rel-param-dropped", AssertionError)
@pytest.mark.parametrize(
    "query",
    [
        "CREATE (a)-[:R {w: $w}]->(b)",
        "MERGE (a:A {id: 1})-[:R {w: $w}]->(b:B {id: 2})",
    ],
)
def test_a_parameter_in_a_relationship_property_is_stored(query):
    """With both ends created by the statement the property's value is not in the SQL or its parameters (between
    MATCHed nodes it is stored, and a literal is stored in both cases)."""
    r = _translate(query, {"w": 7321})
    assert "7321" in json.dumps([r.sql, r.parameters], default=str)
