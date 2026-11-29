"""4.8.0: Cypher scope errors and computed values the openCypher TCK never exercises.

Translate-level only (no database): each case parses and translates a query, and asserts the SQL shape or the named
error. The live counterpart, which reads back the rows and the stored data, is tests/e2e/test_480_scope_e2e.py.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher.parser import CypherParseError, parse_query
from iris_vector_graph.cypher.translator import translate_to_sql


def tr(query, params=None):
    return translate_to_sql(parse_query(query), dict(params or {}))


def sql_of(query, params=None):
    r = tr(query, params)
    return r.sql if isinstance(r.sql, list) else [r.sql]


def one_sql(query, params=None):
    return "\n".join(s if isinstance(s, str) else str(s) for s in sql_of(query, params))


def placeholders(sql):
    text = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return re.sub(r'"[^"]*"', '""', text).count("?")


def arity_ok(query, params=None):
    r = tr(query, params)
    if isinstance(r.sql, list):
        pairs = list(zip(r.sql, r.parameters))
    else:
        pairs = [(r.sql, r.parameters[0])]
    for s, p in pairs:
        if s.startswith("__"):
            s = s.split("\n", 1)[-1]
        assert placeholders(s) == len(p), (s, p)


# --- 1. a WITH's WHERE reads the projected name in every operator ----------------------------------------------------


@pytest.mark.parametrize(
    "where",
    [
        "al IN ['x', 'y']",
        "NOT al IN ['x']",
        "al IN ['x'] AND al <> 'z'",
        "al CONTAINS 'x'",
        "al STARTS WITH 'x'",
        "al ENDS WITH 'x'",
        "al =~ 'x.*'",
        "al IN $l",
    ],
)
def test_with_where_reads_the_alias_in_any_operator(where):
    q = f"MATCH (a:V) WITH a.label AS al WHERE {where} RETURN al"
    out = one_sql(q, {"l": ["x"]})
    # the alias is replaced by what it names: the CTE's WHERE reads the stored property, never an unbound name `al`
    where = re.split(r"\sWHERE\s", out, maxsplit=1)[1].split("SELECT Graph_KG.CY_TYPED", 1)[0]
    assert not re.search(r"\bal\b", where), where
    arity_ok(q, {"l": ["x"]})


def test_with_where_in_keeps_a_local_name_of_the_same_spelling():
    # a comprehension variable that is also an alias is its own inside the comprehension
    q = "MATCH (a:V) WITH a.label AS al WHERE al IN [al IN ['x'] | al] RETURN al"
    tr(q)


def test_with_where_in_a_parameter_list_binds_each_element_once():
    # the operands were translated and the SQL dropped, which left the list's JSON text in the first slot of
    # `IN (?, ?, ?)` and lost the last element
    r = tr("MATCH (a:V) WITH a.label AS al WHERE al IN $l RETURN al", {"l": ["x", "y", "z"]})
    assert r.parameters[0][-3:] == ["x", "y", "z"]
    assert not any(isinstance(p, str) and p.startswith("[") for p in r.parameters[0])


# --- 2. a variable a WITH does not carry is out of scope: a later clause binds the name again ------------------------


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n:X) WITH n.id AS i UNWIND [1, 2] AS n RETURN i, n",
        "MATCH (n:X) WITH n.id AS i MATCH (m)-[n:R]->(k) RETURN i, n",
        "MATCH (n:X)-[r:R]->(m) WITH n.id AS i MATCH (r:Y) RETURN i, r",
        "UNWIND [1] AS n WITH 5 AS v MATCH (n:X) RETURN v, n",
        "MATCH (n:X) WITH count(*) AS c UNWIND [1] AS n RETURN c, n",
        "MATCH p = (a:A)-[:R]->(b:B) WITH a.id AS i UNWIND [1] AS p RETURN i, p",
        "MATCH (n:X) WITH n.id AS i WITH i, 1 AS j UNWIND [1] AS n RETURN i, n",
    ],
)
def test_a_name_the_with_dropped_binds_again(query):
    assert tr(query).sql


@pytest.mark.parametrize(
    "query, kind",
    [
        # still carried: the conflict stands
        ("MATCH (n:X) WITH n UNWIND [1, 2] AS n RETURN n", "VariableTypeConflict"),
        ("MATCH (n:X) WITH n, 1 AS j UNWIND [1] AS n RETURN n", "VariableTypeConflict"),
        ("MATCH (n:X) WITH * UNWIND [1] AS n RETURN n", "VariableTypeConflict"),
    ],
)
def test_a_name_the_with_carried_still_conflicts(query, kind):
    with pytest.raises(CypherParseError, match=kind):
        tr(query)


# --- 3. relationships(p) of a path a WITH carries ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "MATCH p = (a:A)-[:R]->(b:B) WITH p RETURN relationships(p) AS rs",
        "MATCH p = (a:A)-[:R]->(b:B) WITH p AS q RETURN size(relationships(q)) AS n",
        "MATCH p = (a:A)-[:R]->(b:B)-[:S]->(c:C) WITH p, a RETURN a.id AS i, relationships(p) AS rs",
        "MATCH p = (a:A)-[:R]->(b:B) WITH p UNWIND relationships(p) AS r RETURN r",
        "MATCH p = (a:A)-[:R]->(b:B) WITH p RETURN [r IN relationships(p) | r] AS rs",
    ],
)
def test_relationships_of_a_carried_path_translates(query):
    sql = one_sql(query)
    assert "$.rels" in sql


def test_relationships_of_a_carried_path_is_what_nodes_and_length_read():
    q = "MATCH p = (a:A)-[:R]->(b:B) WITH p RETURN nodes(p) AS ns, length(p) AS l, relationships(p) AS rs"
    sql = one_sql(q)
    assert "$.nodes" in sql and "$.rels" in sql


@pytest.mark.parametrize(
    "query",
    [
        "MATCH p = (a:A)-[:R]->(b:B) WITH p WITH p RETURN nodes(p), relationships(p), length(p)",
        "MATCH p = (a:A)-[:R]->(b:B) WITH p, a WITH p AS w WHERE length(w) > 0 RETURN nodes(w)",
        "MATCH p = (a:A)-[:R]->(b:B) WITH p WITH p AS q WITH q RETURN relationships(q)",
    ],
)
def test_a_path_stays_a_path_through_a_second_with(query):
    assert tr(query).sql


def test_relationships_of_a_name_that_is_no_path_is_still_refused():
    with pytest.raises(ValueError, match="not a named path variable"):
        tr("MATCH (a:A) WITH a RETURN relationships(a)")


# --- 4. a list that holds a property reference is a computed value, not a constant --------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n:X) SET n.x = [n.y]",
        "MATCH (n:X) SET n.x = [n.y, 1, 'a']",
        "MATCH (n:X) SET n.x = [n.y + 1, n.z]",
        "MATCH (n:X) SET n += {x: [n.y]}",
    ],
)
def test_a_list_holding_a_property_reference_translates(query):
    r = tr(query)
    assert r.sql
    text = one_sql(query)
    # the value is read per row, as RETURN [n.y] reads it: not a Python object json.dumps()ed into the statement
    assert "PropertyReference" not in text and "PropertyReference" not in str(r.parameters)


def test_a_nested_list_is_still_an_invalid_property_type():
    with pytest.raises(TypeError, match="InvalidPropertyType"):
        tr("MATCH (n:X) SET n.x = [[n.y], [2]]")


def test_a_constant_list_is_still_one_bound_value():
    r = tr("MATCH (n:X) SET n.x = [1, 2, 3]")
    assert "[1, 2, 3]" in str(r.parameters)


# --- 5. a parameter inside a SET expression is plain Cypher ----------------------------------------------------------


@pytest.mark.parametrize(
    "query, params",
    [
        ("MATCH (n:X {id: 1}) SET n.k = coalesce($v, n.k)", {"v": 1}),
        ("MATCH (n:X {id: 1}) SET n.k = coalesce($v, n.k)", {"v": None}),
        ("MATCH (n:X {id: 1}) SET n.k = toUpper($s) + n.suffix", {"s": "a"}),
        ("MATCH (n:X) WHERE n.id = $id SET n.k = coalesce($v, n.k), n.j = coalesce($w, n.j)", {"id": 3, "v": 1, "w": 2}),
        ("MATCH (n:X) WITH n SET n.k = coalesce($v, n.k)", {"v": 1}),
    ],
)
def test_a_parameter_inside_a_set_value_is_bound(query, params):
    arity_ok(query, params)
    r = tr(query, params)
    # the value's own bind is in the statement that reads it
    pairs = [(s, p) for s, p in zip(r.sql, r.parameters) if s.startswith("__capture_pairs__")]
    if not pairs and query.count("coalesce($") == query.count("coalesce("):
        # 4.8.0: coalesce of a parameter the query gave is known when it is translated: a value is the parameter itself,
        # bound as the write binds a literal; a null one leaves the property's own read
        v = next(iter(v for k, v in params.items() if k != "id"))
        assert (v is None) or any(v == b for stmt in r.parameters for b in stmt), (r.sql, r.parameters)
        return
    assert pairs, r.sql
    # a scalar the query was given is a literal of the value's SQL: it keeps its type (a bound text was stored as '5')
    text = " ".join(s for s, _p in pairs)
    for name in ("v", "s", "w"):
        v = params.get(name)
        if isinstance(v, int) and not isinstance(v, bool):
            assert f"(({v}))" in text, (name, text)
        elif isinstance(v, str):
            assert f"'{v}'" in text or f"'{v.upper()}'" in text, (name, text)


# --- 6. a relationship property computed from the row ------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (a:X), (b:X) CREATE (a)-[:R {at: datetime()}]->(b)",
        "MATCH (a:X), (b:X) CREATE (a)-[:R {w: a.k + b.k}]->(b)",
        "MATCH (a:X), (b:X) CREATE (a)-[:R {w: 1 + 2}]->(b)",
        "MATCH (a:X), (b:X) CREATE (a)-[:R {l: [a.k, 1]}]->(b)",
        "MATCH (a:X), (b:X) MERGE (a)-[:R {w: a.k * 2}]->(b)",
        "MATCH (a:X), (b:X) CREATE (a)-[:R {w: toUpper(a.name), at: datetime()}]->(b)",
        "MATCH (a:X) CREATE (a)-[:R {w: a.k}]->(:Y)",
        "UNWIND [1, 2] AS x MATCH (a:X), (b:X) CREATE (a)-[:R {w: x + a.k}]->(b)",
        "MATCH (a:X), (b:X) SET a.z = 1 WITH a, b CREATE (a)-[:R {w: a.k}]->(b)",
        "CREATE (:A {id: 'a'})-[:R {at: datetime()}]->(:B {id: 'b'})",
    ],
)
def test_a_relationship_property_computed_from_the_row_is_written(query):
    assert tr(query).sql


def test_a_computed_property_is_read_through_a_with_column_of_its_own():
    r = tr("MATCH (a:X), (b:X) CREATE (a)-[:R {w: a.k + b.k}]->(b)")
    text = "\n".join(r.sql)
    assert "ivg_rp1_w" in text  # the WITH column the writer reads the value from
    assert "Stage1" in text


def test_a_constant_computed_property_is_worked_out_and_stored_with_the_edge():
    r = tr("CREATE (:A {id: 'a'})-[:R {w: 1 + 2}]->(:B {id: 'b'})")
    assert any('"w": "3"' in str(p) for p in r.parameters), r.parameters


def test_a_property_read_from_a_node_the_same_clause_creates_is_refused_not_dropped():
    from iris_vector_graph.errors import GraphWriteError

    with pytest.raises(GraphWriteError, match="computed from variables the same clause creates"):
        tr("CREATE (x:L {id: 'a', k: 1})-[:T {w: x.k}]->(y:L {id: 'b'})")


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (a:X), (b:X) CREATE (a)-[:R {w: a.k + b.k, n: 3}]->(b)",
        "MATCH (a:X), (b:X) WITH a, b, a.k AS w CREATE (a)-[:R {w: w, n: 3}]->(b)",
        "MATCH (a:X), (b:X) MERGE (a)-[:R {w: a.k, n: 3}]->(b)",
        "CREATE (:A {id: 'a'})-[:R {n: 3, at: datetime()}]->(:B {id: 'b'})",
    ],
)
def test_a_constant_property_beside_a_computed_one_is_kept(query):
    # the constants were dropped whenever one property was read from a stage column
    r = tr(query)
    flat = [p for ps in r.parameters for p in ps]
    assert '"n": ' in flat and '"3"' in flat, r.parameters


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n:L) MATCH (c:L) SET c.v = [(n)-[x:T]->() | x.w]",
        "MATCH (n:L) WITH n MATCH (c:L) SET c.v = size([(n)-[x:T]->() | x.w])",
        "MATCH (c:L) SET c.v = [(c)-[x:T]->() | x.w]",
    ],
)
def test_a_question_mark_inside_a_sql_string_is_not_a_parameter_of_a_set_value(query):
    # the value's SQL holds a regex literal ('-?(0|[1-9]...'): its `?` is text, and the guard counted it as a marker
    assert tr(query).sql


# --- 10 (v). a write to a name nothing bound is an error ---------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n:X) SET other.k = 1",
        "MATCH (n:X) WITH n SET other.k = 1",
        "MATCH (n:X) SET n.a = 1 SET other.k = 1",
        "MATCH (n:X) SET other += {k: 1}",
        "MATCH (n:X) SET other:L",
        "MATCH (n:X) REMOVE other.k",
        "MATCH (n:X) REMOVE other:L",
        "MATCH (n:X) WITH n.k AS k SET n.v = k",  # a name the WITH dropped
    ],
)
def test_a_write_to_an_undefined_name_is_an_error(query):
    with pytest.raises(SyntaxError, match="Undefined variable"):
        tr(query)


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n:X) SET n.k = 1",
        "CREATE (n:X) SET n.k = 1",
        "MERGE (n:X {id: 1}) SET n.k = 1",
        "MATCH (n:X) WITH n SET n.k = 1 REMOVE n.j",
        "MATCH (a:X)-[r:T]->(b) SET r.k = 1 REMOVE r.j",
        "UNWIND [1] AS x MATCH (n:X) SET n.k = x",
        "MATCH p = (a:X)-[:T]->(b) SET a.k = 1",
        "MERGE (n:X {id: 1}) ON CREATE SET n.k = 1 ON MATCH SET n.k = 2",
    ],
)
def test_a_write_to_a_bound_name_is_unchanged(query):
    assert tr(query).sql


# --- 9. a comprehension's own variable shadows an outer name, and gives it back --------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n:X) WITH n, 1 AS x RETURN [x IN [1, 2] | x + 1] AS l, x",
        "WITH 1 AS x RETURN [x IN [1, 2] WHERE x > 1] AS l, x",
        "WITH 1 AS x RETURN any(x IN [1, 2] WHERE x > 1) AS l, x",
        "WITH 1 AS x RETURN all(x IN [1, 2] WHERE x > 1) AS a, none(x IN [1] WHERE x > 1) AS b, x",
        "WITH 1 AS x RETURN reduce(s = 0, x IN [1, 2] | s + x) AS l, x",
        "WITH 1 AS x RETURN [x IN [1, 2] | x] AS l, [x IN [3] | x * 2] AS m, x",
        "MATCH (n:X) WITH n.k AS x RETURN [x IN [10, 20] | x * 2] AS l, x",
    ],
)
def test_a_comprehension_variable_gives_the_outer_name_back(query):
    # the local variable was deleted when the comprehension ended, so a name of the same spelling after it was undefined
    assert tr(query).sql


def test_a_comprehension_variable_is_not_an_outer_name():
    with pytest.raises(SyntaxError, match="Undefined variable"):
        tr("MATCH (n:X) RETURN [y IN [1, 2] | y] AS l, y")


# --- 9. a variable-length path the engine walks, after a clause that makes rows -----------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "UNWIND [1] AS x OPTIONAL MATCH (n)-[:T*1..2]->(m) RETURN m",
        "WITH 1 AS x OPTIONAL MATCH (n)-[:T*1..2]->(m) RETURN m",
        "UNWIND [1] AS x OPTIONAL MATCH p = (n)-[:T*1..2]->(m) RETURN length(p)",
    ],
)
def test_an_optional_variable_length_path_after_unwind_or_with_is_a_clean_refusal(query):
    # it was an AttributeError (an UNWIND first) or an IndexError (a WITH first); the walk would drop the rows before it
    with pytest.raises(SyntaxError, match="UnsupportedFeature: a variable-length path"):
        tr(query)


@pytest.mark.parametrize(
    "query",
    [
        "UNWIND [1] AS x MATCH (n)-[:T*1..2]->(m) RETURN m",
        "WITH 1 AS x MATCH (n)-[:T*1..2]->(m) RETURN m",
        "MATCH (a:X) OPTIONAL MATCH (a)-[:T*1..2]->(m) RETURN a, m",
    ],
)
def test_a_variable_length_path_that_translates_still_does(query):
    assert tr(query).sql


# --- 8. a SET value computed from what a WITH carried -------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (m:X) WITH m, 5 AS s SET m.v = s * 2",
        "MATCH (m:X) WITH m, 5 AS s SET m.v = [s, s + 1]",
        "MATCH (m:X) WITH m, 5 AS s SET m.v = s + m.k",
        "MATCH (m:X) WITH m, m.name AS nm SET m.v = toUpper(nm) + '!'",
        "MATCH (m:X) WITH m, m.k AS kk SET m.v = [kk, kk * 2, m.k]",
        "MATCH (m:X) WITH m, {a: 1, b: 2} AS mp SET m.v = mp.a + mp.b",
        "MATCH p = (m:X)-[:R]->(:Y) WITH m, p SET m.v = size(relationships(p))",
        "MATCH p = (m:X)-[:R]->(:Y) WITH m, p SET m.v = relationships(p)",
        "UNWIND $rows AS row MATCH (m:X {id: row.id}) WITH m, row SET m.q = row.t",
        "UNWIND $rows AS row MATCH (m:X {id: row.id}) WITH m, row SET m.n = row.n + 1",
        "WITH 5 AS s MATCH (c:X) SET c.v = s * 2",
        "WITH 5 AS s, [1, 2] AS l MATCH (c:X) SET c.v = s + size(l), c.w = l + [c.k]",
    ],
)
def test_a_set_value_computed_from_carried_names_reads_the_stage_per_row(query):
    # the value is read per row through the capture, from the stage's column and keyed by the node the stage carries
    text = one_sql(query, {"rows": [{"id": 1, "t": "a", "n": 2}]})
    assert "__capture_pairs__" in text, text
    assert "Stage1.node_id" not in text, text  # a carried node is the column `m`


def test_a_property_of_a_carried_map_is_not_read_as_a_stored_property():
    # `row.t` of an UNWIND's row was `SELECT val FROM rdf_props WHERE s = <node> AND key = 't'`
    text = one_sql("UNWIND $rows AS row MATCH (m:X {id: row.id}) WITH m, row SET m.q = row.t", {"rows": [{"id": 1}]})
    assert "\"key\" = 't'" not in text, text


# --- 7. a write after a WITH that carries a scalar or a relationship, behind a SET of the same rows -------------------------


@pytest.mark.parametrize(
    "query",
    [
        # the SET writes `title`; the MATCH after the WITH reads neither it nor the merge key; `row` is a carried scalar
        "UNWIND $rows AS row MERGE (m:M {id: row.id}) SET m.title = row.t "
        "WITH m, row OPTIONAL MATCH (m)-[old:G]->(:Genre) DELETE old",
        "UNWIND $rows AS row MERGE (m:M {id: row.id}) SET m.title = row.t "
        "WITH m, row MATCH (m)-[old:G]->(:Genre) DELETE old",
        # a carried relationship
        "MATCH (n)-[r:T]->(m) WHERE n.a IS NOT NULL AND n:L SET r.a = [1, 2] "
        "WITH r AS w MERGE (n:L) ON MATCH SET n.m = 1 RETURN id(w)",
        "MATCH (n:M {k: 1})-[r:T]->(m) SET n.k = 2 WITH n, r, 5 AS s MERGE (n)-[:U {s: s}]->(:X)",
        # a scalar a WITH computed
        "MATCH (n:M {k: 1}) SET n.k = 2 WITH n, 5 AS s MERGE (n)-[:U {s: s}]->(:X)",
    ],
)
def test_a_write_after_a_with_carrying_a_scalar_or_a_relationship_is_not_refused(query):
    tr(query, {"rows": [{"id": 1, "t": "a"}]})


@pytest.mark.parametrize(
    "query",
    [
        # the WITH reads a label the earlier write changed
        "MATCH (n:M) SET n:Z WITH n WHERE n:Z CREATE (n)-[:T]->(:X)",
        "MATCH (n:M) REMOVE n:M WITH n WHERE NOT n:M CREATE (n)-[:T]->(:X)",
        "MATCH (n:M {k: 1}) SET n:Z WITH n, labels(n) AS ls CREATE (n)-[:T]->(:X)",
    ],
)
def test_a_write_after_a_with_that_reads_a_changed_label_is_still_refused(query):
    with pytest.raises(SyntaxError, match="write after a WITH that reads a property or label"):
        tr(query)


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n:X {id: 'a'}) WITH n, true AS b SET n.v = b",
        "MATCH (n:X {id: 'a'}) WITH n, 1 = 1 AS b SET n.v = b",
        "MATCH (n:X {k: 1}) SET n.k = 2 WITH n, false AS b SET n.v = b",
    ],
)
def test_a_boolean_a_with_carried_is_stored_as_true_or_false(query):
    # the stage column holds 1 / 0: `SET n.v = b` stored the integer 1
    sql = one_sql(query)
    assert "THEN 'true'" in sql and "THEN 'false'" in sql, sql


def test_the_stage_parameter_count_ignores_a_question_mark_in_a_sql_string():
    # the stage of `WITH n, [(n)-[x:T]->() | x.w] AS ws` holds a regex literal with a `?`; counting it as a marker made
    # the pin give up and the write after it be refused
    tr("MATCH (n:M {k: 1}) SET n.k = 2 WITH n, [(n)-[x:T]->() | x.w] AS ws MERGE (n)-[:U]->(:X)")


def test_a_stage_value_is_a_json_leaf_in_the_qualifiers():
    # a text column (an ISO datetime, a word) was spliced in raw: `{"w": 2026-11-29T...}` is not JSON
    text = one_sql("MATCH (a:X), (b:X) CREATE (a)-[:R {at: datetime()}]->(b)")
    # a number is spelled as a number (CY_JSON_NUM, 4.8.0: a whole float keeps its `.0`), any other text is quoted
    assert "JSON_ARRAY(COALESCE(Graph_KG.CY_JSON_NUM(_ge.__dyn0), _ge.__dyn0))" in text


def test_a_dropped_name_is_undefined_not_a_stale_node():
    with pytest.raises((SyntaxError, CypherParseError), match="n"):
        tr("MATCH (n:X) WITH n.id AS i RETURN n")


# --- 10 (iii). a property map in an EXISTS pattern narrows the match ----------------------------------------------------


@pytest.mark.parametrize(
    "query, needle",
    [
        # a node's map, unnamed or named, in each EXISTS form
        ("MATCH (n:SC) WHERE EXISTS { (n)-[:T]->(:Y {k: 1}) } RETURN n.id", '."key" ='),
        ("MATCH (n:SC) WHERE EXISTS { (n)-[:T]->(y {k: 1}) } RETURN n.id", '."key" ='),
        ("MATCH (n:SC) WHERE EXISTS { (n)-[:T]->(y:Y {k: 1}) WHERE y:Y } RETURN n.id", '."key" ='),
        ("MATCH (n:SC) WHERE NOT EXISTS { (n)-[:T]->(:Y {k: $v}) } RETURN n.id", '."key" ='),
        ("MATCH (n:SC) WHERE EXISTS { (n)-[:T]->(:Y {id: 'a'}) } RETURN n.id", "'a'"),
        # the bound node's own map
        ("MATCH (n:SC) WHERE EXISTS { (n {k: 1})-[:T]->() } RETURN n.id", '."key" ='),
        # a relationship's map
        ("MATCH (n:SC) WHERE EXISTS { (n)-[r:T {w: 1}]->(:Y) } RETURN n.id", "qualifiers"),
        ("MATCH (n:SC) WHERE EXISTS { (n)-[:T {w: 1}]->() } RETURN n.id", "qualifiers"),
        ("MATCH (n:SC) WHERE EXISTS { (n)-[:T {w: 1}]->() WHERE n:SC } RETURN n.id", "qualifiers"),
        ("MATCH (n:SC) RETURN EXISTS { (n)-[:T]->(:Y {k: 1}) } AS e", '."key" ='),
    ],
)
def test_an_exists_pattern_applies_its_property_map(query, needle):
    sql = one_sql(query, {"v": 1})
    inside = sql.split("EXISTS (", 1)[1]  # the MATCH's own property joins sit outside the subquery
    assert needle in inside, sql
    arity_ok(query, {"v": 1})


# --- 10 (iv). SKIP and LIMIT inside an EXISTS subquery: a no-op, or a refusal ---------------------------------------


@pytest.mark.parametrize(
    "tail",
    ["SKIP 1", "SKIP 2", "LIMIT 0", "SKIP $s", "LIMIT $l", "SKIP 1 LIMIT 1", "LIMIT 1 + 0", "SKIP 0 + 1"],
)
def test_a_skip_or_limit_in_an_exists_that_could_change_the_answer_is_refused(tail):
    # read past and ignored, `EXISTS { MATCH (n)-->(m) RETURN m SKIP 2 }` was true for a node with one neighbour
    q = f"MATCH (n:SC) WHERE EXISTS {{ MATCH (n)-->(m) RETURN m {tail} }} RETURN n.id"
    with pytest.raises((SyntaxError, CypherParseError), match="SKIP or LIMIT"):
        tr(q, {"s": 1, "l": 1})


@pytest.mark.parametrize(
    "tail",
    ["", "SKIP 0", "LIMIT 1", "LIMIT 5", "ORDER BY m.k", "ORDER BY m.k DESC SKIP 0 LIMIT 3", "SKIP 0 LIMIT 1"],
)
def test_a_skip_or_limit_in_an_exists_that_cannot_change_the_answer_is_read_past(tail):
    q = f"MATCH (n:SC) WHERE EXISTS {{ MATCH (n)-->(m) RETURN m {tail} }} RETURN n.id"
    assert "EXISTS (SELECT 1" in one_sql(q)


# --- 10 (vi). rand() in a SKIP / LIMIT is read once per run, not once per parse ----------------------------------------


def test_rand_in_a_limit_is_drawn_again_for_each_translation():
    # the parsed query is cached, so a value folded into the tree would repeat; each run draws its own
    q = "MATCH (n:SC) RETURN n.id LIMIT toInteger(rand() * 1000)"
    drawn = {re.search(r"(?:TOP|FETCH FIRST) (\d+)", one_sql(q)).group(1) for _ in range(40)}
    assert len(drawn) > 1, drawn


def test_an_exists_unnamed_labelled_node_keeps_its_label_beside_a_where():
    # the WHERE form dropped the label of a node nobody named
    sql = one_sql("MATCH (n:SC) WHERE EXISTS { (n)-[:T]->(:Y) WHERE n:SC } RETURN n.id")
    assert sql.split("EXISTS (", 1)[1].count("rdf_labels") >= 1, sql
