"""4.8.0: `MERGE (a)-[r:R]->(b) ON CREATE SET r.p = v` wrote the edges the MERGE matched as well (the UPDATE of rdf_edges ran
after the edge insert and found every edge of the pair), and `ON MATCH SET r += {...}` wrote the edge the MERGE had just
created. ON CREATE now reads the pairs the insert will create before the insert and limits its UPDATE to them; every ON
MATCH write of a relationship runs before the insert.

Nothing here runs SQL; the live counterpart, which reads the stored data back, is
tests/e2e/test_480_cs_merge_actions_e2e.py.
"""

from __future__ import annotations

import re

import pytest

from tests.unit.cm_support_480 import statements

MATCH = "MATCH (a:A {k: 1}), (b:B {k: 2}) MERGE (a)-[r:R]->(b) "


def _edge_insert(stmts):
    return next(i for i, s in enumerate(stmts) if "INSERT INTO Graph_KG.rdf_edges" in s)


def _updates(stmts):
    """The MERGE's writes of the relationship's properties (not the temporal-qualifier reset that opens the list)."""
    return [i for i, s in enumerate(stmts) if s.lstrip().startswith("UPDATE Graph_KG.rdf_edges") and "WHERE s IN (" in s]


@pytest.mark.parametrize(
    "action",
    ["ON CREATE SET r.p = 1", "ON CREATE SET r.p = 'a' + 'b'", "ON CREATE SET r += {p: 1}", "ON CREATE SET r.p = r.q"],
)
def test_on_create_reads_the_pairs_it_will_create_before_the_edge_insert(action):
    stmts = statements(MATCH + action)
    insert = _edge_insert(stmts)
    captures = [i for i, s in enumerate(stmts) if s.startswith("__capture_ids__")]
    assert len(captures) == 1 and captures[0] < insert
    assert "NOT EXISTS" in stmts[captures[0]]
    key = re.match(r"__capture_ids__ (\w+)", stmts[captures[0]]).group(1)
    updates = _updates(stmts)
    assert updates and all(u > insert for u in updates)
    assert all(f"__IDS_{key}__" in stmts[u] for u in updates), stmts


@pytest.mark.parametrize("action", ["ON MATCH SET r.p = 1", "ON MATCH SET r += {p: 1}", "ON MATCH SET r.p = r.p + 1"])
def test_on_match_writes_the_relationship_before_the_edge_insert(action):
    stmts = statements(MATCH + action)
    insert = _edge_insert(stmts)
    updates = _updates(stmts)
    assert updates and all(u < insert for u in updates), stmts
    assert not any(s.startswith("__capture_ids__") for s in stmts)


def test_both_actions_gate_only_the_on_create_write():
    stmts = statements(MATCH + "ON CREATE SET r.p = 'c' ON MATCH SET r.p = 'm'")
    insert = _edge_insert(stmts)
    before = [i for i in _updates(stmts) if i < insert]
    after = [i for i in _updates(stmts) if i > insert]
    assert len(before) == 1 and len(after) == 1
    assert "__IDS_" not in stmts[before[0]] and "__IDS_" in stmts[after[0]]
