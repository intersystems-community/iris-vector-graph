"""Spec 266 T045b: an undirected hop's typed DISTINCT keeps one row per openCypher value, as a directed one does.

`MATCH (a {node_id: $a})-[r:R]-(b) RETURN DISTINCT b.p` (and `r.p`) is read as two directed branches under UNION ALL
(build_undirected_split_sql), whose outer statement said `SELECT DISTINCT` over the row reader's marked text: 1 and
1.0 are two texts, so two rows, where the directed forms group by the DISTINCT key CY_SORT_T(x, 'd') and answer one
(t266-tests' tests/integration/test_266_us3_direction_symmetry.py). The outer statement groups by the same key.
"""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query

_QUOTED = re.compile(r"'(?:[^']|'')*'")


class _Engine:
    def __init__(self, typed):
        self._typed_storage = typed

    def get_table_mapping(self, label):
        return None


def _sql(cypher, typed=True, params=None):
    r = translator.translate_to_sql(parse_query(cypher), params or {"a": "hub"}, engine=_Engine(typed))
    sqls = [r.sql] if isinstance(r.sql, str) else list(r.sql)
    binds = r.parameters if r.parameters and isinstance(r.parameters[0], list) else [r.parameters or []]
    return sqls, binds


def _group_by(sql):
    """The outer statement's GROUP BY keys (after the UNION's closing `) _r`, or the whole statement)."""
    outer = sql.rsplit(") _r", 1)[-1]
    m = re.search(r"GROUP BY (.*?)(?:\nHAVING|\nORDER BY|$)", outer, re.S)
    return m.group(1) if m else None


ITEMS = ["b.p", "r.p", "b.p AS x, r.p", "b.node_id, b.p"]


@pytest.mark.parametrize("items", ITEMS)
def test_an_undirected_typed_distinct_groups_by_the_directed_forms_keys(items):
    und, und_binds = _sql(f"MATCH (a {{node_id: $a}})-[r:R]-(b) RETURN DISTINCT {items}")
    dirc, _ = _sql(f"MATCH (a {{node_id: $a}})-[r:R]->(b) RETURN DISTINCT {items}")
    assert ") _r" in und[-1], "the undirected hop is no longer split: this test reads nothing"
    assert not und[-1].lstrip().startswith("SELECT DISTINCT"), und[-1][:200]
    got, want = _group_by(und[-1]), _group_by(dirc[-1])
    assert want is not None and "CY_SORT_T" in want, dirc[-1]
    assert got is not None and got.count("CY_SORT_T") == want.count("CY_SORT_T"), (got, want)
    assert all(k.endswith(", 'd'))") for k in re.findall(r"%EXACT\(.*?'d'\)\)", got)), got
    assert [_QUOTED.sub("", s).count("?") for s in und] == [len(b) for b in und_binds]


@pytest.mark.parametrize("items", ITEMS)
def test_an_untyped_undirected_distinct_stays_select_distinct(items):
    und, _ = _sql(f"MATCH (a {{node_id: $a}})-[r:R]-(b) RETURN DISTINCT {items}", typed=False)
    assert und[-1].lstrip().startswith("SELECT DISTINCT") and _group_by(und[-1]) is None, und[-1][:300]


def test_an_undirected_distinct_of_a_node_stays_select_distinct():
    # a node is not a stored value: 4.8.0's SELECT DISTINCT, as the directed form keeps it
    und, _ = _sql("MATCH (a {node_id: $a})-[r:R]-(b) RETURN DISTINCT b")
    assert _group_by(und[-1]) is None


def test_an_undirected_aggregate_keeps_its_own_group_by():
    und, _ = _sql("MATCH (a {node_id: $a})-[r:R]-(b) RETURN b.p AS x, count(*) AS c")
    got = _group_by(und[-1])
    assert got is not None and "count" not in got.lower()
