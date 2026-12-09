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
