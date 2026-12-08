"""Spec 266 T027 (US1): a Cypher write of a node string that 4.8.0 would read as another kind sets its marker.

On a typed namespace each write of a known value (a literal, a parameter, a FOREACH or UNWIND literal, a constant the
translator folds) to node property ``k`` is followed by one marking statement for the rows it wrote: an UPDATE of
``rdf_props`` whose SET stages the marker ``typed_kinds.node_marker`` names (``CY_STAGE_PROP_T``) and whose AFTER UPDATE
trigger moves it into place, for the rows of ``k`` that hold the bytes written. The writes themselves are 4.8.0's: their
UPDATE's trigger kills the old marker, so a value that needs none is left with none. The live answers are the T010
matrix's rows N16-N20 and tests/e2e/test_266_us1_quickstart_e2e.py.
"""

from __future__ import annotations

import pytest

from iris_vector_graph import typed_kinds
from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

MARK = 'Graph_KG.CY_STAGE_PROP_T(graph_id, s, "key", \'S\', val)'


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _stmts(cypher, params, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), params, engine=_Engine(typed))
    sql = r.sql if isinstance(r.sql, list) else [r.sql]
    return list(zip(sql, r.parameters))


def _marks(stmts):
    return [(i, s, p) for i, (s, p) in enumerate(stmts) if isinstance(s, str) and "CY_STAGE_PROP_T" in s]


def _last_write_of(stmts, key, stored):
    """The index of the last INSERT or UPDATE of rdf_props binding `key` and `stored`."""
    at = [
        i
        for i, (s, p) in enumerate(stmts)
        if isinstance(s, str) and "rdf_props" in s and "CY_STAGE_PROP_T" not in s
        and (s.lstrip().startswith(("INSERT", "UPDATE")) or " INSERT INTO " in s or " UPDATE " in s)
        and key in p and stored in p
    ]
    assert at, f"no write of {key!r} = {stored!r}"
    return at[-1]


@pytest.fixture(autouse=True)
def _reads_not_forced(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


#: the T010 matrix's Cypher node writers (tests/e2e/typed266_matrix.py N16-N20), each writing $v to n.p
WRITERS = {
    "N16 CREATE": "CREATE (:T266 {id: $id, p: $v})",
    "N17a SET n.p": "MATCH (n:T266 {id: $id}) SET n.p = $v",
    "N17b SET n += map": "MATCH (n:T266 {id: $id}) SET n += {p: $v}",
    "N17c SET n = map": "MATCH (n:T266 {id: $id}) SET n = {id: $id, p: $v}",
    "N18a MERGE ON CREATE": "MERGE (n:T266 {id: $id}) ON CREATE SET n.p = $v",
    "N18b MERGE ON MATCH": "MERGE (n:T266 {id: $id}) ON MATCH SET n.p = $v",
    "N19 FOREACH SET": "MATCH (n:T266 {id: $id}) FOREACH (x IN [1] | SET n.p = $v)",
}
MARKED = ["true", "false", "[1, 2]", '{"a": 1}', "\x00", "\x01x", "[]"]
UNMARKED = ["hello", "", "1", "True", True, False, [1, 2], {"a": 1}, 1, 0.5]


@pytest.mark.parametrize("value", MARKED, ids=repr)
@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_a_string_4_8_0_would_misread_is_marked_after_its_write(writer, value):
    stmts = _stmts(WRITERS[writer], {"id": "a", "v": value})
    marks = _marks(stmts)
    assert len(marks) == 1, [s for s, _ in stmts]
    i, sql, params = marks[0]
    assert sql.lstrip().upper().startswith(("UPDATE", "WITH")), sql
    assert MARK in sql and '%EXACT(val) = ?' in sql
    stored = typed_kinds.node_stored("string", value)
    assert params[-2:] == ["p", stored] or ("p" in params and stored in params), params
    assert i > _last_write_of(stmts, "p", stored), "the marking statement runs after the write"


@pytest.mark.parametrize("value", UNMARKED, ids=repr)
@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_a_value_whose_bytes_say_its_kind_gets_no_marking_statement(writer, value):
    assert typed_kinds.node_marker(typed_kinds._kind_of(value), value) is None
    assert _marks(_stmts(WRITERS[writer], {"id": "a", "v": value})) == []


@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_an_untyped_namespace_writes_as_4_8_0(writer):
    assert _marks(_stmts(WRITERS[writer], {"id": "a", "v": "true"}, typed=False)) == []


def test_typed_reads_alone_mark_nothing(monkeypatch):
    """TYPED_READS is the SC-005 gate's read switch: a namespace without the typed functions gets no typed write."""
    monkeypatch.setattr(translator, "TYPED_READS", True)
    assert _marks(_stmts(WRITERS["N16 CREATE"], {"id": "a", "v": "true"}, typed=False)) == []


@pytest.mark.parametrize(
    "cypher",
    [
        "CREATE (:T266 {id: 'a', p: 'true'})",
        "CREATE (:T266 {id: 'a', p: toString(true)})",
        "UNWIND ['true'] AS x CREATE (:T266 {id: 'a', p: x})",
        "MATCH (n:T266 {id: 'a'}) SET n.p = '[1, 2]'",
        "MATCH (m:T266) WITH m.id + 'x' AS i CREATE (:H {id: i, p: 'true'})",
        "MATCH (m:T266) CREATE (:H {p: 'true'})",
        "MERGE (n:T266 {id: 'a', p: 'true'})",
        "MATCH (m:T266 {id: 'a'}) MERGE (n:T266 {id: 'b'}) ON CREATE SET n.p = 'true'",
        "MATCH (m:T266 {id: 'a'}) MERGE (n:T266 {id: 'b'}) ON MATCH SET n.p = 'true'",
        "MATCH (n:T266 {id: 'a'}) MERGE (n)-[:R]->(m:Q {id: 'b'}) ON CREATE SET m.p = 'true'",
    ],
)
def test_a_literal_or_a_folded_constant_is_marked(cypher):
    assert len(_marks(_stmts(cypher, {}))) == 1


def test_a_literal_list_is_not_marked():
    assert _marks(_stmts("CREATE (:T266 {id: 'a', p: [1, 2]})", {})) == []


def test_the_marking_statement_stays_in_the_writes_graph():
    stmts = _stmts("USE GRAPH 'g1' " + WRITERS["N16 CREATE"], {"id": "a", "v": "true"})
    [(_, sql, _)] = _marks(stmts)
    assert "graph_id = 'g1'" in sql
    stmts = _stmts(WRITERS["N16 CREATE"], {"id": "a", "v": "true"})
    [(_, sql, _)] = _marks(stmts)
    assert "COALESCE(graph_id, '') = ''" in sql


def test_each_key_of_a_map_gets_its_own_marking():
    stmts = _stmts("MATCH (n:T266 {id: $id}) SET n += {p: $v, q: $w, r: $x}", {"id": "a", "v": "true", "w": "x", "x": "{}"})
    marks = _marks(stmts)
    assert len(marks) == 2
    assert {("p" in p, "q" in p, "r" in p) for _, _, p in marks} == {(True, False, False), (False, False, True)}


def test_the_unanchored_merge_write_marks_nothing():
    """`UNWIND ... MERGE (n {id: i}) ON CREATE SET n.p` writes through an INSERT with no test on the merged node
    (the findings file, outside spec 266): a marking statement over the same rows would mark every node's 'true'."""
    assert _marks(_stmts("UNWIND [1, 2] AS i MERGE (n:T266 {id: i}) ON CREATE SET n.p = 'true'", {})) == []
