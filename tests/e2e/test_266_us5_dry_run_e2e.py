"""Spec 266 T058, live: the upgrade's dry run reports the typed-storage step and changes nothing, and an upgrade
interrupted in that step finishes on the next ``initialize_schema()`` (US5 scenarios 2 and 3, FR-013).

The namespace is 4.8.0's: set up by the released wheel and holding the value fixture its writers wrote
(tests/e2e/helpers/legacy_480.py), with 4.8.0's reading of every value taken first (typed_upgrade.read_480).

* ``initialize_schema(dry_run=True)`` reports ``typed_storage`` ``{"step": "would install", ...}`` and a whole-namespace
  snapshot (typed_upgrade.whole_snapshot: tables and their rows, routines, classes and their compile times,
  triggers, IVG's globals and the marker globals) is the same before and after.
* An upgrade killed inside the typed-storage step, after the triggers are declared and before typed storage is turned
  on (a ``BaseException`` from ``Graph.KG.TypedStore.MarkTyped``, as a killed process would stop it), leaves typed
  storage off; reads then answer as 4.8.0 read them.
* The next ``initialize_schema()`` finds the four triggers present (declares none again), turns typed storage on
  (``"step": "installed"``), and reads still answer as 4.8.0 read them; a run after that reports ``"present"``, and so
  does its dry run.

Namespace IVG_NS_IVG470U5L (a name only: the file makes it anew and drops it).
"""

from __future__ import annotations

import os

import pytest

from tests.e2e import ns262, scratch_vars
from tests.e2e.helpers import legacy_480
from tests.e2e.helpers import typed_upgrade as tu

pytestmark = [pytest.mark.e2e, ns262.requires_container, scratch_vars.requires("IVG_NS_IVG470U5L")]

NS = os.environ.get("IVG_NS_IVG470U5L", "")
P = "u5d"


class Killed(BaseException):
    """What a killed process looks like to the code it stops: nothing after it runs, no handler catches it."""


@pytest.fixture(scope="module")
def legacy():
    import make_scratch_namespace  # scripts/dev, on the path through ns262

    ns262.recreate(NS)
    try:
        legacy_480.initialize_schema(NS, dim=tu.DIM)
        tu.write_values("v4.8.0", NS, P)
        before = tu.read_480(NS, P)
        conn = ns262.connect(NS)
        try:
            yield conn, before
        finally:
            conn.close()
    finally:
        make_scratch_namespace.drop(NS)


def _engine(conn):
    from iris_vector_graph import IRISGraphEngine

    return IRISGraphEngine(conn, embedding_dimension=tu.DIM, namespace=NS, native_cypher=False)


def _reads_as_480(engine, before):
    got = tu.read_490(engine, P)
    wrong = {(store, case): (got[store][case], before[store][case]) for store in before for case in before[store]
             if not ("rows" in got[store][case] and "rows" in before[store][case]
                     and tu.same_as_480(store, case, got[store][case]["rows"], before[store][case]["rows"]))}
    assert not wrong, wrong


@pytest.fixture(scope="module")
def dry(legacy):
    conn, _ = legacy
    snap = tu.whole_snapshot(conn)
    report = _engine(conn).initialize_schema(dry_run=True)
    return report, snap, tu.whole_snapshot(conn)


def test_the_dry_run_reports_the_typed_storage_step(dry):
    report, _, _ = dry
    assert report["dry_run"] is True
    assert report["typed_storage"]["step"] == "would install", report["typed_storage"]
    assert report["typed_storage"]["on"] is False, report["typed_storage"]


def test_the_dry_run_changes_nothing(dry):
    _, before, after = dry
    assert tu.diff(before, after) == {}


@pytest.fixture(scope="module")
def interrupted(legacy, dry):
    import iris_vector_graph._engine.schema as engine_schema

    conn, before = legacy
    real = engine_schema._call_classmethod

    def dies_in_mark_typed(target, cls, method, *args):
        if (cls, method) == ("Graph.KG.TypedStore", "MarkTyped"):
            raise Killed("the process was killed inside the typed-storage step")
        return real(target, cls, method, *args)

    engine_schema._call_classmethod = dies_in_mark_typed
    try:
        with pytest.raises(Killed):
            _engine(conn).initialize_schema()
    finally:
        engine_schema._call_classmethod = real
    try:
        conn.rollback()
    except Exception:
        pass
    return conn, before


def test_an_interrupted_upgrade_leaves_typed_storage_off_with_the_triggers_declared(interrupted):
    conn, _ = interrupted
    nat = ns262.native(conn)
    assert str(nat.get("^IVG.Typed", "on") or "") != "1"
    triggers = {n for _, n in tu.whole_snapshot(conn)["triggers"]}
    # the class dictionary's trigger names are the SQL names without the underscores
    assert {"ivgtypedpropsupd", "ivgtypedpropsdel", "ivgtypededgesupd", "ivgtypededgesdel"} <= {
        t.lower() for t in triggers}, triggers


def test_reads_during_the_interruption_answer_as_4_8_0_read_them(interrupted):
    conn, before = interrupted
    _reads_as_480(_engine(conn), before)


@pytest.fixture(scope="module")
def resumed(interrupted):
    conn, before = interrupted
    engine = _engine(conn)
    status = engine.initialize_schema()
    return conn, before, engine, status


def test_the_next_run_finishes_the_step_and_repeats_none(resumed):
    _, _, _, status = resumed
    typed = status["typed_storage"]
    assert typed["on"] is True and typed["step"] == "installed", typed
    assert set(typed["triggers"].values()) == {"present"}, typed["triggers"]


def test_reads_after_the_resumed_upgrade_answer_as_4_8_0_read_them(resumed):
    _, before, engine, _ = resumed
    _reads_as_480(engine, before)


def test_a_run_after_that_finds_the_step_done(resumed):
    conn, _, _, _ = resumed
    assert _engine(conn).initialize_schema(dry_run=True)["typed_storage"]["step"] == "present"
    assert _engine(conn).initialize_schema()["typed_storage"]["step"] == "present"
