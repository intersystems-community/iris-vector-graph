"""4.9.0 item 11, the source-side guards for tests/e2e/test_490_dup_triple_e2e.py.

The behaviour is proven against IRIS in that file. These catch, without IRIS, the two wirings whose loss is silent:

- %BuildIndices files rows through the functional index's SegmentInsert, not InsertIndex (measured on IRIS 2026.3:
  the inherited SegmentInsert calls InsertIndex, in a WorkQueue job). Without Graph.KG.AdjIndex's own SegmentInsert
  passing pRebuild, a namespace holding a row the INSERT path refuses gets a build that ends the job's segment at that
  row and still reports success.
- The delete and update callbacks pass the row's ID: without it Adjacency.RowRemove cannot tell the row being deleted
  from another row holding the same triple.
"""

from __future__ import annotations

import re
from pathlib import Path

KG = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG"


def _method(path: Path, name: str) -> str:
    src = path.read_text()
    m = re.search(rf"^ClassMethod {name}\((.*?)^\}}", src, re.S | re.M)
    assert m, f"{path.name} has no ClassMethod {name}"
    return m.group(0)


def test_the_rebuild_entry_puts_rows_without_refusing_any():
    body = _method(KG / "AdjIndex.cls", "SegmentInsert")
    assert "pIndexBuffer" in body.split("\n", 1)[0]
    assert re.search(r"RowPut\((\$Get\(pArg\(\d\)\), ){5}\$Get\(pArg\(6\)\), 1\)", body), body


def test_the_insert_entry_puts_rows_refusing_an_ekey_outside_multigraph_mode():
    body = _method(KG / "AdjIndex.cls", "InsertIndex")
    assert re.search(r"RowPut\((\$Get\(pArg\(\d\)\), ){5}\$Get\(pArg\(6\)\)\)", body), body
    put = _method(KG / "Adjacency.cls", "RowPut")
    assert "Do:'pRebuild ..RefuseEkey(" in put
    assert "..EkeyRefusal(" in _method(KG / "Adjacency.cls", "RefuseEkey")
    assert "ekey_outside_multigraph" in _method(KG / "Adjacency.cls", "EkeyRefusal")
    # the row trigger (tests/e2e/test_490_ekey_trigger_e2e.py) refuses with the same text
    assert "..EkeyRefusal(" in _method(KG / "Adjacency.cls", "RowRefused")


def test_the_delete_and_update_callbacks_pass_the_rows_id():
    assert _method(KG / "AdjIndex.cls", "DeleteIndex").rstrip("}\n").rstrip().endswith("pID)")
    assert "$Get(pArg(12)), pID)" in _method(KG / "AdjIndex.cls", "UpdateIndex")
    remove = _method(KG / "Adjacency.cls", "RowRemove")
    assert "..OtherRow(tG, pSrc, pPred, pDst, pId)" in remove
