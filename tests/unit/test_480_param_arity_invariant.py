"""A translated statement binds exactly the values its placeholders take, in order, and loses no parameter.

For every query below (each hunt-corpus query that takes a parameter, and one or more per operator, function and
clause that takes a `$parameter`) each emitted statement must satisfy:

* the number of `?` outside string literals and quoted identifiers equals the number of bound values;
* every bound value is a plain driver value (no AST node leaks into the parameter list);
* every parameter the query names reaches the statement: its value is bound, or is written into the SQL text (a
  SKIP/LIMIT count is).

The invariant is the contract between the translator and the driver: a mismatch is `Incorrect number of parameters`
at execution (the engine logs it and returns no rows), or a value that was never sent (silent data loss).

`SQLQuery.parameters` holds one list per statement; a single statement's list is `parameters[0]`.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import translate_to_sql

from tests.unit import test_480_hunt_corpus as corpus

_PLAIN = (str, int, float, bool, type(None))


def _placeholders(sql: str) -> int:
    """`?` outside string literals and quoted identifiers."""
    text = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return re.sub(r'"[^"]*"', '""', text).count("?")


def _statements(result):
    """[(sql, bound values)] of a translation: one entry per statement, a marker line dropped."""
    if isinstance(result.sql, list):
        sqls, bound = result.sql, result.parameters
        assert len(sqls) == len(bound), f"{len(sqls)} statements, {len(bound)} bound lists"
    else:
        sqls, bound = [result.sql], result.parameters[:1] if result.parameters else [[]]
        assert len(result.parameters) <= 1, "a single statement carries one bound list"
    out = []
    for s, p in zip(sqls, bound):
        if s.startswith("__"):
            s = s.split("\n", 1)[-1]  # `__capture_ids__ key`, `__pin_stage__ ...`: a marker line, then the statement
        out.append((s, list(p)))
    return out


def _seen(value, bound, sql_text) -> bool:
    """Whether a parameter's value reached a statement: bound (alone, or inside a bound JSON text such as a stored
    relationship's properties), or written into the SQL text. Sentinel values are distinctive, so a substring test
    cannot be fooled by another value."""
    texts = [b for b in bound if isinstance(b, str)] + [sql_text]
    if isinstance(value, (list, tuple, dict)):
        if json.dumps(value) in bound or json.dumps(value, separators=(",", ":")) in bound:
            return True
        items = value.values() if isinstance(value, dict) else value
        return all(_seen(v, bound, sql_text) for v in items) if items else True
    if isinstance(value, bool) or value is None:
        return True
    if any(b == value and type(b) is type(value) for b in bound):
        return True
    return any(str(value) in t for t in texts)


def check(query: str, params: dict):
    result = translate_to_sql(parse_query(query), params)
    statements = _statements(result)
    for i, (sql, bound) in enumerate(statements):
        assert _placeholders(sql) == len(bound), (
            f"statement {i}: {_placeholders(sql)} placeholders, {len(bound)} bound values {bound!r}\n{sql}"
        )
        for b in bound:
            assert isinstance(b, _PLAIN), f"statement {i}: bound value {b!r} is not a driver value"
    every_bound = [b for _, bound in statements for b in bound]
    text = "\n".join(s for s, _ in statements)
    lost = [k for k, v in params.items() if not _seen(v, every_bound, text)]
    assert not lost, f"parameter(s) {lost} are in no statement or bound list"


# --- the hunt corpus: every query that takes a parameter ---------------------------------------------------------------

# the corpus's former strict-xfail arity cases (test_480_hunt_corpus.py, fixed in 4.8.0), kept here under their ids
FIXED_ARITY_CASES = [
    ("arity-quantifier-param", "MATCH (n:X) WHERE any(k IN n.refs WHERE k = $p) RETURN n.id AS id", {"p": "a"}),
    ("arity-xor", "MATCH (n:L1) WHERE n:A XOR n:B RETURN n.id AS id", {}),
    ("arity-group-key-param", "MATCH (n:Node) RETURN n.value + $x AS v, count(*) AS c", {"x": 1}),
    ("arity-order-alias-param", "MATCH (n:Node) RETURN n.value + $x AS v ORDER BY v", {"x": 1}),
    ("arity-null-guard-write", "MATCH (k:Keyword) WHERE $p IS NULL OR k.p = $p SET k.x = 1", {"p": "a"}),
    ("arity-merge-case", "MERGE (n:N {k: $k}) ON MATCH SET n.c = CASE WHEN n.c > $c THEN n.c ELSE $c END", {"k": "a", "c": 1}),
    (
        "arity-undirected-unwind",
        "UNWIND $ids AS i MATCH (c:Entity {uuid: $c})-[:R]-(n:Entity {uuid: i}) RETURN n.uuid AS u",
        {"ids": ["a", "b"], "c": "x"},
    ),
    (
        "arity-merge-set-extra-param",
        "MERGE (u:User {email: $email}) ON CREATE SET u.a = $a, u.t = datetime() "
        "ON MATCH SET u.a = coalesce(u.a, $a), u.t = datetime() RETURN u",
        {"email": "e", "a": 1},
    ),
]

CORPUS = (
    [(rc, q, p) for rc, q, p in corpus.TRANSLATE_CASES if p]
    + FIXED_ARITY_CASES
    + [("rel-param-dropped-create", "CREATE (a)-[:R {w: $w}]->(b)", {"w": 7321})]
    + [("rel-param-dropped-merge", "MERGE (a:A {id: 1})-[:R {w: $w}]->(b:B {id: 2})", {"w": 7321})]
)


@pytest.mark.parametrize("rc, query, params", CORPUS, ids=[c[0] for c in CORPUS])
def test_corpus_query_binds_what_it_places(rc, query, params):
    try:
        translate_to_sql(parse_query(query), params)
    except corpus._TRANSLATE_ERRORS:
        # a query the translator refuses has no statement to count; the corpus's own strict xfail covers it
        assert rc in {c[0] for c in corpus.TRANSLATE_CASES}, f"{rc} is an arity case and must translate"
        pytest.skip(f"{rc}: refused by the translator (a translate-error case in test_480_hunt_corpus.py)")
    check(query, params)


# --- one or more queries per operator, function and clause that takes a parameter -------------------------------------

LISTP = ["zl_a", "zl_b"]

READS = [
    # comparison operators
    ("eq", "MATCH (n:X) WHERE n.v = $p RETURN n.id AS id", {"p": "zq_eq"}),
    ("ne", "MATCH (n:X) WHERE n.v <> $p RETURN n.id AS id", {"p": "zq_ne"}),
    ("lt", "MATCH (n:X) WHERE n.v < $p RETURN n.id AS id", {"p": 7001}),
    ("le", "MATCH (n:X) WHERE n.v <= $p RETURN n.id AS id", {"p": 7002}),
    ("gt", "MATCH (n:X) WHERE n.v > $p RETURN n.id AS id", {"p": 7003}),
    ("ge", "MATCH (n:X) WHERE n.v >= $p RETURN n.id AS id", {"p": 7004}),
    ("window", "MATCH (n:X) WHERE n.v >= $lo AND n.v < $hi RETURN n.id AS id", {"lo": 7005, "hi": 7006}),
    ("param-on-left", "MATCH (n:X) WHERE $p = n.v RETURN n.id AS id", {"p": "zq_left"}),
    ("same-param-twice", "MATCH (n:X) WHERE n.a = $p AND n.b = $p RETURN n.id AS id", {"p": "zq_twice"}),
    ("in-param-list", "MATCH (n:X) WHERE n.v IN $ids RETURN n.id AS id", {"ids": LISTP}),
    ("param-in-prop-list", "MATCH (n:X) WHERE $p IN n.refs RETURN n.id AS id", {"p": "zq_inrefs"}),
    ("starts-with", "MATCH (n:X) WHERE n.name STARTS WITH $p RETURN n.id AS id", {"p": "zq_sw"}),
    ("ends-with", "MATCH (n:X) WHERE n.name ENDS WITH $p RETURN n.id AS id", {"p": "zq_ew"}),
    ("contains", "MATCH (n:X) WHERE n.name CONTAINS $p RETURN n.id AS id", {"p": "zq_ct"}),
    ("regex", "MATCH (n:X) WHERE n.name =~ $re RETURN n.id AS id", {"re": "zq_re.*"}),
    ("lower-contains", "MATCH (n:X) WHERE toLower(n.name) CONTAINS toLower($q) RETURN n.id AS id", {"q": "zq_lc"}),
    # boolean operators
    ("and-or", "MATCH (n:X) WHERE n.a = $a OR n.b = $b AND n.c = $c RETURN n.id AS id", {"a": "zq_a", "b": "zq_b", "c": "zq_c"}),
    ("not", "MATCH (n:X) WHERE NOT n.v = $p RETURN n.id AS id", {"p": "zq_not"}),
    ("xor-param", "MATCH (n:X) WHERE n.a = $a XOR n.b = $b RETURN n.id AS id", {"a": "zq_xa", "b": "zq_xb"}),
    ("xor-labels", "MATCH (n:X) WHERE n:A XOR n:B RETURN n.id AS id", {}),
    ("null-guard-read", "MATCH (k:Keyword) WHERE $p IS NULL OR k.p = $p RETURN k.id AS id", {"p": "zq_ng"}),
    ("is-null-param", "MATCH (n:X) WHERE $p IS NOT NULL AND n.v = $q RETURN n.id AS id", {"p": "zq_inn", "q": "zq_q"}),
    # quantifiers and comprehensions
    ("any", "MATCH (n:X) WHERE any(k IN n.refs WHERE k = $p) RETURN n.id AS id", {"p": "zq_any"}),
    ("all", "MATCH (n:X) WHERE all(k IN n.refs WHERE k = $p) RETURN n.id AS id", {"p": "zq_all"}),
    ("none", "MATCH (n:X) WHERE none(k IN n.refs WHERE k = $p) RETURN n.id AS id", {"p": "zq_none"}),
    ("single", "MATCH (n:X) WHERE single(k IN n.refs WHERE k = $p) RETURN n.id AS id", {"p": "zq_single"}),
    ("any-two-params", "MATCH (n:X) WHERE any(k IN n.refs WHERE k = $p OR k = $q) RETURN n.id AS id", {"p": "zq_a1", "q": "zq_a2"}),
    ("any-over-param-list", "MATCH (n:X) WHERE any(k IN $ids WHERE k = n.id) RETURN n.id AS id", {"ids": LISTP}),
    ("any-over-param-list-and-param", "MATCH (n:X) WHERE any(k IN $ids WHERE k = $p) RETURN n.id AS id", {"ids": LISTP, "p": "zq_ap"}),
    ("quantifier-in-return", "MATCH (n:X) RETURN any(k IN n.refs WHERE k = $p) AS hit", {"p": "zq_qr"}),
    ("list-comp-filter", "MATCH (n:X) RETURN [k IN n.refs WHERE k = $p] AS ks", {"p": "zq_lcf"}),
    ("list-comp-map", "MATCH (n:X) RETURN [k IN n.refs | k + $p] AS ks", {"p": "zq_lcm"}),
    ("list-comp-null-filter", "RETURN [v IN [$id, $src] WHERE v IS NOT NULL] AS vs", {"id": "zq_id", "src": "zq_src"}),
    # a reduce over a list the query gave is worked out when it is translated (4.8.0), so the list is read once more beside
    # it: the reduce is pinned to its answer in test_480_call_typing.py
    ("reduce", "RETURN reduce(s = 0, x IN $xs | s + x) AS t, $xs AS l", {"xs": [7101, 7102]}),
    # projections and functions
    ("return-param", "MATCH (n:X) RETURN n.id AS id, $p AS p", {"p": "zq_rp"}),
    ("return-arith", "MATCH (n:X) RETURN n.v + $p AS v", {"p": 7201}),
    ("return-coalesce", "MATCH (n:X) RETURN coalesce(n.v, $p) AS v", {"p": "zq_co"}),
    ("return-case", "MATCH (n:X) RETURN CASE WHEN n.v > $p THEN $a ELSE $b END AS v", {"p": 7202, "a": "zq_ca", "b": "zq_cb"}),
    ("return-case-simple", "MATCH (n:X) RETURN CASE n.v WHEN $p THEN 1 ELSE 0 END AS v", {"p": "zq_cs"}),
    ("return-function-args", "RETURN toString($p) AS s, size($xs) AS n, toUpper($q) AS u", {"p": 7203, "xs": LISTP, "q": "zq_up"}),
    ("return-list-and-map", "RETURN [$a, $b] AS l, {k: $c} AS m", {"a": "zq_l1", "b": "zq_l2", "c": "zq_m"}),
    ("list-index", "MATCH (n:X) RETURN n.refs[$i] AS b", {"i": 1}),
    ("size-compare", "MATCH (n:X) WHERE size(n.refs) > $p RETURN n.id AS id", {"p": 7204}),
    # aggregation, grouping, ordering, paging
    ("group-key-param", "MATCH (n:X) RETURN n.v + $x AS v, count(*) AS c", {"x": 7301}),
    ("group-key-param-two", "MATCH (n:X) RETURN n.v + $x AS v, n.w + $y AS w, count(*) AS c", {"x": 7302, "y": 7303}),
    ("agg-param-arg", "MATCH (n:X) RETURN sum(n.v * $k) AS s", {"k": 7304}),
    ("collect-param", "MATCH (n:X) RETURN collect(n.v + $k) AS s", {"k": 7305}),
    ("distinct-param", "MATCH (n:X) RETURN DISTINCT n.v + $k AS s", {"k": 7306}),
    ("order-alias-param", "MATCH (n:X) RETURN n.v + $x AS v ORDER BY v", {"x": 7307}),
    ("order-expr-param", "MATCH (n:X) RETURN n.id AS id ORDER BY n.v + $x DESC", {"x": 7308}),
    ("order-alias-desc-limit", "MATCH (n:X) RETURN n.v + $x AS v ORDER BY v DESC LIMIT $n", {"x": 7309, "n": 7310}),
    ("skip-limit", "MATCH (n:X) RETURN n.id AS id ORDER BY n.id SKIP $s LIMIT $l", {"s": 7311, "l": 7312}),
    ("group-order-agg", "MATCH (n:X) RETURN n.v + $x AS v, count(*) AS c ORDER BY c DESC, v", {"x": 7313}),
    ("with-agg-filter", "MATCH (n:X) WITH n.k AS k, count(*) AS c WHERE c > $min RETURN k", {"min": 7314}),
    ("with-param-alias", "MATCH (n:X) WITH n, $p AS p WHERE n.v = p RETURN n.id AS id", {"p": "zq_wp"}),
    ("with-order-limit", "MATCH (n:X) WITH n ORDER BY n.v + $x LIMIT 3 RETURN n.id AS id", {"x": 7315}),
    ("with-expr-group", "MATCH (n:X) WITH n.v + $x AS v, count(*) AS c RETURN v, c", {"x": 7316}),
    # patterns
    ("node-prop-map", "MATCH (n:X {id: $id}) RETURN n.v AS v", {"id": "zq_id1"}),
    ("rel-prop-where", "MATCH (a:X {id: $a})-[r:R]->(b) WHERE r.w > $w RETURN b.id AS id", {"a": "zq_ra", "w": 7401}),
    ("rel-prop-map", "MATCH (a:X)-[r:R {w: $w}]->(b) RETURN b.id AS id", {"w": 7402}),
    ("undirected-param", "MATCH (a:X {id: $a})-[:R]-(b) RETURN b.id AS id", {"a": "zq_ua"}),
    ("undirected-two-params", "MATCH (a:X {id: $a})-[:R]-(b:X {id: $b}) RETURN b.id AS id", {"a": "zq_ub1", "b": "zq_ub2"}),
    ("undirected-with-return-param", "MATCH (a:X {id: $a})-[:R]-(b) RETURN b.id AS id, $p AS p", {"a": "zq_uc", "p": "zq_ucp"}),
    ("unwind-then-match", "UNWIND $ids AS i MATCH (n:X {id: i}) RETURN n.v AS v", {"ids": LISTP}),
    ("unwind-undirected", "UNWIND $ids AS i MATCH (c:E {u: $c})-[:R]-(n:E {u: i}) RETURN n.u AS u", {"ids": LISTP, "c": "zq_uc2"}),
    ("unwind-undirected-two-params", "UNWIND $ids AS i MATCH (c:E {u: $c})-[:R]-(n:E {u: i}) WHERE n.w > $w RETURN n.u AS u", {"ids": LISTP, "c": "zq_uc3", "w": 7403}),
    ("var-length", "MATCH (a:X {id: $a})-[:R*1..3]->(b) RETURN b.id AS id", {"a": "zq_vl"}),
    ("optional-match", "MATCH (a:X {id: $a}) OPTIONAL MATCH (a)-[:R]->(b:X {id: $b}) RETURN a.id AS a, b.id AS b", {"a": "zq_oa", "b": "zq_ob"}),
    ("exists-subquery", "MATCH (n:X) WHERE EXISTS { MATCH (n)-[:R]->(m) WHERE m.id = $p } RETURN n.id AS id", {"p": "zq_es"}),
    ("exists-function", "MATCH (n:X) WHERE exists(n.v) AND n.v = $p RETURN n.id AS id", {"p": "zq_ef"}),
    ("union", "MATCH (n:A {id: $a}) RETURN n.id AS id UNION MATCH (n:B {id: $b}) RETURN n.id AS id", {"a": "zq_ua1", "b": "zq_ub"}),
    ("label-and-param", "MATCH (n) WHERE n:X AND n.v = $p RETURN n.id AS id", {"p": "zq_lp"}),
]

WRITES = [
    ("create-node", "CREATE (n:X {id: $id, v: $v})", {"id": "zq_cn", "v": 7501}),
    ("create-rel-prop-matched", "MATCH (a:X {id: $a}), (b:X {id: $b}) CREATE (a)-[:R {w: $w}]->(b)", {"a": "zq_ca1", "b": "zq_cb1", "w": 7502}),
    ("create-rel-prop-new", "CREATE (a)-[:R {w: $w}]->(b)", {"w": 7503}),
    ("create-rel-prop-new-labelled", "CREATE (a:A {id: $a})-[:R {w: $w, k: $k}]->(b:B {id: $b})", {"a": "zq_cr1", "b": "zq_cr2", "w": 7504, "k": "zq_rk"}),
    ("merge-rel-prop-new", "MERGE (a:A {id: 1})-[:R {w: $w}]->(b:B {id: 2})", {"w": 7505}),
    ("merge-node", "MERGE (n:N {k: $k}) RETURN n.k AS k", {"k": "zq_mn"}),
    ("merge-on-create", "MERGE (n:N {k: $k}) ON CREATE SET n.a = $a", {"k": "zq_mc", "a": "zq_mca"}),
    ("merge-on-match", "MERGE (n:N {k: $k}) ON MATCH SET n.a = $a", {"k": "zq_mm", "a": "zq_mma"}),
    ("merge-both-set", "MERGE (n:N {k: $k}) ON CREATE SET n.a = $a ON MATCH SET n.a = coalesce(n.a, $a), n.b = $b", {"k": "zq_mb", "a": "zq_mba", "b": "zq_mbb"}),
    ("merge-case-on-match", "MERGE (n:N {k: $k}) ON MATCH SET n.c = CASE WHEN n.c > $c THEN n.c ELSE $c END", {"k": "zq_mk", "c": 7506}),
    ("merge-rel-matched", "MATCH (a:A {id: $a}), (b:B {id: $b}) MERGE (a)-[r:R]->(b) SET r.w = $w", {"a": "zq_mr1", "b": "zq_mr2", "w": 7507}),
    ("set-prop", "MATCH (n:X {id: $id}) SET n.v = $v", {"id": "zq_sp", "v": 7508}),
    ("set-prop-expr", "MATCH (n:X {id: $id}) SET n.v = n.w + $p", {"id": "zq_se", "p": 7509}),
    ("set-plus-map", "MATCH (n:X {id: $id}) SET n += $m", {"id": "zq_sm", "m": {"a": 7511}}),
    ("set-replace-map", "MATCH (n:X {id: $id}) SET n = $m", {"id": "zq_sr", "m": {"a": 7512}}),
    ("set-two-props", "MATCH (n:X {id: $id}) SET n.a = $a, n.b = $b", {"id": "zq_s2", "a": 7513, "b": 7514}),
    ("set-rel-prop", "MATCH (a:X)-[r:R]->(b:X) WHERE r.w = $old SET r.w = $new", {"old": 7515, "new": 7516}),
    ("set-null-guard", "MATCH (k:Keyword) WHERE $p IS NULL OR k.p = $p SET k.x = 1", {"p": "zq_sg"}),
    ("set-where-param", "MATCH (n:X) WHERE n.v > $p SET n.big = true", {"p": 7517}),
    ("set-where-two-params", "MATCH (n:X) WHERE n.v > $p AND n.w < $q SET n.big = $f", {"p": 7518, "q": 7519, "f": "zq_f"}),
    ("remove-where-param", "MATCH (n:X) WHERE n.v = $p REMOVE n.big", {"p": 7520}),
    ("delete-where-param", "MATCH (n:X) WHERE n.v = $p DELETE n", {"p": 7521}),
    ("detach-delete", "MATCH (n:X {id: $id}) DETACH DELETE n", {"id": "zq_dd"}),
    ("delete-rel", "MATCH (a:X {id: $a})-[r:R]->(b) WHERE r.w > $w DELETE r", {"a": "zq_dr", "w": 7522}),
    ("unwind-merge-set", "UNWIND $rows AS row MERGE (n:X {id: row.id}) SET n.v = row.v", {"rows": [{"id": "zq_u1", "v": 7523}]}),
    ("unwind-create", "UNWIND $rows AS row CREATE (n:X {id: row.id, k: $k})", {"rows": [{"id": "zq_u2"}], "k": "zq_uk"}),
    ("unwind-match-set", "UNWIND $ids AS i MATCH (n:X {id: i}) SET n.t = $t", {"ids": LISTP, "t": "zq_ut"}),
    ("create-return-param", "CREATE (n:X {id: $id}) RETURN n.id AS id, $p AS p", {"id": "zq_cr", "p": "zq_crp"}),
    ("match-create-rel-return", "MATCH (a:X {id: $a}) CREATE (a)-[r:R {w: $w}]->(b:X {id: $b}) RETURN r.w AS w", {"a": "zq_mc1", "w": 7524, "b": "zq_mc2"}),
    ("set-label-where", "MATCH (n:X) WHERE n.v = $p SET n:Flagged", {"p": 7525}),
]

ALL = READS + WRITES


@pytest.mark.parametrize("name, query, params", ALL, ids=[c[0] for c in ALL])
def test_query_binds_what_it_places(name, query, params):
    check(query, params)


def test_every_query_in_the_list_is_named_once():
    names = [c[0] for c in ALL]
    assert len(names) == len(set(names))
    assert len(ALL) >= 40


# --- order: the right value in the right place --------------------------------------------------------------------------
#
# Equal counts are not enough: a parameter bound at the front of the list (or one that borrows its neighbour's slot)
# keeps the count right and answers from the wrong value. Each query below gives every parameter a distinctive number,
# renders the statement with the bound values written in, and reads where each number landed.


def _render(query, params, engine=None):
    result = translate_to_sql(parse_query(query), params, engine=engine)
    out = []
    for sql, bound in _statements(result):
        values = iter(bound)
        out.append(re.sub(r"\?", lambda _m: repr(next(values, "<MISSING>")), sql))
    return "\n".join(out)


def _numbers(text, prefix):
    return re.findall(rf"\b{prefix}\d\b", text)


def test_a_select_param_and_an_order_by_param_each_sit_where_they_are_used():
    sql = _render("MATCH (n:X) RETURN n.id AS id, n.v + $x AS v ORDER BY n.v * $y", {"x": 7001, "y": 7002})
    select, order = sql.split("ORDER BY")
    assert "7001" in select and "7002" not in select
    assert "7002" in order and "7001" not in order


def test_order_by_an_alias_that_holds_a_param_sorts_by_that_value():
    sql = _render("MATCH (n:X) RETURN n.v + $x AS v ORDER BY v", {"x": 7003})
    assert "7003" in sql.split("ORDER BY")[1]


def test_an_order_by_param_under_the_fetch_first_workaround_is_bound_in_the_sort_column():
    """`ORDER BY` + SKIP wraps the statement in a derived table that sorts by a projected `__sort0` column."""
    engine = SimpleNamespace(
        _fetch_first_unsafe=True, get_table_mapping=lambda *a, **k: None, get_rel_mapping=lambda *a, **k: None
    )
    q = "MATCH (n:X) RETURN n.id AS id, n.v + $x AS v ORDER BY n.v * $y SKIP 1 LIMIT 2"
    sql = _render(q, {"x": 7001, "y": 7002}, engine)
    assert "<MISSING>" not in sql
    assert sql.count("7002") == 1
    assert sql.index("7002") < sql.index("AS __sort0") < sql.index("FROM Graph_KG.nodes")


def test_a_where_param_follows_a_select_param():
    sql = _render("MATCH (n:X) WHERE n.v > $p RETURN n.v + $x AS v", {"p": 7004, "x": 7005})
    select, where = sql.split("WHERE", 1)
    assert "7005" in select and "7004" not in select
    assert "7004" in where and "7005" not in where


def test_a_null_guard_binds_its_param_at_both_places_in_the_where():
    sql = _render("MATCH (k:K) WHERE $p IS NULL OR k.p = $p RETURN k.id AS id", {"p": 7006})
    where = sql.split("WHERE", 1)[1]
    assert where.count("7006") == 2
    assert "7006" not in sql.split("WHERE", 1)[0]
    assert "7006 IS NULL" in where


def test_a_case_in_return_binds_the_conditions_and_results_in_text_order():
    q = "MATCH (n:X) RETURN CASE WHEN n.v > $lo THEN $hi WHEN n.v > $mid THEN $mid ELSE $lo END AS r"
    sql = _render(q, {"lo": 7101, "mid": 7102, "hi": 7103})
    case = sql[sql.index("CASE") : sql.index("FROM Graph_KG.nodes")]
    assert _numbers(case, "710") == ["7101", "7103", "7102", "7102", "7101"]


def test_xor_binds_each_side_twice_in_text_order():
    sql = _render("MATCH (n:X) WHERE (n.v = $a) XOR (n.v = $b) RETURN n.id AS id", {"a": 7201, "b": 7202})
    where = sql.split("WHERE", 1)[1]
    assert _numbers(where, "720") == ["7201", "7202", "7201", "7202"]


def test_a_group_key_that_holds_a_param_binds_it_in_select_and_group_by():
    sql = _render("MATCH (n:X) RETURN n.v + $x AS v, count(*) AS c", {"x": 7301})
    select, rest = sql.split("FROM Graph_KG.nodes", 1)
    assert "7301" in select
    assert "7301" in rest.split("GROUP BY", 1)[1]


def test_quantifier_param_in_the_list_and_in_the_predicate_each_bound_in_order():
    sql = _render("MATCH (n:X) WHERE any(k IN [n.id, $p] WHERE k = $q) RETURN n.id AS id", {"p": "PPP", "q": "QQQ"})
    where = sql.split("WHERE l1.s IS NOT NULL", 1)[1]
    # the predicate's `$q` is tested against each element; the list's `$p` is an element
    assert "qc4.k = 'QQQ'" in where
    assert "JSON_ARRAY('PPP')" in where
    assert where.count("PPP") == 1 and "'PPP'" not in where.split("JSON_TABLE")[0]


def test_an_undirected_hop_after_an_unwind_binds_the_anchor_in_each_branch():
    sql = _render(
        "UNWIND $ids AS i MATCH (c:E {uuid: $c})-[:R]-(n:E {uuid: i}) RETURN n.uuid AS u",
        {"ids": ["ida", "idb"], "c": "anchor7401"},
    )
    assert sql.count("anchor7401") >= 2
    assert "<MISSING>" not in sql
