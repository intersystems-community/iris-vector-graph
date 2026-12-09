"""Spec 266 SC-002 (T010): every FR-007 filter over every value kind, on nodes and relationships, default graph and a
named graph, returns openCypher's rows.

The cells, statements and expected rows are in tests/e2e/typed266_filters.py; the expected rows come from
tests/fixtures/cypher_compare.py (the TCK's comparison, ordering and equivalence rules), never from IVG. Each node
cell runs on the SQL path and on the native executor (the "native" surface), which must answer alike; a node float
the ledger stored (FloatText, marker F) is among the values.

The cells that fail on this branch before the typed filters land (T043) are listed in
tests/e2e/typed266_filter_known_failures.json and run as strict xfails that only ``WrongRows`` (other rows or another
order than openCypher's) or ``StatementFailed`` (the statement raised) satisfies; a listed cell that passes fails as
XPASS(strict): take it off the list (scripts/dev/gen_typed266_known_failures.py) in the change that fixed it.

    IVG_NS_IVG470TFM=IVG470T4 pytest tests/e2e/test_266_filter_matrix_e2e.py
    IVG_266_CALIBRATE=<file> ...   # also write every cell's outcome to <file> (JSON), for the generator
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_filters as fm
from tests.e2e import typed266_matrix as mx

NS = os.environ.get("IVG_NS_IVG470TFM", "")
KNOWN_PATH = Path(__file__).with_name("typed266_filter_known_failures.json")
KNOWN: Dict[str, str] = json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {}
RAISES = {"wrongrows": fm.WrongRows, "failed": fm.StatementFailed}
WHY = {
    "wrongrows": "spec 266 T043: the filter reads a stored value as another kind than openCypher's",
    "failed": "spec 266 T043: the statement fails on a stored value",
}

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TFM")]


class World:
    def __init__(self, engine, tag: str):
        self.engine = engine
        self.tag = tag
        #: {(store, graph): {entity id: value}}; a refused write is in `refused`, not here
        self.written: Dict[tuple, Dict[str, Any]] = {}
        self.case_of: Dict[str, str] = {}
        self.refused: Dict[str, str] = {}
        self.outcomes: Dict[str, list] = {}

    def write_all(self) -> None:
        e = self.engine
        for g in fm.GRAPHS:
            for store in ("node", "edge"):
                out = self.written.setdefault((store, g), {})
                for case_id in fm.WRITTEN_CASES:
                    value = fm.VALUE_OF[case_id]
                    eid = fm.entity(self.tag, store, g, case_id)
                    props = {} if value is None else {"p": value}
                    try:
                        if store == "node":
                            labels = [fm.LABEL, fm.native_label(self.tag, g)]
                            if not e.create_node(eid, labels=labels, properties=props, graph=g):
                                raise RuntimeError(f"create_node({eid!r}) answered False")
                        else:
                            b = eid[: -len("_a")] + "_b"
                            for nid in (eid, b):
                                if not e.create_node(nid, labels=[fm.LABEL], graph=g):
                                    raise RuntimeError(f"create_node({nid!r}) answered False")
                            if not e.create_edge(eid, fm.REL, b, qualifiers=props, graph=g):
                                raise RuntimeError(f"create_edge({eid!r}) answered False")
                    except (ValueError, TypeError) as ex:  # the writer refuses the value: SC-001 lists it
                        self.refused[f"{store}-{case_id}-{'named' if g else 'default'}"] = f"{ex}"[:200]
                        continue
                    out[eid] = value
                    self.case_of[eid] = case_id
            self._write_ledger_floats(g)

    def _write_ledger_floats(self, g) -> None:
        """Node floats as the typed ledger stores them: the FloatText, then the marker F (Graph.KG.TypedStore.SetProp,
        what Graph.KG.TypedLedgerApply sets beside it)."""
        e, out = self.engine, self.written[("node", g)]
        for case_id, value in fm.LEDGER_FLOATS:
            eid = fm.entity(self.tag, "node", g, case_id)
            labels = [fm.LABEL, fm.native_label(self.tag, g)]
            if not e.create_node(eid, labels=labels, properties={"p": fm.float_text(value)}, graph=g):
                raise RuntimeError(f"create_node({eid!r}) answered False")
            e._iris_obj().classMethodValue("Graph.KG.TypedStore", "SetProp", g or "", eid, "p", "F")
            got = e._iris_obj().classMethodValue("Graph.KG.TypedStore", "GetProp", g or "", eid, "p")
            assert got == "F", (eid, got)
            out[eid] = value
            self.case_of[eid] = case_id


@pytest.fixture(scope="module")
def world():
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    # native_route_ms=0: no adaptive routing, so a statement the native executor plans always runs there
    w = World(IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0, native_cypher=True),
              mx.run_id())
    # the SQL surface: the same namespace with the native executor off
    w.sql_engine = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    w.write_all()
    yield w
    calibrate = os.environ.get("IVG_266_CALIBRATE")
    if calibrate:
        Path(calibrate).write_text(json.dumps({"cells": w.outcomes, "refused": w.refused}, indent=0, sort_keys=True)
                                   + "\n")
    conn.close()


def _params():
    out = []
    for cell in fm.cells():
        marks = []
        if cell.id in KNOWN:
            kind = KNOWN[cell.id]
            marks.append(pytest.mark.xfail(strict=True, raises=RAISES[kind], reason=WHY[kind]))
        out.append(pytest.param(cell, id=cell.id, marks=marks))
    return out


def test_every_case_is_written_or_refused_by_name(world):
    # the expected rows of every cell are over these values; a refusal outside create_edge's NaN and infinities
    # (alone or in a list) would shrink them without a word
    for key, err in world.refused.items():
        assert key.startswith("edge-") and "which JSON cannot store: NaN and infinities are refused" in err, (key, err)
    written = sum(len(v) for v in world.written.values()) + len(world.refused)
    assert written == 4 * len(fm.WRITTEN_CASES) + 2 * len(fm.LEDGER_FLOATS)


@pytest.mark.parametrize("cell", _params())
def test_cell(world, cell):
    query, params = fm.statement(cell, world.tag)
    engine = world.engine if cell.surface == "native" else world.sql_engine
    native_before = engine.__dict__.get("_native_answers", 0)
    try:
        res = engine.execute_cypher(query, params)
        if res.error:
            raise fm.StatementFailed(str(res.error)[:300])
    except fm.StatementFailed as ex:
        world.outcomes[cell.id] = ["failed", str(ex)[:240]]
        raise
    except Exception as ex:
        world.outcomes[cell.id] = ["failed", f"{type(ex).__name__}: {ex}"[:240]]
        raise fm.StatementFailed(f"{type(ex).__name__}: {ex}"[:300]) from ex
    try:
        fm.judge(cell, res.rows, world.written[(cell.store, cell.graph)], world.case_of)
    except fm.WrongRows as ex:
        world.outcomes[cell.id] = ["wrongrows", str(ex)[:240]]
        raise
    ran_native = engine.__dict__.get("_native_answers", 0) - native_before
    # on the native surface a cell the planner takes is answered by the executor, typed; every other on the SQL path
    assert ran_native == (1 if cell.native_planned else 0), (cell.id, ran_native)
    world.outcomes[cell.id] = ["pass", ""]
