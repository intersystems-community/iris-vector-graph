"""Spec 266 T021, route N21: Graph.KG.FHIRGraph's property rows go through TypedStore.

FHIRGraph writes two kinds of node property: the 'id' row of every node it projects (EnsureNode), and the category /
meta_profile rows, whose value is a JSON list (SyncProps). Each reads back as the kind 4.8.0 reads from its bytes (an
id is text that spells no other kind; a JSON list is the list), so neither gets a marker. A row it inserts kills any
marker already at its key (contracts/storage.md, Lifecycle), so a stale "S" left by a row that went without its
trigger does not turn the category list into a string.

Runs in the FHIR namespace of tests/e2e/fhir_conftest.py.
"""

from __future__ import annotations

import pytest

from tests.e2e.fhir_conftest import GRAPH, FhirLoader
from tests.e2e.helpers import typed_markers as tm

pytestmark = [pytest.mark.e2e]


def _val(conn, s: str, key: str):
    cur = conn.cursor()
    try:
        cur.execute('SELECT val FROM Graph_KG.rdf_props WHERE graph_id = ? AND s = ? AND "key" = ?', [GRAPH, s, key])
        rows = cur.fetchall()
    finally:
        cur.close()
    return rows[0][0] if rows else None


@pytest.mark.xfail(strict=True, reason="T026: FHIRGraph's property writes kill markers through TypedStore")
def test_n21_fhir_projection_kills_stale_markers_at_the_keys_it_inserts(fhir_conn, fhir_engine):
    import iris

    native = iris.createIRIS(fhir_conn)
    ld = FhirLoader(fhir_conn)
    p, o = ld.id("tp"), ld.id("to")
    pkey, okey = f"Patient/{p}", f"Observation/{o}"
    stale = [(pkey, "id"), (okey, "id"), (okey, "category")]
    for s, key in stale:
        native.classMethodVoid("Graph.KG.TypedStore", "SetProp", GRAPH, s, key, "S")
        assert tm.prop_marker(native, GRAPH, s, key) == "S"
    ld.put({"resourceType": "Patient", "id": p})
    ld.put({
        "resourceType": "Observation", "id": o, "status": "final",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                  "code": "vital-signs"}]}],
        "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4"}]},
        "subject": {"reference": pkey},
    })
    try:
        fhir_engine.fhir_graph_register(denylist=[])
        assert fhir_engine.fhir_graph_rebuild(GRAPH).get("status") == "ok"
        assert _val(fhir_conn, pkey, "id") == pkey
        assert _val(fhir_conn, okey, "id") == okey
        assert (_val(fhir_conn, okey, "category") or "").startswith("["), "the projection wrote no category row"
        assert {(s, k): tm.prop_marker(native, GRAPH, s, k) for s, k in stale} == {sk: None for sk in stale}
    finally:
        ld.delete("Observation", o)
        ld.delete("Patient", p)
        for s, key in stale:
            native.classMethodVoid("Graph.KG.TypedStore", "KillProp", GRAPH, s, key)
