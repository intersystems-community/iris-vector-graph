"""4.8.0: every right-hand side of one SET clause reads the graph as it was before the clause (openCypher's SET is one
update of the graph the clause received; Green et al., "Updating graph databases with Cypher", PVLDB 2019). The
translator wrote the items one after another, each reading what the items before it had left, so `SET n.a = n.b, n.b =
n.a` stored b's value in both.

Nothing here runs SQL; the live counterpart, which reads the stored data back, is
tests/e2e/test_480_cs_set_snapshot_e2e.py.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from iris_vector_graph.cypher import ast
from iris_vector_graph.cypher.parser import parse_query
from iris_vector_graph.cypher.translator import _snapshot_set_items
from tests.unit.cm_support_480 import statements

CTX = SimpleNamespace(input_params={}, foreach_literals={}, variable_aliases={}, rel_variables=set())


def _items(set_text):
    q = parse_query(f"MATCH (n) SET {set_text}")
    return q.query_parts[0].clauses[-1].items


def _shape(items):
    out = []
    for it in items:
        e = it.expression
        target = f"{e.variable}.{e.property_name}" if isinstance(e, ast.PropertyReference) else e.name
        v = it.value
        value = f"{v.variable}.{v.property_name}" if isinstance(v, ast.PropertyReference) else type(v).__name__
        out.append((target, value))
    return out


@pytest.mark.parametrize(
    "text",
    [
        "n.a = n.b",  # one item
        "n.a = 1, n.b = 2",  # independent
        "n.a = $x, n.b = $y",
    ],
)
def test_a_clause_no_item_of_which_reads_what_an_earlier_one_writes_is_unchanged(text):
    items = _items(text)
    assert _snapshot_set_items(items, CTX) == list(items)


def test_a_swap_is_read_into_working_properties_first_and_removed_last():
    shape = _shape(_snapshot_set_items(_items("n.a = n.b, n.b = n.a"), CTX))
    # item 0 writes n, so item 1 reads what it wrote; item 0 reads nothing an earlier item wrote
    assert shape == [
        ("n.__ivg_set_0", "n.a"),
        ("n.a", "n.b"),
        ("n.b", "n.__ivg_set_0"),
        ("n.__ivg_set_0", "n.__ivg_set_null"),
    ]


def test_a_map_known_before_the_query_is_written_key_by_key():
    shape = _shape(_snapshot_set_items(_items("n += {a: 10, b: n.a}"), CTX))
    assert shape == [
        ("n.__ivg_set_0", "n.a"),
        ("n.a", "Literal"),
        ("n.b", "n.__ivg_set_0"),
        ("n.__ivg_set_0", "n.__ivg_set_null"),
    ]


def test_each_hazard_item_has_its_own_working_property():
    items = _snapshot_set_items(_items("n.a = n.b, n.b = n.c, n.c = n.a"), CTX)
    shape = _shape(items)
    snaps = [t for t, _ in shape[:2]]
    assert snaps == ["n.__ivg_set_0", "n.__ivg_set_1"]
    assert shape.count(("n.__ivg_set_null", "n.__ivg_set_null")) == 0
    assert [t for t, v in shape if v == "n.__ivg_set_null"] == snaps


def test_working_property_goes_on_the_target_of_its_item():
    q = parse_query("MATCH (n), (m) SET n.a = m.a, m.a = n.a")
    items = _snapshot_set_items(q.query_parts[0].clauses[-1].items, CTX)
    assert _shape(items)[0] == ("m.__ivg_set_0", "n.a")


def test_the_parse_tree_is_not_changed():
    q = parse_query("MATCH (n) SET n.a = n.b, n.b = n.a")
    before = repr(q)
    _snapshot_set_items(q.query_parts[0].clauses[-1].items, CTX)
    assert repr(q) == before


def test_the_translation_reads_a_swap_before_it_writes_either_property():
    stmts = statements("MATCH (n:L) SET n.a = n.b, n.b = n.a")
    first_write_of_a = next(i for i, s in enumerate(stmts) if "'a'" in s or "_upd.\"key\" = 'b'" in s)
    snapshot = next(i for i, s in enumerate(stmts) if "_upd.\"key\" = 'a'" in s)
    assert snapshot <= first_write_of_a
