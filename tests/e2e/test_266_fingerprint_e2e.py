"""Spec 266 T009 (FR-026): 4.9.0 notices that a 4.8.0 setup put 4.8.0's classes back, and refuses a typed write until
its own setup runs again.

A 4.8.0 ``initialize_schema()`` reinstalls 4.8.0's classes whenever its fingerprint differs from the deployed one, and
leaves classes and globals it does not know (``Graph.KG.TypedStore``, ``^IVG.Typed``) in place. 4.9.0 records the
fingerprint it deployed in ``^IVG.Typed("fingerprint")`` and compares it with ``^IVG.Deploy("fingerprint")`` before a
typed write (contracts/storage.md "Error"; data-model.md "State"):

1. the namespace is built by the released 4.8.0 wheel (tests/e2e/helpers/legacy_480.py) and holds the fixture;
2. 4.9.0's ``initialize_schema()`` turns typed storage on and records its fingerprint;
3. the 4.8.0 wheel's ``initialize_schema()`` runs again and swaps the classes;
4. ``TypedStore.Deployed()`` answers 0 and ``CheckDeployed()`` raises ``ivg_typed_classes_not_deployed``; a 4.9.0 typed
   write, from Python or from Cypher, raises ``IVGSchemaError`` with that text and writes no marker;
5. 4.9.0's ``initialize_schema()`` redeploys: ``Deployed()`` answers 1, and ``SetProp`` (the marker primitive, which
   leaves the check to the writer calling it) sets its marker.

Until the typed classes land (T013, T014) the file is a strict xfail that only :class:`TypedStorageMissing` satisfies,
so a setup error still fails it. With t266-store's classes and setup step (checked against that tree), all six pass:
the engine refuses a typed write after the swap.

    IVG_NS_IVG470TFP=IVG470T2 pytest tests/e2e/test_266_fingerprint_e2e.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e.helpers import legacy_480

NS = os.environ.get("IVG_NS_IVG470TFP", "")
REPO = Path(__file__).resolve().parents[2]
TYPED_CLASS = REPO / "iris_src" / "src" / "Graph" / "KG" / "TypedStore.cls"
ERROR = "ivg_typed_classes_not_deployed"
#: The marker key of the default graph's subscript (data-model.md: NULL or '' is $Char(0)).
DEFAULT_GRAPH = "\x00"


class TypedStorageMissing(AssertionError):
    """The namespace has no typed storage state after a 4.9.0 setup: T013/T014 have not landed."""


class SwapNotRefused(AssertionError):
    """A typed write after a 4.8.0 redeploy was not refused."""


pytestmark = [
    pytest.mark.e2e,
    ns262.requires_container,
    scratch_vars.requires("IVG_NS_IVG470TFP"),
    pytest.mark.xfail(not TYPED_CLASS.is_file(), strict=True, raises=TypedStorageMissing,
                      reason="Graph.KG.TypedStore and the typed setup step are not in this checkout yet (T013, T014)"),
]


def _engine(conn):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=768, namespace=NS)


def _native(conn):
    import iris

    return iris.createIRIS(conn)


def _typed_state(conn) -> dict:
    nat = _native(conn)
    return {"on": nat.get("^IVG.Typed", "on"), "typed": nat.get("^IVG.Typed", "fingerprint"),
            "deployed": nat.get("^IVG.Deploy", "fingerprint")}


def _require_typed(conn) -> dict:
    state = _typed_state(conn)
    if str(state["on"]) != "1" or not state["typed"]:
        raise TypedStorageMissing(f"after 4.9.0's initialize_schema(): {state}")
    return state


@pytest.fixture(scope="module")
def swapped():
    """The namespace after steps 1-3, and the two fingerprints."""
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    ns262.recreate(NS)
    try:
        built = legacy_480.initialize_schema(NS)
        legacy_480.write_fixture(NS, prefix="t266fp", node_writers=("create_node",), edge_writers=("create_edge",),
                                 cases={"str_true": "true", "bool_true": True})
        conn = ns262.connect(NS)
        try:
            _engine(conn).initialize_schema()
            typed = _typed_state(conn)
            redeployed = legacy_480.initialize_schema(NS)
            yield conn, {"480": built["fingerprint"], "490": typed, "480_again": redeployed["fingerprint"]}
        finally:
            conn.close()
    finally:
        make_scratch_namespace.drop(NS)


def test_4_9_0_setup_turns_typed_storage_on_and_records_its_fingerprint(swapped):
    _conn, fps = swapped
    state = fps["490"]
    if str(state["on"]) != "1" or not state["typed"]:
        raise TypedStorageMissing(f"after 4.9.0's initialize_schema(): {state}")
    assert state["typed"] == state["deployed"]
    assert state["deployed"] != fps["480"], "4.9.0's setup left 4.8.0's classes deployed"


def test_the_4_8_0_setup_swaps_the_classes_and_leaves_typed_state(swapped):
    conn, fps = swapped
    state = _require_typed(conn)
    assert state["deployed"] == fps["480_again"] == fps["480"], "4.8.0's setup did not put its own classes back"
    assert state["typed"] == fps["490"]["typed"], "4.8.0's setup changed ^IVG.Typed"
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM %Dictionary.CompiledClass WHERE Name = 'Graph.KG.TypedStore'")
    assert cur.fetchone()[0] == 1, "4.8.0's setup removed Graph.KG.TypedStore"
    cur.close()


def test_the_4_8_0_setup_leaves_the_marker_triggers(swapped):
    # 4.8.0's setup may alter or recreate rdf_props / rdf_edges; the four DDL triggers must survive it
    from iris_vector_graph.schema import GraphSchema

    conn, _ = swapped
    _require_typed(conn)
    triggers = getattr(GraphSchema, "TYPED_TRIGGERS", None)
    if not triggers:
        raise TypedStorageMissing("GraphSchema.TYPED_TRIGGERS is not in this checkout (T014)")
    cur = conn.cursor()
    missing = []
    for name, parent, _ddl in triggers:
        cur.execute("SELECT COUNT(*) FROM %Dictionary.CompiledTrigger WHERE parent = ? AND SqlName = ?", [parent, name])
        if cur.fetchone()[0] != 1:
            missing.append(f"{parent}.{name}")
    cur.close()
    assert not missing, f"4.8.0's setup dropped {missing}"


def test_check_deployed_refuses_after_the_swap(swapped):
    conn, _ = swapped
    _require_typed(conn)
    nat = _native(conn)
    assert str(nat.classMethodValue("Graph.KG.TypedStore", "Deployed")) == "0"
    try:
        nat.classMethodVoid("Graph.KG.TypedStore", "CheckDeployed")
    except Exception as ex:  # the Native API raises the server's exception as RuntimeError
        assert ERROR in str(ex), str(ex)
        return
    raise SwapNotRefused("CheckDeployed() passed with 4.8.0's classes deployed")


def test_a_python_typed_write_raises_ivg_schema_error_after_the_swap(swapped):
    from iris_vector_graph import IVGSchemaError

    conn, _ = swapped
    _require_typed(conn)
    try:
        _engine(conn).create_node("t266fp_py", properties={"p": "true"})
    except IVGSchemaError as ex:
        assert ERROR in str(ex), str(ex)
    else:
        raise SwapNotRefused("create_node of the string 'true' ran with 4.8.0's classes deployed")
    assert not _native(conn).isDefined("^IVG.PropType", DEFAULT_GRAPH, "t266fp_py", "p")


def test_a_cypher_typed_write_raises_after_the_swap(swapped):
    from iris_vector_graph import IVGSchemaError

    conn, _ = swapped
    _require_typed(conn)
    try:  # the engine may refuse at connect (T012c) or at the write
        res = _engine(conn).execute_cypher("CREATE (:T266FP {id: 't266fp_cy', p: 'true'})")
    except IVGSchemaError as ex:
        assert ERROR in str(ex), str(ex)
        return
    if not res.error:
        raise SwapNotRefused("CREATE of the string 'true' ran with 4.8.0's classes deployed")
    assert ERROR in str(res.error), res.error


def test_4_9_0_setup_redeploys_and_the_typed_write_lands(swapped):
    # runs last in the file: it undoes the swap the tests above read
    conn, _ = swapped
    _require_typed(conn)
    _engine(conn).initialize_schema()
    state = _typed_state(conn)
    assert state["typed"] == state["deployed"]
    nat = _native(conn)
    assert str(nat.classMethodValue("Graph.KG.TypedStore", "Deployed")) == "1"
    nat.classMethodVoid("Graph.KG.TypedStore", "CheckDeployed")  # does not raise
    nat.classMethodValue("Graph.KG.TypedStore", "SetProp", "", "t266fp_swap", "p", "S")
    assert nat.get("^IVG.PropType", DEFAULT_GRAPH, "t266fp_swap", "p") == "S"
