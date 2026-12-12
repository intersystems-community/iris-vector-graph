"""Graph.KG.Snapshot, deployed, answers none of the server-file and global-export helpers 4.8.0 had (4.9.0 fix).

Those methods took any path on the IRIS host and ran $System.OBJ.Load, and a graph_reader user could call them over
the Native API. After ``initialize_schema()`` the compiled class has only the vector-global methods, so each old name
raises; the vector-global read still answers. The probe file lives under a unique directory in the container's /tmp
and is never created by IVG.
"""

from __future__ import annotations

import uuid

import pytest

from iris_vector_graph.engine import IRISGraphEngine

SN = "Graph.KG.Snapshot"
REMOVED = {
    "ReadFileChunk": ("/tmp/ivg_snap_{u}/a.txt",),
    "WriteFileChunk": ("/tmp/ivg_snap_{u}/a.txt", "x"),
    "GetFileSize": ("/tmp/ivg_snap_{u}/a.txt",),
    "FileExists": ("/tmp/ivg_snap_{u}/a.txt",),
    "DeleteDir": ("/tmp/ivg_snap_{u}/",),
    "ExportGlobals": ("/tmp/ivg_snap_{u}/", "[]"),
    "ImportGlobals": ("/tmp/ivg_snap_{u}/",),
}


@pytest.fixture
def native(iris_connection):
    eng = IRISGraphEngine(iris_connection, embedding_dimension=768)
    eng.initialize_schema()
    return eng._store._iris_obj()


@pytest.mark.parametrize("method", sorted(REMOVED))
def test_a_removed_helper_is_not_callable(native, method):
    u = uuid.uuid4().hex[:8]
    args = tuple(a.format(u=u) for a in REMOVED[method])
    with pytest.raises(Exception, match=r"(?i)method does not exist|METHOD DOES NOT EXIST"):
        native.classMethodValue(SN, method, *args)


def test_the_vector_global_read_still_answers(native):
    # a node with no value answers "" (save_snapshot's NodeValueJSON), not an error
    assert native.classMethodValue(SN, "NodeValueJSON", "^VecIdx", '["ivg-no-such-index-' + uuid.uuid4().hex + '"]') in ("", None)


def test_the_vector_global_read_refuses_another_global(native):
    with pytest.raises(Exception, match="not a vector-index global"):
        native.classMethodValue(SN, "NodeValueJSON", "^IVG.Ledger", '["x"]')
