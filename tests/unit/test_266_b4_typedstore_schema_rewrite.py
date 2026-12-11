"""B4: TypedStore's load-floor SQL and its UPDATE check name the namespace's own IVG Schema tables.

``class_deploy.rewrite_sources`` moves every ``Graph_KG`` token of a class source (embedded SQL and string literals
alike) to the namespace's IVG Schema before the class compiles (spec 262 R1), as for Adjacency's and EdgeScan's
embedded SQL. So in a RAG namespace the row probes, the floor's MAX(%ID), the scan and StoreTable (which names the
table RequireWrite checks for UPDATE) all read RAG.rdf_props and RAG.rdf_edges. The e2e file
(tests/e2e/test_266_bulk_loader_sql_only_e2e.py) runs in a Graph_KG and a RAG namespace.
"""

import re
from pathlib import Path

from iris_vector_graph._engine.class_deploy import rewrite_sources

SRC = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "TypedStore.cls"
TABLE = re.compile(r"\b(\w+)\.rdf_(props|edges)\b")


def _method(text: str, name: str) -> str:
    start = text.index(f"ClassMethod {name}(")
    return text[start:text.index("\n}\n", start)]


def test_every_table_typedstore_names_moves_to_the_namespaces_schema():
    text = SRC.read_text(encoding="utf-8")
    (out,) = rewrite_sources({"Graph.KG.TypedStore.cls": text}, "RAG").values()
    for name in ("KillPropKeys", "KillQualKeys", "StoreTable", "RecordFloor", "ScanNew"):
        schemas = {m.group(1) for m in TABLE.finditer(_method(out, name))}
        assert schemas == {"RAG"}, (name, schemas)
    assert "Graph_KG" not in out


def test_set_markers_checks_update_on_the_table_store_table_names():
    body = _method(SRC.read_text(encoding="utf-8"), "SetMarkers")
    assert "Set tTable = ..StoreTable(pStore)" in body
    assert 'RequireWrite(tTable, "u")' in body
