"""Spec 265 FR-006 (decision 2026-12-03): `initialize_schema()`, the upgrade step run once per namespace, seals a ledger
written before 4.8.0. The first-commit seal in `Graph.KG.Ledger.Commit` stays for a namespace whose classes were
deployed without setup.

What the namespace holds is the fake's `^IVG.Ledger` nodes (head, chain entries, state, the chained marker), the
subscripts `Graph.KG.LedgerChain.NeedsSeal` and `ChainDamaged` read. The seal itself is `Graph.KG.LedgerChain.Seal`,
answered with its wire JSON. Every case reads the status setup returns and the calls the namespace received; the dry
run's fakes fail any write and any class method but the catalog's.
"""

from __future__ import annotations

import json
import logging
from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph._engine.class_deploy import DeployResult
from iris_vector_graph.capabilities import IRISCapabilities
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.ledger.errors import LedgerError
from iris_vector_graph.schema import GraphSchema
from tests.unit.test_460_r050_setup_status import _Cursor, _dry_run, _Namespace, _Native

L = "^IVG.Ledger"


def _ledger(head: int, *, chained_through: int = 0, state: str = "enabled", marker: bool = False) -> dict:
    """`^IVG.Ledger` as a namespace holds it: `head` revisions, a chain entry for 1..`chained_through`."""
    out = {(L, "head"): str(head), (L, "meta", "state"): state}
    for seq in range(1, chained_through + 1):
        out[(L, "chain", seq)] = f"<link {seq}>"
    if marker:
        out[(L, "meta", "chained")] = "1"
    return out


def _seal_wire(created: bool, head: int, sealed_through) -> str:
    rev = {"seq": head, "revision_id": "r" * 32, "kind": "seal", "committed_ms": 1, "actor": "system:ledger-seal",
           "actor_type": "system", "parent_id": "p" * 32, "op_count": 1}
    return json.dumps({"ok": True, "created": created, "sealed_through": sealed_through,
                       "seal_seq": None if sealed_through is None else sealed_through + 1, "revision": rev})


class _LedgerNative(_Native):
    """The dry run's Native API with `^IVG.Ledger` in it: `isDefined` answers from the globals too."""

    def isDefined(self, glo, *subs):
        key = (glo,) + subs
        return 1 if key in self.ns.globals else 0


class _RunNative:
    """The real run's Native API: globals from `ns`, `%ExistsId` from `classes`, `LedgerChain.Seal` from `seal`."""

    def __init__(self, globals_: dict, classes=("Graph.KG.LedgerChain",), seal=None):
        self.globals, self.classes, self.seal = dict(globals_), set(classes), seal
        self.calls: list = []

    def get(self, glo, *subs):
        return self.globals.get((glo,) + subs)

    def isDefined(self, glo, *subs):
        return 1 if (glo,) + subs in self.globals else 0

    def set(self, value, *subs):
        pass

    def classMethodVoid(self, *a):
        pass

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method) + args)
        if (cls, method) == ("%SYSTEM.SYS", "NameSpace"):
            return "IVGSEAL"
        if (cls, method) == ("%Dictionary.CompiledClass", "%ExistsId"):
            return int(args[0] in self.classes)
        if (cls, method) == ("Graph.KG.LedgerChain", "Seal"):
            if isinstance(self.seal, Exception):
                raise self.seal
            return self.seal
        raise RuntimeError(f"<CLASS DOES NOT EXIST> *{cls}")

    def seals(self):
        return [c for c in self.calls if c[:2] == ("Graph.KG.LedgerChain", "Seal")]


def _run(native: _RunNative, caplog) -> dict:
    ns = _Namespace()
    conn = MagicMock(spec=["cursor", "commit", "rollback", "close"])
    conn.cursor.side_effect = lambda: _Cursor(ns, read_only=False)

    def deploy_classes(cursor, path, conn=None, force=None, schema=None):
        GraphSchema.last_deploy = DeployResult(deployed=True, unchanged=True)
        return IRISCapabilities(objectscript_deployed=True, kg_built=True)

    with patch("iris.createIRIS", lambda c: native), \
            patch.object(GraphSchema, "deploy_objectscript_classes", staticmethod(deploy_classes)), \
            patch.object(GraphSchema, "ensure_adjacency_index",
                         staticmethod(lambda cur: {"idx_edges_adj": "present", "idx_labels_adj": "present"})), \
            caplog.at_level(logging.INFO):
        return IRISGraphEngine(conn, embedding_dimension=8).initialize_schema()


# ------------------------------------------------------------------------------------------------------- the run


def test_setup_seals_a_ledger_written_before_4_8_0(caplog):
    native = _RunNative(_ledger(6), seal=_seal_wire(True, 7, 6))
    status = _run(native, caplog)
    assert native.seals() == [("Graph.KG.LedgerChain", "Seal", "system:ledger-seal")]
    assert status["ledger_seal"]["action"] == "sealed"
    assert (status["ledger_seal"]["sealed_through"], status["ledger_seal"]["seal_seq"]) == (6, 7)
    assert not [w for w in status["warnings"] if "seal" in w]


def test_setup_leaves_a_ledger_that_has_its_chain(caplog):
    native = _RunNative(_ledger(9, chained_through=9, marker=True), seal=_seal_wire(True, 10, 9))
    status = _run(native, caplog)
    assert native.seals() == []
    assert status["ledger_seal"]["action"] == "none"
    assert status["ledger_seal"]["sealed_through"] is None


def test_setup_on_a_namespace_with_no_ledger_seals_nothing(caplog):
    native = _RunNative({}, seal=_seal_wire(True, 1, 0))
    status = _run(native, caplog)
    assert native.seals() == []
    assert status["ledger_seal"]["action"] == "none"


def test_a_seal_another_process_made_first_is_reported_as_nothing_to_seal(caplog):
    """NeedsSeal was true when setup looked; under the head lock Seal found the chain there and wrote nothing."""
    native = _RunNative(_ledger(6), seal=_seal_wire(False, 7, 6))
    status = _run(native, caplog)
    assert len(native.seals()) == 1
    assert status["ledger_seal"]["action"] == "none"


def test_a_disabled_ledger_is_not_sealed_and_the_warning_says_what_to_do(caplog):
    native = _RunNative(_ledger(6, state="disabled"), seal=_seal_wire(True, 7, 6))
    status = _run(native, caplog)
    assert native.seals() == []
    assert status["ledger_seal"]["action"] == "skipped"
    [w] = [w for w in status["warnings"] if "seal" in w]
    assert "disabled" in w and "seal()" in w


def test_a_damaged_chain_is_not_sealed(caplog):
    """A chain was written and the head's entry is gone (ChainDamaged): a seal would vouch for the records as they are."""
    native = _RunNative(_ledger(6, chained_through=5, marker=True), seal=_seal_wire(True, 7, 6))
    status = _run(native, caplog)
    assert native.seals() == []
    assert status["ledger_seal"]["action"] == "skipped"
    [w] = [w for w in status["warnings"] if "seal" in w]
    assert "verify()" in w


def test_without_the_chain_class_the_ledger_is_not_sealed_and_a_warning_says_so(caplog):
    native = _RunNative(_ledger(6), classes=(), seal=_seal_wire(True, 7, 6))
    status = _run(native, caplog)
    assert native.seals() == []
    assert status["ledger_seal"]["action"] == "skipped"
    [w] = [w for w in status["warnings"] if "seal" in w]
    assert "Graph.KG.LedgerChain" in w


def test_a_seal_the_server_refuses_raises_after_setup_committed(caplog):
    refusal = json.dumps({"ok": False, "error": "lock_timeout", "reason": "could not acquire ledger head lock"})
    native = _RunNative(_ledger(6), seal=refusal)
    with pytest.raises(LedgerError) as info:
        _run(native, caplog)
    text = str(info.value)
    assert "could not acquire ledger head lock" in text and "initialize_schema()" in text
    assert "revisions 1 to 6" in text


def test_a_seal_call_that_fails_raises_naming_the_cause(caplog):
    native = _RunNative(_ledger(6), seal=RuntimeError("<PROTECT> ^IVG.Ledger"))
    with pytest.raises(LedgerError) as info:
        _run(native, caplog)
    assert "<PROTECT>" in str(info.value)
    assert isinstance(info.value.__cause__, RuntimeError)


# --------------------------------------------------------------------------------------------------- the dry run


def _dry(monkeypatch, globals_: dict) -> dict:
    ns = _Namespace(globals_=globals_)
    monkeypatch.setattr("tests.unit.test_460_r050_setup_status._Native", _LedgerNative)
    return _dry_run(monkeypatch, ns)


def test_a_dry_run_says_it_would_seal_and_calls_nothing(monkeypatch):
    """`_Native` fails any set, kill and class method but the catalog's: Seal is never called."""
    status = _dry(monkeypatch, _ledger(6))
    assert status["ledger_seal"]["action"] == "would_seal"
    assert (status["ledger_seal"]["sealed_through"], status["ledger_seal"]["seal_seq"]) == (6, 7)


def test_a_dry_run_on_a_sealed_ledger_plans_nothing(monkeypatch):
    status = _dry(monkeypatch, _ledger(7, chained_through=7, marker=True))
    assert status["ledger_seal"]["action"] == "none"


def test_a_dry_run_with_no_ledger_plans_nothing(monkeypatch):
    status = _dry(monkeypatch, {})
    assert status["ledger_seal"]["action"] == "none"


def test_a_dry_run_on_a_disabled_ledger_says_it_would_skip(monkeypatch):
    status = _dry(monkeypatch, _ledger(6, state="disabled"))
    assert status["ledger_seal"]["action"] == "skipped"
