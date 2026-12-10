"""Spec 266 (census, node null row): ``SET n.p = $v`` with a null parameter removes the property.

openCypher removes a property set to null, literal or parameter (TCK Set1 [6]). The null parameter must reach the
statements as a DELETE of the key, never as a NULL bound into the UPDATE or the INSERT (which left an ``rdf_props``
row holding NULL). The answers and the database state are tests/e2e/test_266_set_null_e2e.py's.
"""

from __future__ import annotations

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


def _dml(cypher, params, typed):
    r = translator.translate_to_sql(parse_query(cypher), params, engine=_Engine(typed))
    sqls = r.sql if isinstance(r.sql, list) else [r.sql]
    binds = r.parameters if isinstance(r.sql, list) else [r.parameters]
    return [(s, list(b or [])) for s, b in zip(sqls, binds)]


SETS = [
    "MATCH (n:T266 {id: $a}) SET n.p = $v",
    "MATCH (n:T266 {id: $a}) FOREACH (x IN [1] | SET n.p = $v)",
    "MATCH (n:T266 {id: $a}) SET n.p = $v, n.q = 1",
]


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "untyped"])
@pytest.mark.parametrize("cypher", SETS)
def test_a_null_parameter_deletes_the_key_and_binds_no_null(cypher, typed):
    stmts = _dml(cypher, {"a": "a", "v": None}, typed)
    writes = [(s, b) for s, b in stmts if s.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))
              or " UPDATE " in s or " INSERT " in s or " DELETE " in s]
    deletes = [(s, b) for s, b in writes if "DELETE FROM" in s and "rdf_props" in s and "p" in b]
    assert deletes, writes
    for s, b in writes:
        if "DELETE FROM" not in s:
            assert None not in b, (s, b)


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "untyped"])
def test_a_parameter_that_is_not_null_is_written(typed):
    stmts = _dml("MATCH (n:T266 {id: $a}) SET n.p = $v", {"a": "a", "v": "x"}, typed)
    assert any("UPDATE" in s and "rdf_props" in s and "x" in b for s, b in stmts), stmts
    assert any("INSERT INTO" in s and "rdf_props" in s and "x" in b for s, b in stmts), stmts
