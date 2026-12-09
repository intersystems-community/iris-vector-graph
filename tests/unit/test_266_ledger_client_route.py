"""Spec 266 T053: which class a commit goes to, and what it sends there (contracts/ledger-format.md, "Wire op").

A namespace with typed storage on (``^IVG.Typed("on") = 1``) takes a changeset at ``Graph.KG.TypedLedger.Commit``,
4.9.0's new entry, with each op's ``type``; ``Graph.KG.Ledger`` keeps its 4.8.0 bodies (FR-026), so a 4.8.0 client
there still commits untyped. A namespace without typed storage (4.8.0's classes) takes the changeset at
``Graph.KG.Ledger.Commit`` as a 4.8.0 client sends it: no kinds, and a value 4.8.0 could not send (a null, a list, a
map) is refused before anything is called. Adoption goes to the same class as a commit (T055b).

``post_commit_properties`` on a typed namespace binds each value as a 4.9.0 node writer does
(``typed_kinds.node_stored``) and sets its marker beside the INSERT on the same cursor.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger.changeset import Changeset
from iris_vector_graph.ledger.client import LEDGER_CLASS, TYPED_LEDGER_CLASS, GraphLedger

OK = json.dumps({"ok": True, "revision": {"seq": 1, "revision_id": "r1"}, "replayed": False, "stmt_ids": {}})


class _Native:
    """A Native API handle: ``get`` answers ``^IVG.Typed("on")`` only, ``classMethodValue`` records each call."""

    def __init__(self, typed_on: str):
        self.typed_on = typed_on
        self.calls = []

    def get(self, name, *subs):
        assert (name, subs) == ("^IVG.Typed", ("on",)), (name, subs)
        return self.typed_on

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method, args))
        return OK


def _ledger(typed_on: str):
    eng = MagicMock()
    eng._schema_prefix = "Graph_KG"
    native = _Native(typed_on)
    eng._iris_obj.return_value = native
    return GraphLedger(eng), native, eng


def _cs():
    return Changeset(actor="user:a", actor_type="human").set_property("n1", "age", 30)


def test_a_typed_namespace_commits_at_the_typed_ledger_with_the_kinds():
    gl, native, _ = _ledger("1")
    assert gl._send_changeset(_cs()).ok
    ((cls, method, args),) = native.calls
    assert (cls, method) == (TYPED_LEDGER_CLASS, "Commit")
    (op,) = json.loads(args[0])["ops"]
    assert (op["value"], op["type"]) == ("30", "integer")


def test_an_untyped_namespace_commits_at_the_4_8_0_ledger_as_4_8_0_sends_it():
    gl, native, _ = _ledger("")
    cs = Changeset(actor="user:a", actor_type="human").set_property("n1", "age", 30).create_node(
        "n2", ["T"], {"ok": True, "r": 0.5})
    assert gl._send_changeset(cs).ok
    ((cls, method, args),) = native.calls
    assert (cls, method) == (LEDGER_CLASS, "Commit")
    ops = json.loads(args[0])["ops"]
    assert ops == [{"op": "set_prop", "id": "n1", "key": "age", "value": "30"},
                   {"op": "create_node", "id": "n2", "labels": ["T"], "props": {"ok": "true", "r": "0.5"}}]
    assert args[0] == json.dumps(json.loads(args[0]), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@pytest.mark.parametrize("build", [
    lambda c: c.set_property("n1", "k", None),
    lambda c: c.set_property("n1", "k", [1, 2]),
    lambda c: c.create_node("n1", ["T"], {"k": {"a": 1}}),
    lambda c: c.set_qualifier(("a", "R", "b"), "k", None),
], ids=["null", "list", "map_in_props", "null_qual"])
def test_an_untyped_namespace_refuses_what_4_8_0_could_not_send(build):
    gl, native, _ = _ledger("0")
    cs = Changeset(actor="user:a", actor_type="human").create_node("n0", ["T"])
    build(cs)
    wire = gl._send_changeset(cs)
    assert (wire.ok, wire.error_code, wire.raw_resp.get("op_index")) == (False, "failed_op", 1)
    assert "initialize_schema()" in wire.reason
    assert native.calls == [], "nothing is called for a changeset that is refused"


@pytest.mark.parametrize("typed_on, cls", [("1", TYPED_LEDGER_CLASS), ("", LEDGER_CLASS)])
def test_adoption_goes_to_the_typed_ledger_on_a_typed_namespace(typed_on, cls):
    """spec 266 T055b: the typed adoption (Graph.KG.TypedLedgerGenesis.Adopt) records each adopted value's kind."""
    gl, native, _ = _ledger(typed_on)
    cs = Changeset(actor="user:a", actor_type="human").upsert_node("n1")
    gl._send_changeset(cs, kind="adoption")
    assert [(c, m) for c, m, _ in native.calls] == [(cls, "CommitAdoption")]


def test_a_staged_typed_commit_stages_at_the_4_8_0_ledger_and_commits_at_the_typed_one(monkeypatch):
    from iris_vector_graph.ledger import client

    monkeypatch.setattr(client, "CHUNK_CHARS", 50)
    gl, native, _ = _ledger("1")
    assert gl._send_changeset(_cs()).ok
    stage = [c for c in native.calls if c[1] == "StageChunk"]
    assert stage and {c[0] for c in stage} == {LEDGER_CLASS}
    assert native.calls[-1][:2] == (TYPED_LEDGER_CLASS, "Commit")
    assert json.loads(native.calls[-1][2][1])["staged"] is True


# ----------------------------------------------------------------------------------------- post_commit_properties


class _Cursor:
    def __init__(self):
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append((" ".join(sql.split()), list(params or [])))


def _post(typed_on, props):
    gl, _, eng = _ledger(typed_on)
    cur = _Cursor()
    eng.conn.cursor.return_value = cur
    import iris_vector_graph._write_txn as wt

    class _Txn:
        def __init__(self, *a):
            pass

        def begin(self):
            pass

        def commit(self):
            pass

        def rollback(self):
            raise AssertionError("no rollback expected")

    orig = wt.WriteTxn
    wt.WriteTxn = _Txn
    try:
        applied, err = gl._apply_post_commit_properties({"n1": props}, "rev-1")
    finally:
        wt.WriteTxn = orig
    assert applied, err
    return cur.sql


@pytest.mark.parametrize("value, bound, marker", [
    (True, "true", None),
    (False, "false", None),
    (1, 1, None),
    (0.95, 0.95, None),
    ("true", "true", "S"),
    ("1", "1", None),
    ("", "\x00", None),
    ([1, 2], "[1, 2]", None),
    ({"a": 1}, '{"a": 1}', None),
], ids=["true", "false", "int", "float", "str_true", "str_1", "str_empty", "list", "map"])
def test_post_commit_properties_bind_as_the_typed_node_writer_does(value, bound, marker):
    sql = _post("1", {"k": value})
    inserts = [p for s, p in sql if s.startswith("INSERT")]
    assert inserts == [["", "n1", "k", bound]]
    assert type(inserts[0][3]) is type(bound)
    marks = [p for s, p in sql if "CY_SET_PROP_T" in s]
    assert marks == ([["", "n1", "k", marker]] if marker else [])


def test_post_commit_null_deletes_and_inserts_nothing():
    sql = _post("1", {"k": None})
    assert [s.split()[0] for s, _ in sql] == ["DELETE"]


def test_post_commit_revision_id_is_bound_as_its_string():
    sql = _post("1", {"rev": "$REVISION_ID"})
    assert [p for s, p in sql if s.startswith("INSERT")] == [["", "n1", "rev", "rev-1"]]


def test_post_commit_on_an_untyped_namespace_binds_as_4_8_0_did():
    sql = _post("", {"k": True})
    assert [p for s, p in sql if s.startswith("INSERT")] == [["", "n1", "k", True]]
    assert not [s for s, _ in sql if "CY_SET_PROP_T" in s]


# ------------------------------------------------------------------------------------------------ redaction


@pytest.mark.parametrize("typed_on, cls", [("1", "Graph.KG.TypedLedgerRedact"), ("", "Graph.KG.LedgerRedact")])
def test_a_redaction_runs_at_the_typed_twin_on_a_typed_namespace(typed_on, cls):
    """A typed namespace redacts through Graph.KG.TypedLedgerRedact, whose tombstones drop the type flags;
    Graph.KG.LedgerRedact keeps its 4.8.0 body (FR-026) and redacts an untyped namespace."""
    from iris_vector_graph.ledger import client

    gl, native, eng = _ledger(typed_on)
    native.classMethodValue = lambda c, m, *a: native.calls.append((c, m, a)) or json.dumps(
        {"ok": True, "complete": True})
    gl._refuse_in_caller_transaction = lambda what: None
    assert gl.redact("g1").complete
    assert [(c, m) for c, m, _ in native.calls if m == "Redact"] == [(cls, "Redact")]
    assert client.REDACT_CLASS == "Graph.KG.LedgerRedact"
