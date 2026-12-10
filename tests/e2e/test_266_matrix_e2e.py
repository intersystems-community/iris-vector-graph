"""Spec 266 SC-001 (T010): every writer x every reader x every value kind, default graph and a named graph, answers
openCypher's value and kind.

The writers, readers and the inventory routes covered elsewhere are in tests/e2e/typed266_matrix.py; the cases and
their openCypher answers in tests/fixtures/typed_values.py and typed_values_oracle.json (from the TCK and Neo4j,
never from IVG). One cell is one (writer, graph, case, reader).

The cells that fail on this branch before the typed readers and writers land are listed in
tests/e2e/typed266_known_failures.json, each with how it fails, and run as strict xfails naming exactly that
exception: ``TypeMismatch`` (a wrong value or kind), ``WriteRefused`` (the writer raised for a value openCypher
stores) or ``ReadFailed`` (the reader raised). A cell that fails some other way (the harness found no row) fails, and a
listed cell that passes fails as XPASS(strict): take it off the list (scripts/dev/gen_typed266_known_failures.py) in
the change that fixed it. Cells not on the list pass today and guard against a regression.

    IVG_NS_IVG470TMX=IVG470T3 pytest tests/e2e/test_266_matrix_e2e.py
    IVG_266_CALIBRATE=<file> ...   # also write every cell's outcome to <file> (JSON), for the generator
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
from pathlib import Path
from typing import Dict, Optional, Tuple

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e import typed266_matrix as mx
from tests.fixtures.typed_values import CASE_BY_ID, TypeMismatch

NS = os.environ.get("IVG_NS_IVG470TMX", "")
KNOWN_PATH = Path(__file__).with_name("typed266_known_failures.json")
KNOWN: Dict[str, str] = json.loads(KNOWN_PATH.read_text(encoding="utf-8"))["cells"] if KNOWN_PATH.is_file() else {}
RAISES = {"mismatch": TypeMismatch, "refused": mx.WriteRefused, "readfail": mx.ReadFailed}
WHY = {
    "mismatch": "spec 266: the stored value reads back as another kind or value than openCypher's",
    "refused": "spec 266: the writer refuses a value openCypher stores",
    "readfail": "spec 266: the reader fails on this stored value",
}

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470TMX")]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _bolt_driver_factory():
    """A TCP Bolt server on a thread of its own (tests/e2e/test_472_bolt_transactions_e2e.py's), and a driver."""
    state = {}

    def make():
        import neo4j

        from iris_vector_graph.bolt_server import start_tcp_bolt_server
        from iris_vector_graph.engine import IRISGraphEngine

        def factory():
            import iris

            conn = iris.dbapi.connect(hostname="localhost", port=ns262.PORT, namespace=NS, username="_SYSTEM",
                                      password="SYS")
            return IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)

        if "port" not in state:  # one server for the run; a driver per call (a new one after a lost link)
            port, loop, ready = _free_port(), asyncio.new_event_loop(), threading.Event()

            async def serve():
                await start_tcp_bolt_server(factory, host="127.0.0.1", port=port)
                ready.set()

            def run():
                asyncio.set_event_loop(loop)
                loop.run_until_complete(serve())
                loop.run_forever()

            threading.Thread(target=run, daemon=True).start()
            assert ready.wait(15), "the Bolt server did not start"
            state["port"], state["loop"] = port, loop
        state["driver"] = neo4j.GraphDatabase.driver(f"bolt://127.0.0.1:{state['port']}", auth=("u", "p"))
        return state["driver"]

    return make, state


def _link_lost(ex: BaseException) -> bool:
    text = str(ex)
    return any(t in text for t in ("COMMUNICATION LINK ERROR", "COMMUNICATION ERROR", "defunct connection"))


def _connect():
    """A connection, the engine with the native executor (no adaptive routing, so every read it plans runs there)
    and a SQL-only engine."""
    import iris

    from iris_vector_graph import IRISGraphEngine

    conn = iris.connect("localhost", ns262.PORT, NS, "_SYSTEM", "SYS")
    return (conn, IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_route_ms=0),
            IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False))


class Matrix:
    """Writes each writer's entities on first use and caches each reader's answers.

    Each writer (in each graph) gets a connection of its own: a connection that has carried most of a full run's
    messages has lost its message sequence (``<COMMUNICATION ERROR> Message out of order``) twice in calibration
    runs. A call that still loses the connection is that cell's failure (the error text says so, and the generator
    refuses to list it); the next call gets a new connection, and a new Bolt driver.
    """

    def __init__(self, world: mx.World):
        self.world = world
        self.ctx = mx.Ctx(engine=world.engine, conn=world.conn, ns=world.ns, tag=world.tag)
        self.lost = 0  # connections lost mid-call
        self.written: Dict[Tuple[str, Optional[str]], Dict[str, Optional[str]]] = {}
        self.answers: Dict[Tuple[str, Optional[str], str], dict] = {}
        self.outcomes: Dict[str, str] = {}

    def _reconnect(self, lost: bool = False) -> None:
        self.lost += lost
        try:
            self.world.conn.close()
        except Exception:  # the link is gone already; closing it has nothing to release
            pass
        self.world.conn, self.world.engine, self.world.sql_engine = _connect()
        self.world._rest = None  # the REST app holds the old engine
        if self.world._bolt is not None:
            try:
                self.world._bolt.close()
            except Exception as ex:  # a driver whose connection died has nothing left to close
                del ex
            self.world._bolt = None
        self.ctx = mx.Ctx(engine=self.world.engine, conn=self.world.conn, ns=self.world.ns, tag=self.world.tag)

    def write(self, writer: mx.Writer, graph: Optional[str]) -> Dict[str, Optional[str]]:
        """{case id: None when written, else the error text}."""
        key = (writer.id, graph)
        if key in self.written:
            return self.written[key]
        if self.written:
            self._reconnect()
        out: Dict[str, Optional[str]] = {}
        self.world._exports.clear()  # an export read before these writes does not hold them
        sink = f"{self.world.tag}{'n' if graph else 'd'}_{writer.id}_sink"
        for case_id in writer.cases:
            value = CASE_BY_ID[case_id].value
            eid = mx.entity(self.world.tag, writer, graph, case_id)
            try:
                if writer.store == "node":
                    writer.fn(self.ctx, graph, eid, value)
                else:
                    writer.fn(self.ctx, graph, eid + "_a", eid + "_b", value)
                out[case_id] = None
            except Exception as ex:
                out[case_id] = f"{type(ex).__name__}: {ex}"[:400]
                if _link_lost(ex):
                    out[case_id] = "the write lost the connection: " + out[case_id]
                    self._reconnect(lost=True)
                    continue
                try:
                    self.world.conn.rollback()
                except Exception as ex2:  # a rollback that fails is the next write's failure, which it reports
                    del ex2
        if writer.store == "node":  # the path reader's one hop from each node
            if not self.world.engine.create_node(sink, labels=["T266S"], graph=graph):
                raise RuntimeError(f"create_node({sink!r}) answered False")
            for case_id, err in out.items():
                if err is None:
                    eid = mx.entity(self.world.tag, writer, graph, case_id)
                    if not self.world.engine.create_edge(eid, mx.LINK, sink, graph=graph):
                        raise RuntimeError(f"create_edge({eid!r}, {mx.LINK}) answered False")
        self.written[key] = out
        return out

    def answer(self, writer: mx.Writer, graph: Optional[str], reader: mx.Reader, case_id: str):
        written = self.write(writer, graph)
        if written[case_id] is not None:
            raise mx.WriteRefused(written[case_id])
        key = (writer.id, graph, reader.id)
        if key not in self.answers:
            ids = [mx.entity(self.world.tag, writer, graph, c) for c, err in written.items() if err is None]
            ids = [i + "_a" for i in ids] if writer.store == "edge" else ids
            try:
                self.answers[key] = reader.fn(self.world, writer, graph, ids)
            except Exception as ex:  # the reader as a whole: every cell of it reads the failure
                self.answers[key] = {i: mx.ReadFailed(f"{type(ex).__name__}: {ex}"[:300]) for i in ids}
            if any(isinstance(v, Exception) and _link_lost(v) for v in self.answers[key].values()):
                self._reconnect(lost=True)  # the reader, or one entity of a reader that isolates each, lost it
        eid = mx.entity(self.world.tag, writer, graph, case_id) + ("_a" if writer.store == "edge" else "")
        return self.answers[key].get(eid, mx.NO_ROW)


@pytest.fixture(scope="module")
def matrix():
    conn, engine, sql_engine = _connect()
    world = mx.World(ns=NS, conn=conn, tag=mx.run_id(), engine=engine, sql_engine=sql_engine)
    make_bolt, bolt_state = _bolt_driver_factory()
    world.bolt_factory = make_bolt
    world.connect = _connect
    m = Matrix(world)
    yield m
    calibrate = os.environ.get("IVG_266_CALIBRATE")
    if calibrate:
        Path(calibrate).write_text(json.dumps({"cells": m.outcomes, "lost_connections": m.lost}, indent=0,
                                              sort_keys=True) + "\n")
    if m.world._bolt is not None:
        m.world._bolt.close()
    if "loop" in bolt_state:
        bolt_state["loop"].call_soon_threadsafe(bolt_state["loop"].stop)
    m.world.conn.close()


def _params():
    out = []
    for store, wid, graph, case_id, rid in mx.cells():
        cid = mx.cell_id(store, wid, graph, case_id, rid)
        marks = []
        if cid in KNOWN:
            kind = KNOWN[cid]
            marks.append(pytest.mark.xfail(strict=True, raises=RAISES[kind], reason=WHY[kind]))
        out.append(pytest.param(store, wid, graph, case_id, rid, id=cid, marks=marks))
    return out


@pytest.mark.parametrize("store,writer_id,graph,case_id,reader_id", _params())
def test_cell(matrix, store, writer_id, graph, case_id, reader_id):
    writer = mx.WRITER_BY_ID[writer_id]
    reader = next(r for r in mx.READERS[store] if r.id == reader_id)
    cid = mx.cell_id(store, writer_id, graph, case_id, reader_id)
    try:
        got = matrix.answer(writer, graph, reader, case_id)
        mx.judge(got, mx.oracle_for(writer, case_id), reader, f"{writer_id} via {reader_id}, {'g266' if graph else 'default'}")
    except TypeMismatch as ex:
        matrix.outcomes[cid] = ["mismatch", str(ex)[:240]]
        raise
    except mx.WriteRefused as ex:
        matrix.outcomes[cid] = ["refused", str(ex)[:240]]
        raise
    except mx.ReadFailed as ex:
        matrix.outcomes[cid] = ["readfail", str(ex)[:240]]
        raise
    except mx.EntityMissing as ex:
        matrix.outcomes[cid] = ["missing", str(ex)[:240]]
        raise
    matrix.outcomes[cid] = ["pass", ""]
