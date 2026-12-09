"""4.8.0: a write that grows a graph table past the size its statistics were taken at tunes it (Graph.KG.TableTune).

Schema setup tunes the tables empty; a ledger commit of 1,000 nodes then took 5.4 s at 10,000 nodes, 22 s at 50,000
and 81 s at 200,000, and 0.42 s once the tables were tuned. The check and the tune are the server's
(Graph.KG.TableTune.AfterWrite, called by Graph.KG.Ledger.CommitAs after TCOMMIT); these tests pin the Python side:
bulk_create_nodes asks after its commit (never inside the caller's transaction or a bulk_load_session), a commit's
table_stats and AfterWrite's report are logged, and a failed tune never fails the write that committed.
The threshold, the once-per-step tune, the lock and the failure state are proved live in
tests/e2e/test_480_retune_growth_e2e.py.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


from iris_vector_graph import table_tune
from iris_vector_graph.capabilities import IRISCapabilities
from iris_vector_graph.engine import IRISGraphEngine

SRC = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG"
LOGGER = "iris_vector_graph.table_tune"


class _Native:
    """A Native API object with the one method after_write calls, answering `answer` (or raising it)."""

    def __init__(self, answer=""):
        self.answer = answer
        self.calls = []

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method, args))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def _report(**kw):
    out = {"schema": "Graph_KG", "tuned": [], "failed": [], "busy": False}
    out.update(kw)
    return out


# --------------------------------------------------------------------------- after_write / report


def test_nothing_due_answers_none_and_logs_nothing(caplog):
    native = _Native("")
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        assert table_tune.after_write(native, "Graph_KG", "bulk_create_nodes") is None
    assert native.calls == [("Graph.KG.TableTune", "AfterWrite", ("Graph_KG",))]
    assert caplog.records == []


def test_a_tune_is_reported_at_info(caplog):
    rep = _report(tuned=[{"table": "nodes", "rows": 10000, "seconds": 0.21}])
    with caplog.at_level(logging.INFO, logger=LOGGER):
        out = table_tune.after_write(_Native(json.dumps(rep)), "Graph_KG", "bulk_create_nodes")
    assert out == rep
    [rec] = caplog.records
    assert rec.levelno == logging.INFO and "Graph_KG.nodes" in rec.getMessage() and "10000" in rec.getMessage()


def test_a_failed_tune_is_a_warning_naming_the_table_and_the_error(caplog):
    rep = _report(failed=[{"table": "rdf_props", "rows": 30001, "error": "SQLCODE -99: Privilege violation"}])
    with caplog.at_level(logging.INFO, logger=LOGGER):
        out = table_tune.after_write(_Native(json.dumps(rep)), "Graph_KG", "bulk_create_nodes")
    assert out == rep
    [rec] = caplog.records
    assert rec.levelno == logging.WARNING
    assert "Graph_KG.rdf_props" in rec.getMessage() and "Privilege violation" in rec.getMessage()
    assert "bulk_create_nodes" in rec.getMessage()


def test_busy_is_said_at_info(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        table_tune.report(_report(busy=True), "ledger commit")
    [rec] = caplog.records
    assert rec.levelno == logging.INFO and "another process" in rec.getMessage()


def test_a_call_that_raises_is_a_warning_and_does_not_raise(caplog):
    native = _Native(RuntimeError("<PROTECT> ^IVG.TableTune"))
    with caplog.at_level(logging.INFO, logger=LOGGER):
        assert table_tune.after_write(native, "Graph_KG", "bulk_create_nodes") is None
    [rec] = caplog.records
    assert rec.levelno == logging.WARNING and "<PROTECT>" in rec.getMessage()


def test_an_answer_that_is_not_json_is_a_warning(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        assert table_tune.after_write(_Native("<UNDEFINED>"), "Graph_KG", "x") is None
    [rec] = caplog.records
    assert rec.levelno == logging.WARNING and "<UNDEFINED>" in rec.getMessage()


def test_report_of_nothing_logs_nothing(caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        table_tune.report(None, "ledger commit")
        table_tune.report({}, "ledger commit")
    assert caplog.records == []


def test_a_host_is_called_through_call():
    """txn.native() answers a host (iris_vector_graph.host), whose method is `call`."""
    from iris_vector_graph.host import Host

    class _H(Host):
        def __init__(self):
            super().__init__()
            self.calls = []

        def _call(self, cls, method, *args):
            self.calls.append((cls, method, args))
            return ""

    h = _H()
    assert table_tune.after_write(h, "RAG", "bulk_create_nodes") is None
    assert h.calls == [("Graph.KG.TableTune", "AfterWrite", ("RAG",))]


# --------------------------------------------------------------------------- the ledger commit's table_stats


def test_a_commits_failed_table_stats_is_a_warning(caplog):
    from iris_vector_graph.ledger.changeset import Changeset
    from iris_vector_graph.ledger.client import GraphLedger

    answer = {"ok": True, "revision": {"revision_id": "r1", "seq": 2},
              "table_stats": _report(failed=[{"table": "nodes", "rows": 10003, "error": "SQLCODE -99: denied"}])}
    led = GraphLedger.__new__(GraphLedger)
    cs = Changeset(actor="user:t", actor_type="user", message="m")
    cs.create_node("a", ["L"], {})
    untyped = SimpleNamespace(get=lambda *subs: "")  # typed storage off: the 4.8.0 entry
    with patch.object(GraphLedger, "_call", return_value=json.dumps(answer)) as call, patch.object(
        GraphLedger, "_schema", return_value="Graph_KG"
    ), patch.object(GraphLedger, "_iris", return_value=untyped), caplog.at_level(logging.INFO, logger=LOGGER):
        wire = led._send_changeset(cs)
    assert call.call_args.args[0] == "Commit"
    assert wire.ok and wire.revision_id == "r1"
    [rec] = caplog.records
    assert rec.levelno == logging.WARNING and "Graph_KG.nodes" in rec.getMessage() and "denied" in rec.getMessage()


# --------------------------------------------------------------------------- bulk_create_nodes


class _Txn:
    def __init__(self, joined, events):
        self.joined = joined
        self.cursor = MagicMock()
        self.events = events

    def commit(self):
        self.events.append("commit")

    def rollback(self):
        self.events.append("rollback")

    def native(self):
        return native_joined


native_joined = _Native("")


def _engine():
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchone.return_value = (0,)
    cursor.fetchall.return_value = []
    cursor.description = []
    eng = IRISGraphEngine(conn, embedding_dimension=4)
    eng.capabilities = IRISCapabilities(objectscript_deployed=True)
    return eng


NODES = [{"id": "n1", "labels": ["L"], "properties": {"k": "v"}}]


def _run_server_path(eng, joined, answer=""):
    events = []
    native = _Native(answer)
    orig = native.classMethodValue

    def recording(cls, method, *args):
        events.append(method)
        return orig(cls, method, *args)

    native.classMethodValue = recording
    with patch("iris_vector_graph._engine.nodes_edges.write_txn", return_value=_Txn(joined, events)), patch.object(
        eng, "_iris_obj", return_value=native
    ), patch("iris_vector_graph.schema._call_classmethod_large", return_value="1") as large, patch.object(
        type(eng), "_check_nodes_written", lambda *a, **k: None
    ):
        created = eng.bulk_create_nodes(NODES)
    assert large.call_args.args[1:3] == ("Graph.KG.EdgeScan", "BulkIngestNodesSQL")
    return created, events, native


def test_bulk_create_nodes_asks_after_its_commit():
    created, events, native = _run_server_path(_engine(), joined=False)
    assert created == ["n1"]
    assert events == ["commit", "AfterWrite"]
    assert native.calls == [("Graph.KG.TableTune", "AfterWrite", ("Graph_KG",))]


def test_bulk_create_nodes_in_the_callers_transaction_does_not_ask():
    native_joined.calls.clear()
    created, events, native = _run_server_path(_engine(), joined=True)
    assert created == ["n1"] and events == ["commit"]
    assert native.calls == [] and native_joined.calls == []


def test_bulk_create_nodes_inside_a_bulk_load_session_does_not_ask():
    eng = _engine()
    eng._in_bulk_load = True
    created, events, native = _run_server_path(eng, joined=False)
    assert events == ["commit"] and native.calls == []


def test_a_failed_tune_does_not_fail_bulk_create_nodes(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        created, events, _ = _run_server_path(_engine(), joined=False, answer=RuntimeError("<PROTECT>"))
    assert created == ["n1"] and events == ["commit", "AfterWrite"]
    assert any(r.levelno == logging.WARNING and "<PROTECT>" in r.getMessage() for r in caplog.records)


def test_bulk_create_nodes_sql_path_asks_after_the_index_rebuild():
    """The SQL path drops the indexes around a large batch: statistics taken before they are rebuilt would know
    nothing of them, so the check runs after the rebuild."""
    eng = _engine()
    eng.capabilities = IRISCapabilities(objectscript_deployed=True)
    events = []
    native = _Native("")
    native.classMethodValue = lambda cls, method, *a: events.append(method) or ""
    nodes = [{"id": f"n{i}", "labels": ["L"], "properties": {}, "graph": "g"} for i in range(600)]
    with patch("iris_vector_graph._engine.nodes_edges.write_txn", side_effect=lambda *a, **k: _Txn(False, events)), \
            patch.object(eng, "_iris_obj", return_value=native), \
            patch.object(type(eng), "_check_nodes_written", lambda *a, **k: None), \
            patch.object(type(eng), "_drop_orphaned_props", lambda *a, **k: None), \
            patch("iris_vector_graph._engine.nodes_edges.GraphSchema.disable_indexes",
                  side_effect=lambda *a, **k: events.append("disable")), \
            patch("iris_vector_graph._engine.nodes_edges._rebuild_after_load",
                  side_effect=lambda *a, **k: events.append("rebuild")):
        created = eng.bulk_create_nodes(nodes)
    assert len(created) == 600
    assert events[-2:] == ["rebuild", "AfterWrite"], events


def test_an_engine_whose_classes_are_not_known_does_not_ask():
    """A fresh engine (no initialize_schema, no capabilities set) writes through SQL and asks no class: it does
    not know Graph.KG.TableTune is there. A ledger commit on that namespace tunes server-side."""
    eng = _engine()
    eng._capabilities = None
    native = _Native("")
    with patch.object(eng, "_iris_obj", return_value=native), patch.object(
        type(eng), "_check_nodes_written", lambda *a, **k: None
    ), patch.object(type(eng), "_drop_orphaned_props", lambda *a, **k: None):
        eng.bulk_create_nodes(NODES)
    assert native.calls == []


# --------------------------------------------------------------------------- the server source


def _method(cls: str, name: str) -> str:
    text = (SRC / f"{cls}.cls").read_text()
    start = text.index(f"ClassMethod {name}(")
    return text[start:text.index("\n}\n", start)]


def test_commit_tunes_after_tcommit_and_outside_any_transaction():
    body = _method("Ledger", "CommitAs")
    tcommit = body.index("If tOk { TCOMMIT }")
    call = body.index("Graph.KG.TableTune).AfterWrite(")
    assert call > tcommit
    assert re.search(r"If tOk && \(\$TLevel = 0\) \{\s+Set tTune = ##class\(Graph\.KG\.TableTune\)\.AfterWrite", body)


def test_after_write_refuses_an_open_transaction_and_tunes_under_a_lock():
    after = _method("TableTune", "AfterWrite")
    assert after.splitlines()[2].strip() == 'If $TLevel > 0 Quit ""'
    due = _method("TableTune", "TuneDue")
    assert 'Lock +^IVG.TableTune("lock", pSchema):0' in due and 'Lock -^IVG.TableTune("lock", pSchema)' in due
    # the check is repeated under the lock: another process may have tuned the table since
    assert due.index("..IsDue(pSchema, tTable)") > due.index("Lock +^IVG.TableTune")


def test_the_tables_are_the_ones_commits_read_by_subject():
    text = (SRC / "TableTune.cls").read_text()
    m = re.search(r'Parameter TABLES = "([^"]+)";', text)
    assert m and m.group(1).split(",") == ["nodes", "rdf_edges", "rdf_labels", "rdf_props", "rdf_reifications"]
    assert re.search(r"Parameter FIRST = 10000;", text)


def test_no_native_connection_is_a_warning_not_a_failed_write(caplog):
    """The SQL path opens the Native API connection only to ask; one it cannot open does not fail the write."""
    eng = _engine()
    with patch.object(eng, "_iris_obj", side_effect=TypeError("argument 1 must be irissdk.IRISConnection")), \
            patch("iris_vector_graph._engine.nodes_edges.write_txn", side_effect=lambda *a, **k: _Txn(False, [])), \
            patch.object(type(eng), "_check_nodes_written", lambda *a, **k: None), \
            patch.object(type(eng), "_drop_orphaned_props", lambda *a, **k: None), \
            caplog.at_level(logging.WARNING, logger="iris_vector_graph._engine.nodes_edges"):
        created = eng.bulk_create_nodes([{"id": "n1", "labels": [], "properties": {}, "graph": "g"}])
    assert created == ["n1"]
    assert any("irissdk.IRISConnection" in r.getMessage() and "committed" in r.getMessage() for r in caplog.records)


def test_the_tune_is_gather_table_stats_logging_to_the_null_device():
    """TUNE TABLE needs %ALTER_TABLE, which the ADMIN_GUIDE writing role lacks (its commits failed with -99);
    GatherTableStats takes the same statistics without that check, its log sent to the null device."""
    body = _method("TableTune", "TuneOne")
    assert 'Set tSC = ..Gather(pSchema _ "." _ pTable)' in body and "$SYSTEM.Status.GetErrorText(tSC)" in body
    assert "TUNE TABLE" not in body and "%ExecDirect" not in body and "Write " not in body
    gather = _method("TableTune", "Gather")
    # it writes its log to the current device, so that is the null device while it runs, and the caller's after;
    # a log file (its second argument) left a Native API caller's connection unusable
    assert "Set tSC = $SYSTEM.SQL.Stats.Table.GatherTableStats(pQualified)" in gather
    assert gather.index("Use tNull") < gather.index("GatherTableStats(") < gather.index("Use tIO")
