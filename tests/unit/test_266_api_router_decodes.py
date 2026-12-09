"""Spec 266: api.main's POST /api/cypher answers the rows execute_cypher would, decoded by `_finish_sql_result`.

The router runs the translated SQL on its own cursor. On a typed namespace `RETURN n.p` reads CY_TYPED_ID's marked
text (an "S" string, an "N" integer), which only the result decoding reads as the value written; the raw rows
answered '\\x01Strue' for the string 'true'. The live answer is the T010 matrix's `rest` reader.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.dependencies import get_db_connection, get_engine_optional
from api.routers.cypher import router


def _client(description, rows, typed):
    conn = MagicMock()
    cursor = conn.cursor.return_value
    cursor.description = description
    cursor.fetchall.return_value = rows
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db_connection] = lambda: conn
    app.dependency_overrides[get_engine_optional] = lambda: SimpleNamespace(
        _fetch_first_unsafe=True, _typed_storage=typed, get_table_mapping=lambda label: None
    )
    return TestClient(app, raise_server_exceptions=False)


def test_the_router_answers_each_value_as_the_kind_its_mark_says():
    client = _client([("n_node_id",), ("n_p",)], [("a", "\x01Strue"), ("b", "\x01N1"), ("c", "true"), ("d", "\x01D0.5")],
                     typed=True)
    resp = client.post("/api/cypher", json={"query": "MATCH (n) WHERE n.node_id IN $ids RETURN n.node_id, n.p",
                                            "parameters": {"ids": ["a"]}})
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == [["a", "true"], ["b", 1], ["c", True], ["d", 0.5]]
    assert resp.json()["columns"] == ["n.node_id", "n.p"]


def test_a_with_columns_marked_string_is_that_string():
    client = _client([("x",)], [("\x01Strue",)], typed=True)
    resp = client.post("/api/cypher", json={"query": "MATCH (n) WITH n.p AS x RETURN x"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == [["true"]]


def test_an_untyped_namespace_answers_no_raw_mark_either():
    # CY_TYPED marks a stored $DOUBLE "D", an integer "N" and text that starts with $Char(1) "S" in every namespace
    client = _client([("n_node_id",), ("n_p",)], [("a", "\x01D0.5"), ("b", "\x01N7"), ("c", "\x01S\x01x"), ("d", "s")],
                     typed=False)
    resp = client.post("/api/cypher", json={"query": "MATCH (n) WHERE n.node_id IN $ids RETURN n.node_id, n.p",
                                            "parameters": {"ids": ["a"]}})
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == [["a", 0.5], ["b", 7], ["c", "\x01x"], ["d", "s"]]
