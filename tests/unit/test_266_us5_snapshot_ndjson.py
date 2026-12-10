"""Spec 266 T062/T067, unit: what ``save_snapshot`` archives and what ``export_graph_ndjson`` /
``import_graph_ndjson`` do with a value's kind (contracts/python-api.md, "Exports and snapshots").

* A snapshot archives the two marker globals (and the temporal attributes' ``^IVG.EdgePropType``), so a restore puts
  them back; an archive without them (4.8.0's) restores none.
* The export asks ``Graph.KG.TypedAdmin`` for a node's and a relationship row's markers and wraps the marked values;
  the import unwraps them and reads a plain relationship string as 4.8.0 read the leaf. The fakes answer what
  IRIS would; the e2e file (test_266_us5_export_e2e) runs it live.
"""

from __future__ import annotations

import json
import math

from iris_vector_graph._engine.snapshot import SnapshotMixin, restorable_globals, snapshot_globals


def test_a_snapshot_archives_the_marker_globals():
    names = [g for g, _ in snapshot_globals("Graph_KG")]
    for g in ("IVG.PropType", "IVG.QualType", "IVG.EdgePropType"):
        assert g in names, g
        assert g in restorable_globals("Graph_KG")


class _Cursor:
    def __init__(self, engine):
        self.e = engine
        self.rows = []

    def execute(self, sql, params=None):
        self.e.sql.append(sql)
        if "FROM Graph_KG.nodes" in sql:
            self.rows = [(nid,) for nid in self.e.nodes]
        elif "FROM Graph_KG.rdf_edges" in sql:
            self.rows = list(self.e.edges)
        else:
            raise AssertionError(sql)

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class _Native:
    def __init__(self, engine):
        self.e = engine

    def classMethodValue(self, cls, method, *args):
        self.e.calls.append((cls, method, args))
        if method == "PropMarkers":
            return json.dumps(self.e.prop_markers.get(args[1], {}))
        if method == "QualMarkers":
            return json.dumps(self.e.qual_markers.get(args[1], {}))
        raise AssertionError(method)


class _Engine(SnapshotMixin):
    def __init__(self):
        self.sql, self.calls, self.created = [], [], []
        self.nodes = {"n1": {"s": "true", "i": 1, "m": {"$ivg_type": "integer", "value": "7"}}, "n2": {"x": 2}}
        self.prop_markers = {"n1": {"s": "S"}}
        self.edges = [("n1", "R", "n2", json.dumps({"s": "1", "f": "NAN", "n": 1}), 0),
                      ("n2", "R", "n1", json.dumps({"w": 2}), 0)]
        self.qual_markers = {"n1": {"s": "S", "f": "F"}}
        self.conn = self

    def cursor(self):
        return _Cursor(self)

    def _t(self, name):
        return f"Graph_KG.{name}"

    def _iris_obj(self):
        return _Native(self)

    def get_node(self, node_id):
        return {"id": node_id, "labels": ["L"], **self.nodes[node_id]}

    def create_node(self, node_id, labels=None, properties=None, graph=None):
        self.created.append(("node", node_id, properties))

    def create_edge(self, s, p, o, qualifiers=None, graph=None):
        self.created.append(("edge", s, qualifiers))

    _create_edge = create_edge  # the import's write of a NaN its export wrapped (R9: create_edge refuses one)


def test_the_export_wraps_marked_values_and_lookalike_maps(tmp_path):
    e = _Engine()
    path = tmp_path / "g.ndjson"
    assert e.export_graph_ndjson(str(path)) == {"nodes": 2, "edges": 2}
    lines = [json.loads(ln) for ln in path.read_text().splitlines()]
    assert lines[0]["properties"] == {"s": {"$ivg_type": "string", "value": "true"}, "i": 1,
                                      "m": {"$ivg_type": "map", "value": {"$ivg_type": "integer", "value": "7"}}}
    assert lines[1]["properties"] == {"x": 2}
    assert lines[2]["qualifiers"] == {"s": {"$ivg_type": "string", "value": "1"},
                                      "f": {"$ivg_type": "float", "value": "NaN"}, "n": 1}
    assert lines[3]["qualifiers"] == {"w": 2}


def test_an_edge_with_no_string_leaf_asks_for_no_marker(tmp_path):
    e = _Engine()
    e.export_graph_ndjson(str(tmp_path / "g.ndjson"))
    asked = [args[1] for _, m, args in e.calls if m == "QualMarkers"]
    assert asked == ["n1"]


def test_the_import_unwraps_and_reads_plain_relationship_strings_as_4_8_0_did(tmp_path):
    e = _Engine()
    path = tmp_path / "in.ndjson"
    path.write_text("\n".join(json.dumps(x) for x in (
        {"kind": "node", "id": "a", "labels": [], "properties": {"s": {"$ivg_type": "string", "value": "true"},
                                                                  "t": "true"}},
        {"kind": "edge", "source": "a", "predicate": "R", "target": "b",
         "qualifiers": {"s": {"$ivg_type": "string", "value": "1"}, "p": "1", "f": {"$ivg_type": "float",
                                                                                   "value": "NaN"}}},
    )) + "\n")
    e.import_graph_ndjson(str(path))
    (_, _, props), (_, _, quals) = e.created
    assert props == {"s": "true", "t": "true"}
    assert quals["s"] == "1" and quals["p"] == 1 and math.isnan(quals["f"])


def _strict(line):
    def refuse(c):
        raise ValueError(f"not JSON: {c}")

    return json.loads(line, parse_constant=refuse)


def test_a_list_holding_nan_exports_as_json_and_imports_back(tmp_path):
    """Census item 19: every exported line is JSON (no bare NaN), and the import gives back the list holding NaN and
    the infinities, and a relationship's top-level NaN, infinity and minus infinity."""
    e = _Engine()
    e.nodes = {"n1": {"l": [1.0, math.nan, math.inf, -math.inf], "m": {"a": [math.nan]}}, "n2": {"x": 2}}
    e.prop_markers = {"n1": {"l": "L", "m": "M"}}
    e.edges = [("n1", "R", "n2", json.dumps({"f": "NAN", "i": "INF", "j": "-INF"}), 0)]
    e.qual_markers = {"n1": {"f": "F", "i": "F", "j": "F"}}
    path = tmp_path / "g.ndjson"
    e.export_graph_ndjson(str(path))
    for line in path.read_text().splitlines():
        _strict(line)
    e.import_graph_ndjson(str(path))
    by = {(kind, sid): v for kind, sid, v in e.created}
    lst, m = by[("node", "n1")]["l"], by[("node", "n1")]["m"]
    assert lst[0] == 1.0 and math.isnan(lst[1]) and lst[2] == math.inf and lst[3] == -math.inf, lst
    assert list(m) == ["a"] and len(m["a"]) == 1 and math.isnan(m["a"][0]), m
    q = by[("edge", "n1")]
    assert math.isnan(q["f"]) and q["i"] == math.inf and q["j"] == -math.inf, q


class _SnapCursor:
    """``SELECT *`` of each table: rdf_props answers its rows as the 5.4.1 driver does (an IRIS number stored in the
    VARCHAR column comes back as text), with the column the archive asks for its stored kind (``CY_TYPED(val)``)."""

    PROPS = [("", "n1", "i", "1", "\x01N1"), ("", "n1", "f", ".95", "\x01N.95"), ("", "n1", "d", "1.5", "\x01D1.5"),
             ("", "n1", "s", "true", "true"), ("", "n1", "x", "\x01x", "\x01S\x01x"), ("", "n1", "z", "7", "7")]

    def __init__(self):
        self.sql, self.rows, self.description = [], [], []

    def execute(self, sql, params=None):
        self.sql.append(sql)
        if "FROM Graph_KG.rdf_props" in sql:
            self.description = [(c, None) for c in ("graph_id", "s", "key", "val", "ivg_val_kind")]
            self.rows = list(self.PROPS)
        else:
            self.description, self.rows = [("node_id", None)], []

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return None

    def close(self):
        pass


def test_a_snapshot_archives_a_property_value_by_its_stored_kind_whatever_the_driver_answers(tmp_path):
    """A number reads back from the archive as the number it is stored as (an integer, a float), whatever the
    driver made of it; text stays text, ``\\x01S`` unescaped."""
    import zipfile
    from unittest.mock import MagicMock, patch

    from iris_vector_graph import IRISGraphEngine

    conn, cur = MagicMock(), _SnapCursor()
    conn.cursor.return_value = cur
    eng = IRISGraphEngine(conn, embedding_dimension=4)
    with patch("iris_vector_graph.schema._call_classmethod", return_value="2026.3"):
        eng.save_snapshot(str(tmp_path / "s.zip"), layers=["sql"])
    (props_sql,) = [s for s in cur.sql if "FROM Graph_KG.rdf_props" in s]
    assert "CY_TYPED(val) AS ivg_val_kind" in props_sql
    with zipfile.ZipFile(tmp_path / "s.zip") as z:
        lines = [json.loads(ln) for ln in z.read("sql/Graph_KG_rdf_props.ndjson").decode().splitlines()]
    got = {ln["key"]: ln["val"] for ln in lines}
    assert [(type(got[k]), got[k]) for k in ("i", "f", "d", "s", "x", "z")] == [
        (int, 1), (float, 0.95), (float, 1.5), (str, "true"), (str, "\x01x"), (str, "7")]
    assert all("ivg_val_kind" not in ln for ln in lines)
