"""Spec 266 T035 (US2): a typed namespace's Cypher relationship writes store native JSON leaves and the row's marker.

A CREATE or MERGE with properties known at translation time stores each leaf as `typed_kinds.rel_write` does (an
integer a JSON integer, a float a JSON number with its point, a boolean, list or map its JSON, NaN and the infinities
the strings "NAN", "INF", "-INF") and, when a leaf needs one, sets the row's marker through CY_SET_QUAL_T in the same
transaction, on the rows the statement wrote. An untyped namespace writes as 4.8.0 does (a number as its text).
"""

from __future__ import annotations

import json
import math

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query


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


def _dml(cypher, params, typed=True):
    r = translator.translate_to_sql(parse_query(cypher), params, engine=_Engine(typed))
    sqls = r.sql if isinstance(r.sql, list) else [r.sql]
    binds = r.parameters if isinstance(r.sql, list) else [r.parameters]
    return list(zip(sqls, binds))


CREATES = {
    "E9": "CREATE (:T266 {id: $a})-[:T266R {p: $v}]->(:T266 {id: $b})",
    "E10": "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) CREATE (x)-[:T266R {p: $v}]->(y)",
    "E10m": "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) MERGE (x)-[:T266R {p: $v}]->(y)",
    "E11": "WITH $v AS w MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) CREATE (x)-[:T266R {p: w}]->(y)",
}

#: value -> (the stored leaf, the row marker's override or None)
LEAVES = [
    (0.95, 0.95, None), (1.0, 1.0, None), (7, 7, None), (True, True, None), ([1, 2], [1, 2], None),
    ({"a": 1}, {"a": 1}, None), ("plain", "plain", None), ("0.95", "0.95", "S"), ("true", "true", "S"),
    ("[1, 2]", "[1, 2]", "S"), (math.nan, "NAN", "F"), (-math.inf, "-INF", "F"),
]


def _edge_insert(dml):
    found = [(s, p) for s, p in dml if "INSERT INTO Graph_KG.rdf_edges" in s]
    assert len(found) == 1, dml
    return found[0]


def _stored(dml):
    _sql, binds = _edge_insert(dml)
    texts = [b for b in binds if isinstance(b, str) and b.startswith('{"p"')]  # not a WITH's own bind of the map
    assert len(texts) == 1, binds
    return json.loads(texts[0])


def _marks(dml):
    return [(s, p) for s, p in dml if "CY_SET_QUAL_T(" in s]


@pytest.mark.parametrize("writer", sorted(CREATES))
@pytest.mark.parametrize("value, leaf, mark", LEAVES, ids=[repr(v) for v, _, _ in LEAVES])
def test_a_create_stores_the_native_leaf(writer, value, leaf, mark):
    got = _stored(_dml(CREATES[writer], {"a": "a", "b": "b", "v": value}))["p"]
    assert got == leaf and type(got) is type(leaf)


@pytest.mark.parametrize("writer", sorted(CREATES))
@pytest.mark.parametrize("value, leaf, mark", LEAVES, ids=[repr(v) for v, _, _ in LEAVES])
def test_a_create_marks_the_rows_it_wrote_when_a_leaf_needs_it(writer, value, leaf, mark):
    dml = _dml(CREATES[writer], {"a": "a", "b": "b", "v": value})
    marks = _marks(dml)
    if mark is None:
        assert marks == []
        return
    assert len(marks) == 1
    sql, binds = marks[0]
    assert dml.index(marks[0]) > dml.index(_edge_insert(dml)), "the marker follows the row it describes"
    assert json.dumps({"p": mark}) in binds
    assert "%EXACT(_gx.qualifiers) = ?" in sql and json.dumps(_stored(dml)) in binds


@pytest.mark.parametrize("writer", sorted(set(CREATES) - {"E11"}))
def test_an_untyped_namespace_writes_as_4_8_0(writer):
    dml = _dml(CREATES[writer], {"a": "a", "b": "b", "v": 0.95}, typed=False)
    assert _stored(dml) == {"p": "0.95"} and _marks(dml) == []


def test_an_untyped_create_from_a_with_name_reads_the_stage_column_as_4_8_0():
    dml = _dml(CREATES["E11"], {"a": "a", "b": "b", "v": 0.95}, typed=False)
    assert "__dyn0" in _edge_insert(dml)[0] and _marks(dml) == []


def test_a_typed_create_from_a_row_value_still_reads_the_stage_column():
    """A value read from the graph is one per row: not a constant, so the stage column is read as before."""
    dml = _dml("MATCH (z:T266Z) WITH z.k AS w MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) "
               "CREATE (x)-[:T266R {p: w}]->(y)", {"a": "a", "b": "b"})
    assert "__dyn0" in _edge_insert(dml)[0]


def test_a_nan_inside_a_list_is_refused_before_anything_is_written():
    from iris_vector_graph.errors import GraphWriteError

    with pytest.raises((GraphWriteError, ValueError), match="NaN"):
        _dml(CREATES["E10"], {"a": "a", "b": "b", "v": [1.0, math.nan]})


# ----------------------------------------------------------------------------------------- SET, MERGE ... SET, REMOVE

_MATCH_R = "MATCH (:T266 {id: $a})-[r:T266R]->(:T266 {id: $b}) "
_MERGE_R = "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) MERGE (x)-[r:T266R]->(y) "

#: writer -> (Cypher, whether the write replaces every property)
SETS = {
    "E13": (_MATCH_R + "SET r.p = $v", False),
    "E16a": (_MATCH_R + "SET r = {p: $v}", True),
    "E16b": (_MATCH_R + "SET r += {p: $v}", False),
    "E17a": (_MERGE_R + "ON CREATE SET r.p = $v", False),
    "E17b": (_MERGE_R + "ON MATCH SET r.p = $v", False),
    "E18": (_MERGE_R + "ON MATCH SET r += {p: $v}", False),
}

#: repr(value) -> (CY_QSET_T's text and kind); keyed by repr, as 1.0 == 1 == True
QSET_ARGS = {
    "0.95": ("0.95", "float"), "1.0": ("1.0", "float"), "7": ("7", "integer"), "True": ("true", "boolean"),
    "'plain'": ("plain", "string"), "'0.95'": ("0.95", "string"), "'true'": ("true", "string"),
    "'[1, 2]'": ("[1, 2]", "string"), "-inf": ("-inf", "float"),
}
SET_LEAVES = [(v, m) for v, _, m in LEAVES if not isinstance(v, (dict, list)) and not (isinstance(v, float) and math.isnan(v))]
SET_LEAVES += [([1, 2], None), (math.nan, "F")]

_STAGE = ("Graph_KG.CY_STAGE_QUAL_T(Graph_KG.rdf_edges.graph_id, Graph_KG.rdf_edges.s, Graph_KG.rdf_edges.p, "
          "Graph_KG.rdf_edges.o_id, Graph_KG.rdf_edges.ekey, Graph_KG.CY_QMERGE_T(Graph_KG.rdf_edges.graph_id, "
          "Graph_KG.rdf_edges.s, Graph_KG.rdf_edges.p, Graph_KG.rdf_edges.o_id, Graph_KG.rdf_edges.ekey, ?, {rp}), ")


def _qual_updates(dml):
    """The UPDATEs that write the relationship's properties (not 4.7.0's adoption of a temporal row, which writes NULL)."""
    return [(s, p) for s, p in dml if s.lstrip().startswith(("UPDATE", "WITH")) and "UPDATE Graph_KG.rdf_edges" in s
            and "SET qualifiers = NULL" not in s]


def _contiguous(seq, sub):
    return any(seq[i:i + len(sub)] == sub for i in range(len(seq) - len(sub) + 1))


def _qset_args(value):
    if isinstance(value, float) and math.isnan(value):
        return "nan", "float"
    if isinstance(value, list):
        return json.dumps(value), "list"
    return QSET_ARGS[repr(value)]


@pytest.mark.parametrize("writer", sorted(SETS))
@pytest.mark.parametrize("value, mark", SET_LEAVES, ids=[repr(v) for v, _ in SET_LEAVES])
def test_a_set_writes_the_native_leaf_and_stages_the_merged_marker(writer, value, mark):
    """`SET r.p = $v` (and its map and MERGE forms) writes the leaf through CY_QSET_T, and stages the row's marker for
    the AFTER UPDATE trigger: the marker the row held, with leaf p's letter replaced (or removed for none)."""
    cypher, replace = SETS[writer]
    ups = _qual_updates(_dml(cypher, {"a": "a", "b": "b", "v": value}))
    assert len(ups) == 1, ups
    sql, binds = ups[0]
    assert _STAGE.format(rp=1 if replace else 0) + "Graph_KG.CY_QSET_T(" in sql, sql
    text, kind = _qset_args(value)
    assert _contiguous(binds, [json.dumps({"p": mark or ""}), "p", text, kind]), binds
    assert "IVGJSONSET" not in sql


@pytest.mark.parametrize("writer", sorted(SETS))
def test_an_untyped_set_writes_as_4_8_0(writer):
    for sql, _ in _qual_updates(_dml(SETS[writer][0], {"a": "a", "b": "b", "v": 0.95}, typed=False)):
        assert "CY_QSET_T" not in sql and "CY_STAGE_QUAL_T" not in sql and "IVGJSONSET" in sql


@pytest.mark.parametrize("writer", sorted(SETS))
def test_a_set_of_a_list_holding_nan_is_refused(writer):
    from iris_vector_graph.errors import GraphWriteError

    with pytest.raises((GraphWriteError, ValueError), match="NaN"):
        _dml(SETS[writer][0], {"a": "a", "b": "b", "v": [1.0, math.nan]})


def _one_update(cypher, params=None):
    ups = _qual_updates(_dml(cypher, {"a": "a", "b": "b", **(params or {})}))
    assert len(ups) == 1, ups
    return ups[0]


def test_a_set_of_null_removes_the_leaf_and_its_letter():
    sql, binds = _one_update(_MATCH_R + "SET r.p = $v", {"v": None})
    assert _STAGE.format(rp=0) + "Graph_KG.CypherFn_IVGJSONREMOVE(" in sql
    assert _contiguous(binds, [json.dumps({"p": ""}), "p"])


def test_remove_takes_the_leaf_and_its_letter_away():
    sql, binds = _one_update(_MATCH_R + "REMOVE r.p")
    assert _STAGE.format(rp=0) + "Graph_KG.CypherFn_IVGJSONREMOVE(" in sql
    assert _contiguous(binds, [json.dumps({"p": ""}), "p"])


def test_a_copy_of_a_leaf_copies_its_stored_json_and_its_letter():
    """E15 `SET r.p = r.q`: leaf q's stored JSON (CY_QCOPY_T, from the row before the write) and q's letter."""
    sql, binds = _one_update(_MATCH_R + "SET r.p = r.q")
    assert _STAGE.format(rp=0) + "Graph_KG.CY_QCOPY_T(" in sql
    assert "Graph_KG.rdf_edges.qualifiers, ?)" in sql
    assert _contiguous(binds, [json.dumps({"p": "=q"}), "p", "q"]), binds


@pytest.mark.parametrize("value, leaf, letter", [(1.5, 1.5, ""), ("0.95", "0.95", "S"), (math.nan, "NAN", "F"),
                                                  (7, 7, ""), (None, None, "")])
def test_head_of_a_known_list_is_written_as_the_known_element(value, leaf, letter):
    """E14 `SET r.p = head([$v])`: the element is known before the query runs, so it is written with its kind and
    letter as `SET r.p = $v` writes it (tests/unit/test_266_set_expression_sql.py has the values worked out per row)."""
    sql, binds = _one_update(_MATCH_R + "SET r.p = head([$v])", {"v": value})
    want_sql, want_binds = _one_update(_MATCH_R + "SET r.p = $v", {"v": value})
    assert (sql, binds) == (want_sql, want_binds)
    assert binds[0] == json.dumps({"p": letter}), binds


def test_a_map_set_stages_every_key_it_writes():
    sql, binds = _one_update(_MATCH_R + "SET r += {p: $v, q: null, w: '0.95'}", {"v": 1.5})
    assert sql.count("CY_STAGE_QUAL_T(") == 1
    assert binds[0] == json.dumps({"p": "", "q": "", "w": "S"}, sort_keys=True), binds
    sql, binds = _one_update(_MATCH_R + "SET r = {p: $v, q: null}", {"v": 1.5})
    assert _STAGE.format(rp=1) in sql and binds[0] == json.dumps({"p": ""}), binds


def test_a_relationship_set_from_a_node_replaces_the_marker():
    """MERGE ... ON MATCH SET r = n: the node's values as text, and no letter."""
    sql, binds = _one_update(_MERGE_R + "ON MATCH SET r = x")
    assert _STAGE.format(rp=1) in sql and binds[0] == json.dumps({}), binds


@pytest.mark.parametrize("cypher", [_MATCH_R + "SET r.p = 1.5", _MATCH_R + "REMOVE r.p", _MATCH_R + "SET r.p = r.q",
                                    _MATCH_R + "SET r += {p: 2}", _MERGE_R + "ON MATCH SET r.p = 2.5"])
def test_untyped_updates_carry_no_typed_function(cypher):
    for sql, _ in _qual_updates(_dml(cypher, {"a": "a", "b": "b"}, typed=False)):
        assert "_T(" not in sql, sql


@pytest.mark.parametrize("expr, text", [("0.0 / 0.0", "nan"), ("1.0 / 0.0", "inf"), ("-1.0 / 0.0", "-inf")])
def test_a_value_worked_out_before_the_query_runs_is_written_with_its_kind(expr, text):
    """`SET r.w = 0.0 / 0.0` is NaN, known before the query runs: written as the float it is, marked F."""
    sql, binds = _one_update(_MATCH_R + f"SET r.w = {expr}")
    assert _STAGE.format(rp=0) + "Graph_KG.CY_QSET_T(" in sql
    assert _contiguous(binds, [json.dumps({"w": "F"}), "w", text, "float"]), binds


def test_a_one_character_nul_string_is_copied_from_its_json():
    """IRIS binds '' and "\\x00" alike (SQL ''), so the string NUL is written from its JSON text (CY_QCOPY_T)."""
    sql, binds = _one_update(_MATCH_R + "SET r.p = $v", {"v": "\x00"})
    assert _STAGE.format(rp=0) + "Graph_KG.CY_QCOPY_T(" in sql
    assert _contiguous(binds, ["p", json.dumps({"v": "\x00"}), "v"]), binds
