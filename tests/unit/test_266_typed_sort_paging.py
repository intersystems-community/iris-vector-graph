"""Spec 266: a typed sort key survives the paging wrapper.

On an engine whose IRIS cannot run FETCH FIRST with a JOIN (`_fetch_first_unsafe`), a LIMIT or SKIP wraps the query in
`SELECT TOP n * FROM (...) __ob ORDER BY ...` (a SKIP: a ROW_NUMBER over `__q`), where only the inner SELECT's columns are in scope. A typed namespace
sorts a stored node value by CY_SORT_ID of its row (`pN.%ID`), which is projected into the inner SELECT as `__sortN`
like 4.8.0's `pN.val` key; spelled outside the wrapper it was SQLCODE -23 ("Label 'P2' is not listed"), measured on
IVG470U4 for `MATCH (n:L) RETURN n.node_id ORDER BY n.p LIMIT 100`, which the native executor answered before
T029 (c) sent it to SQL.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import translator
from iris_vector_graph.cypher.parser import parse_query


class _Engine:
    _typed_storage = True
    _fetch_first_unsafe = True

    def get_table_mapping(self, label):
        return None


@pytest.fixture(autouse=True)
def _reads_not_forced(monkeypatch):
    monkeypatch.setattr(translator, "TYPED_READS", False)


@pytest.mark.parametrize("cypher", [
    "MATCH (n:L) RETURN n.node_id ORDER BY n.p LIMIT 100",
    "MATCH (n:L) RETURN n.node_id ORDER BY n.p DESC SKIP 5",
    "MATCH (a:L)-[:R]->(b) RETURN a.node_id ORDER BY b.p LIMIT 10",
])
def test_a_typed_sort_key_is_projected_inside_the_paging_wrapper(cypher):
    r = translator.translate_to_sql(parse_query(cypher), {}, engine=_Engine())
    sql = r.sql if isinstance(r.sql, str) else r.sql[-1]
    inner, outer = sql.rsplit(") __ob " if ") __ob " in sql else ") __q", 1)
    assert "CY_SORT_ID(" in inner and "AS __sort0" in inner
    assert "CY_SORT_ID(" not in outer and "__sort0" in sql.replace(" AS __sort0", "")
