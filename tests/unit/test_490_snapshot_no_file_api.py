"""Graph.KG.Snapshot offers no server-file or global-export method (4.9.0 security fix).

ReadFileChunk, WriteFileChunk, GetFileSize, FileExists and DeleteDir took any path on the IRIS host, and
ExportGlobals/ImportGlobals exported any global and ran $System.OBJ.Load over any directory. Nothing in IVG called
them, and a user holding only the graph_reader role (%Native_ClassExecution) could: read, write or delete any file the
IRIS process can reach, and load code. The class keeps only the two vector-global methods save_snapshot and
restore_snapshot use, which NodeRef limits to ^IVF, ^PLAID and ^VecIdx.
"""

from __future__ import annotations

import re
from pathlib import Path

CLS = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "Snapshot.cls"


def _methods() -> dict[str, str]:
    """Method name -> its declaration line."""
    out = {}
    for line in CLS.read_text().splitlines():
        m = re.match(r"\s*ClassMethod\s+(\w+)\s*\(", line)
        if m:
            out[m.group(1)] = line
    return out


def test_only_the_vector_global_methods_are_public():
    public = {n for n, decl in _methods().items() if "[ Private ]" not in decl}
    assert public == {"NodeValueJSON", "SetNodeJSON"}


def test_no_method_touches_the_server_filesystem_or_loads_code():
    src = CLS.read_text()
    for needle in ("%Stream.File", "%Library.File", "$System.OBJ.Load", "$System.OBJ.Export", "LinkToFile"):
        assert needle not in src, needle


def test_the_removed_names_are_gone():
    gone = {"ReadFileChunk", "WriteFileChunk", "GetFileSize", "FileExists", "DeleteDir", "ExportGlobals", "ImportGlobals"}
    assert gone.isdisjoint(_methods())


def test_node_ref_still_limits_the_globals():
    src = CLS.read_text()
    assert '$ListBuild("^IVF", "^PLAID", "^VecIdx")' in src
