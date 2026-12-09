"""Spec 266 T037 (FR-002): the Python half of typed temporal edge attributes.

An NDJSON ``temporal_edge`` line's attributes reach ``bulk_create_edges_temporal`` as the values the line holds, so
``Graph.KG.TemporalIndex`` stores each with its kind; the class's own storage and readers are
tests/e2e/test_266_t037_temporal_attrs_e2e.py's.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.typed_kinds import _kind_of

ATTRS = {"b": True, "f": 1.0, "i": 1, "s": "1", "t": "true", "l": [1, 2.5], "m": {"a": [True]}, "n": None}


def _engine():
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchone.return_value = None
    cursor.fetchall.return_value = []
    return IRISGraphEngine(conn, embedding_dimension=4)


def _kinds(value):
    if isinstance(value, dict):
        return {k: _kinds(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_kinds(v) for v in value]
    return (_kind_of(value), value)


def test_an_ndjson_temporal_edge_line_passes_each_attribute_with_its_kind(tmp_path):
    engine = _engine()
    line = {"kind": "temporal_edge", "source": "a", "predicate": "R", "target": "b", "timestamp": 1234,
            "weight": 0.5, "attrs": ATTRS}
    path = tmp_path / "t.ndjson"
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    batches = []
    with patch.object(engine, "bulk_create_edges_temporal", side_effect=lambda batch, **kw: batches.append(batch)):
        assert engine.import_graph_ndjson(str(path), upsert_nodes=False)["temporal_edges"] == 1
    (batch,) = batches
    (item,) = batch
    assert _kinds(item["attrs"]) == _kinds(ATTRS)


def test_an_ndjson_temporal_edge_line_without_attributes_sends_none(tmp_path):
    engine = _engine()
    line = {"kind": "temporal_edge", "source": "a", "predicate": "R", "target": "b", "timestamp": 1234}
    path = tmp_path / "t.ndjson"
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    batches = []
    with patch.object(engine, "bulk_create_edges_temporal", side_effect=lambda batch, **kw: batches.append(batch)):
        engine.import_graph_ndjson(str(path), upsert_nodes=False)
    assert "attrs" not in batches[0][0]
