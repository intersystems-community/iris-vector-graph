"""Spec 266 (census open item 6): a Cypher SET whose value is an expression over the row stores the value it computes,
with that value's kind, on a node and on a relationship.

``SET r.w = r.w + 1``, ``SET n.name = toString(n.flag)``, ``SET r.p = coalesce(r.missing, $v)`` are the usual shapes of
a SET from an expression, and their value is known only when the statement runs. Each case writes the row with literal
values, runs the SET, and reads the property back with ``RETURN``. The answer is openCypher's for the same statements
(Neo4j 5): integer arithmetic stays integer (``7 / 2`` is 3), a float stays a float (``1.0 + 1`` is 2.0), a comparison
is a boolean, and a string is a string whatever it spells (``toString(true)`` is the string 'true', not the boolean).

Constant expressions (``head([$v])``, ``0.0 / 0.0``) are the matrix's E14 writer; the row-dependent pass-through
``coalesce(x.missing, $v)`` over every value kind is its E14r and N17x writers (tests/e2e/typed266_matrix.py).

    IVG_NS_IVG470U2=IVG470U2 pytest tests/e2e/test_266_set_expression_e2e.py
"""

from __future__ import annotations

import math
import uuid

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_us2 as u2

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U2")]

INF = math.inf


@pytest.fixture(scope="module")
def eng():
    conn = u2.connect()
    yield u2.engine(conn)
    conn.close()


def run(eng, query, params=None):
    result = eng.execute_cypher(query, params or {}, raise_on_error=True)
    return [list(r) for r in result["rows"]]


def same(got, want) -> bool:
    """openCypher equality of one answer, the kind included: 1 is not 1.0, 'true' is not true, NaN is NaN."""
    if isinstance(want, float):
        return type(got) is float and (got == want or (math.isnan(got) and math.isnan(want))) and (
            math.copysign(1.0, got) == math.copysign(1.0, want))
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))
    if isinstance(want, dict):
        return isinstance(got, dict) and got.keys() == want.keys() and all(same(got[k], want[k]) for k in want)
    return type(got) is type(want) and got == want


def _label():
    return "T266SX" + uuid.uuid4().hex[:8]


#: The row every relationship case starts from, and the one every node case starts from.
REL_ROW = "{w: 7, f: 1.0, s: '7', t: 'TRUE', b: true}"
NODE_ROW = "{w: 7, f: 1.0, s: '7', t: 'TRUE', b: true}"

#: (id, SET, the key it writes, openCypher's answer) for a relationship; each reads only the key it writes, the
#: relationship SET IVG supports from an expression.
REL_CASES = [
    ("int_plus", "SET r.w = r.w + 1", "w", 8),
    ("int_times", "SET r.w = r.w * 3", "w", 21),
    ("int_div", "SET r.w = r.w / 2", "w", 3),
    ("int_neg", "SET r.w = -r.w", "w", -7),
    ("int_times_float", "SET r.w = r.w * 1.0", "w", 7.0),
    ("float_plus", "SET r.f = r.f + 1", "f", 2.0),
    ("float_div_zero", "SET r.f = r.f / 0.0", "f", INF),
    ("compare", "SET r.w = r.w > 1", "w", True),
    ("to_string_int", "SET r.w = toString(r.w)", "w", "7"),
    ("string_plus", "SET r.s = r.s + 'x'", "s", "7x"),
    ("string_plus_empty", "SET r.s = r.s + ''", "s", "7"),
    ("to_lower_spells_bool", "SET r.t = toLower(r.t)", "t", "true"),
    ("to_string_bool", "SET r.b = toString(r.b)", "b", "true"),
    ("not_bool", "SET r.b = NOT r.b", "b", False),
    ("coalesce_own", "SET r.w = coalesce(r.w, 0)", "w", 7),
]

#: The same for a node, plus a value read from another property (a node SET may read any of its properties).
NODE_CASES = REL_CASES + [
    ("other_to_string_bool", "SET n.p = toString(n.b)", "p", "true"),
    ("other_brackets", "SET n.p = '[' + toString(n.w) + ']'", "p", "[7]"),
    ("other_compare", "SET n.p = n.w > 1", "p", True),
    ("other_to_lower", "SET n.p = toLower(n.t)", "p", "true"),
    ("other_plus", "SET n.p = n.w + n.f", "p", 8.0),
    ("other_size", "SET n.p = size(n.s)", "p", 1),
]


@pytest.mark.parametrize("graph", ["", "g266sx"], ids=["default", "named"])
@pytest.mark.parametrize("cid, set_clause, key, want", REL_CASES, ids=[c[0] for c in REL_CASES])
def test_a_relationship_set_from_an_expression_stores_the_value_it_computes(eng, graph, cid, set_clause, key, want):
    lab = _label()
    use = f"USE GRAPH '{graph}' " if graph else ""
    ids = {"a": lab + "_a", "b": lab + "_b"}
    run(eng, f"{use}CREATE (:{lab} {{id: $a}})-[:{lab}R {REL_ROW}]->(:{lab} {{id: $b}})", ids)
    run(eng, f"{use}MATCH (:{lab} {{id: $a}})-[r:{lab}R]->() {set_clause}", ids)
    got = run(eng, f"{use}MATCH (:{lab} {{id: $a}})-[r:{lab}R]->() RETURN r.{key}", ids)
    assert len(got) == 1 and same(got[0][0], want), f"{set_clause}: r.{key} reads {got!r}, openCypher {want!r}"


@pytest.mark.parametrize("graph", ["", "g266sx"], ids=["default", "named"])
@pytest.mark.parametrize("cid, set_clause, key, want", NODE_CASES, ids=[c[0] for c in NODE_CASES])
def test_a_node_set_from_an_expression_stores_the_value_it_computes(eng, graph, cid, set_clause, key, want):
    lab = _label()
    use = f"USE GRAPH '{graph}' " if graph else ""
    node_set = set_clause.replace("r.", "n.")
    ids = {"a": lab + "_a"}
    run(eng, f"{use}CREATE (:{lab} {{id: $a, {NODE_ROW[1:-1]}}})", ids)
    run(eng, f"{use}MATCH (n:{lab} {{id: $a}}) {node_set}", ids)
    got = run(eng, f"{use}MATCH (n:{lab} {{id: $a}}) RETURN n.{key}", ids)
    assert len(got) == 1 and same(got[0][0], want), f"{node_set}: n.{key} reads {got!r}, openCypher {want!r}"


@pytest.mark.parametrize("cid, set_clause, key, want", NODE_CASES, ids=[c[0] for c in NODE_CASES])
def test_get_node_reads_what_the_node_set_stored(eng, cid, set_clause, key, want):
    """The Python API reads the stored value and its marker without the translator: the kind is in the store."""
    lab = _label()
    nid = lab + "_a"
    run(eng, f"CREATE (:{lab} {{id: $id, {NODE_ROW[1:-1]}}})", {"id": nid})
    run(eng, f"MATCH (n:{lab} {{id: $id}}) {set_clause.replace('r.', 'n.')}", {"id": nid})
    got = eng.get_node(nid)[key]
    assert same(got, want), f"{set_clause}: get_node reads {got!r}, openCypher {want!r}"
