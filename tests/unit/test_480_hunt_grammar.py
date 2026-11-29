"""Valid openCypher that IVG refuses, found by walking the grammar (scripts/dev/cypher_grammar_gen.py).

One strict xfail per root cause, each with the smallest query that shows it. Every test asserts that the query parses
and translates; each fails today for the reason in its id. When a fix lands the test XPASSes, strict mode fails the run,
and the fixer removes the marker. The order is the likelihood that an application writes the construct, most likely
first. No database is used: this is translate-level only.

The queries and their root causes are listed, with the message each one gives, in
scripts/dev/cypher_grammar_gaps.json; tests/unit/test_480_cypher_grammar_gen.py proves each one still fails the way
the file says.
"""

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

#: the parameters the queries use
PARAMS = {
    "pint": 7,
    "lim": 3,
    "props": {"a": 1, "b": "x"},
    "empty": [],
    "map": {"a": 1},
    "list": [1, 2, 3],
    "rows": [{"a": 1, "id": "x", "props": {"k": 1}}],
}

#: (root cause id, classification, the smallest query that shows it)
ROOT_CAUSES = [
    (
        "skip-limit-expression",
        "parse error",
        "MATCH (n) RETURN n SKIP $pint * $lim LIMIT $lim",
    ),
    (
        "skip-limit-function",
        "unsupported-feature",
        "MATCH (n) RETURN n LIMIT toInteger($pint)",
    ),
    (
        "set-from-map-value",
        "unsupported-feature",
        "UNWIND $rows AS row MATCH (n {id: row.a}) SET n += row.props",
    ),
    (
        "empty-unwind-scope",
        "unknown-variable-or-type-conflict",
        "UNWIND $empty AS row CREATE (n:L) RETURN n",
    ),
    (
        "set-computed-from-with-scalar",
        "unknown-variable-or-type-conflict",
        "WITH 5 AS s MATCH (c:L) SET c.v = s * 2",
    ),
    (
        "call-yield-then-clause",
        "parse error",
        "CALL ivg.neighbors('a') YIELD neighbor SET neighbor.seen = true",
    ),
    (
        "create-param-properties",
        "parse error",
        "CREATE (n:L $props)",
    ),
    (
        "with-star-and-items",
        "parse error",
        "MATCH (n) WITH *, n.a AS a RETURN a",
    ),
    (
        "relationships-of-carried-path",
        "unknown-variable-or-type-conflict",
        "MATCH p = (a)-->(b) WITH p RETURN relationships(p)",
    ),
    (
        "set-rel-property-computed",
        "unsupported-feature",
        "MATCH ()-[r:T]->() SET r.total = r.a + r.b",
    ),
    (
        "rel-bound-by-write-is-a-node",
        "unknown-variable-or-type-conflict",
        "CREATE (a)-[r:T]->(b) WITH r RETURN type(r)",
    ),
    (
        "optional-vlp-after-unwind",
        "translator crash",
        "UNWIND [1] AS x OPTIONAL MATCH (n)-[:T*1..2]->(m) RETURN m",
    ),
    (
        "map-projection",
        "parse error",
        "MATCH (n) RETURN n {.*}",
    ),
    (
        "set-map-literal-expression",
        "unsupported-feature",
        "MATCH (c:L) SET c = {v: c.a + 1}",
    ),
    (
        "set-param-element",
        "unsupported-feature",
        "MATCH (c) SET c.v = $map.a",
    ),
    (
        "set-from-two-variables",
        "unsupported-feature",
        "MATCH (n), (m), (c) SET c.v = n.a - m.a",
    ),
    (
        "create-rel-property-from-node",
        "unsupported-feature",
        "MATCH (n:L {a: 1}) CREATE (n)-[:T {w: n.a}]->(m:M)",
    ),
    (
        "pattern-comprehension-two-hops-after-with",
        "unknown-variable-or-type-conflict",
        "MATCH (n) WITH n RETURN [(n)-->(k)-->(j) | j.a]",
    ),
    (
        "keyword-after-dot",
        "parse error",
        "MATCH (n) RETURN n.end",
    ),
    (
        "create-named-path",
        "parse error",
        "CREATE p = (a:L)-[:T]->(b:M) RETURN p",
    ),
    (
        "pattern-comprehension-bound-to-path",
        "unknown-variable-or-type-conflict",
        "MATCH (n) RETURN [q = (n)-->(k) | length(q)]",
    ),
    (
        "delete-expression",
        "unsupported-feature",
        "MATCH ()-[r]->() DELETE startNode(r)",
    ),
    (
        "exists-subquery-several-patterns",
        "parse error",
        "MATCH (n) WHERE EXISTS { (n)-->(), (n)<--() } RETURN n",
    ),
    (
        "not-exists-subquery-with-return",
        "parse error",
        "MATCH (n) WHERE NOT EXISTS { MATCH (n)-[:T]->(k) RETURN k } RETURN n",
    ),
    (
        "list-literal-starting-with-parenthesis",
        "parse error",
        "RETURN [(1), 2]",
    ),
    (
        "unary-plus",
        "parse error",
        "RETURN +1",
    ),
    (
        "optional-match-unwind-write-scope",
        "unknown-variable-or-type-conflict",
        "OPTIONAL MATCH (n)-[rs:T]->(m) UNWIND [1] AS x SET n.a = 1 RETURN m",
    ),
    (
        "unwind-expression-after-write",
        "unknown-variable-or-type-conflict",
        "UNWIND [1] AS x CREATE (n) UNWIND range(0, 2) AS s RETURN s",
    ),
    (
        "comprehension-variable-shadowing",
        "translator crash",
        "RETURN [x IN [1, 2, 3] | [x IN range(1, 3) | x]] AS v",
    ),
    (
        "comprehension-variable-same-as-alias",
        "unknown-variable-or-type-conflict",
        "UNWIND [x IN range(1, 3) | x] AS x RETURN x",
    ),
    (
        "unpredictable-toboolean-in-comprehension",
        "translator crash",
        "RETURN [x IN [1, 2] | toBoolean('true')] AS v",
    ),
    (
        "with-order-by-map-alias-property",
        "unknown-variable-or-type-conflict",
        "MATCH (n) WITH {a: 1} AS m ORDER BY m.a RETURN m",
    ),
    (
        "with-order-by-parameter",
        "unknown-variable-or-type-conflict",
        "MATCH (c:L) WITH c ORDER BY $pint RETURN c",
    ),
    (
        "doubled-backtick-escape",
        "parse error",
        "MATCH (n:`a``b`) RETURN n",
    ),
    (
        "delimited-parameter-name",
        "parse error",
        "RETURN $`a b`",
    ),
    (
        "non-ascii-comprehension-variable",
        "unsupported-feature",
        "RETURN ALL(名前 IN [1] WHERE 名前 > 0) AS v",
    ),
    (
        "combining-character-in-name",
        "parse error",
        "MATCH (n:x́) RETURN n",
    ),
    (
        "write-after-with-guard",
        "unsupported-feature",
        "MATCH (n)-[r:T]->(m) WHERE n.a IS NOT NULL AND n:L SET r.a = [1, 2] WITH r AS w MERGE (n:L) ON MATCH SET n.m = 1 RETURN id(w)",
    ),
    (
        "pattern-comprehension-free-start",
        "unknown-variable-or-type-conflict",
        "MATCH (n) RETURN [(a)-->(m) WHERE a = n | m.a]",
    ),
]


def _translate(query):
    return translate_to_sql(parse_query(query), dict(PARAMS))


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(query, id=rc, marks=pytest.mark.xfail(strict=True, reason=rc))
        for rc, _classification, query in ROOT_CAUSES
    ],
)
def test_valid_cypher_translates(query):
    result = _translate(query)
    assert result is not None and result.sql, query


def test_one_test_per_root_cause():
    ids = [rc for rc, _c, _q in ROOT_CAUSES]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 30
