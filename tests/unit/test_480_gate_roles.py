"""4.9.0: the gate's scratch namespaces under pytest-xdist.

Serial, every process made the namespaces its collected tests needed. Under xdist every worker collects every test, so
each of N workers would make and drop the same ~25 namespaces (each an IVG install), at once, before the first test:
the overlap the 2026-11-05 freeze followed. With roles, the controller makes them once (when the first worker has
collected) and the workers only check; the names are the same in every process because the run id is shared.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e import gate
from tests import xdist_ivg as x

REPO = Path(__file__).resolve().parents[2]
E2E = "tests/e2e"


def _plan(role="solo", env=None, made=None, dropped=None, **kw):
    made = [] if made is None else made
    dropped = [] if dropped is None else dropped
    return gate.GateNamespaces(
        REPO, env={} if env is None else env, role=role, available=lambda: True,
        setup=lambda kind, ns: made.append((kind, ns)), drop=lambda ns: dropped.append(ns) or True, **kw), made, dropped


def test_the_run_id_comes_from_the_environment_so_every_process_names_the_same_namespaces():
    a, _, _ = _plan(env={x.RUN_ID_VAR: "AB12"})
    b, _, _ = _plan(env={x.RUN_ID_VAR: "AB12"})
    c, _, _ = _plan()
    assert a.names() == b.names()
    assert a.names()["r470wr"] == "IVG460FXGAB12470W"
    assert c.names() != a.names()  # no id given: a fresh one, as before


def test_a_worker_makes_nothing_and_drops_nothing_and_still_lets_its_tests_run():
    plan, made, dropped = _plan(role="worker", env={x.RUN_ID_VAR: "AB12"})
    plan.prepare({"r470wr", "paros"})
    plan.check({"r470wr", "paros"})  # the controller made them: no "was not made at session start"
    plan.finish()
    assert made == [] and dropped == []


def test_the_controller_makes_what_the_collected_files_need_once_and_drops_it():
    # test_460_r173_refusal_snapshot_e2e.py needs the name-only group r173; test_253_degree_tally_e2e.py needs degtally,
    # which is made (graph_kg); a second call, as a second worker finishing collection would be, makes nothing more
    plan, made, dropped = _plan(role="controller", env={x.RUN_ID_VAR: "AB12", "IVG_NAMESPACE": "IVG470W1"})
    ids = [f"{E2E}/test_253_degree_tally_e2e.py::test_a", f"{E2E}/test_460_r173_refusal_snapshot_e2e.py::test_b"]
    plan.prepare_for_ids(ids)
    plan.prepare_for_ids(ids)
    assert made == [("graph_kg", "IVG460FXGAB12DTL")]
    plan.finish()
    assert dropped == ["IVG460FXGAB12DTL", "IVG460FXGAB12173"] or sorted(dropped) == sorted(
        ["IVG460FXGAB12DTL", "IVG460FXGAB12173"])


#: A file of the rag group (ns460alt.requires_namespace) and one of primary (ns463 / a prefix check).
RAG_FILE = f"{E2E}/test_460_degree_centrality_call_e2e.py"
PRIMARY_FILE = f"{E2E}/test_480_cs_list_plus_e2e.py"


def _worker_env(k, **extra):
    return {x.RUN_ID_VAR: "AB12", x.ENABLE_VAR: "1", "PYTEST_XDIST_WORKER": f"gw{k - 1}",
            "IVG_NAMESPACE": f"IVG470W{k}", **extra}


def test_a_primary_file_on_a_worker_reads_that_workers_own_primary_namespace_named_as_the_serial_gate_names_it():
    """Run 2 on the release host: 1,700 primary-file skips ("IVG_NAMESPACE must name an IVG460FX* scratch
    namespace", "IVG460F*", ...) because the worker's session namespace IVG470W<k> stood in for primary."""
    assert gate.needs((REPO / PRIMARY_FILE).read_text()) == {"primary"}
    plan, made, _ = _plan(role="worker", env=_worker_env(2))
    assert plan.env_for({"primary"}) == {"IVG_NAMESPACE": "IVG460FXGAB12W2P"}
    assert plan.env_for({"primary"})["IVG_NAMESPACE"].startswith("IVG460FX")  # what its files check
    plan.prepare({"primary"})
    plan.check({"primary"})  # made by the controller, not here
    assert made == []


def test_a_rag_file_on_a_worker_reads_the_runs_one_rag_namespace_as_serially():
    """Run 1: 113 `IVGSchemaError: Namespace IVG470W<n> records Graph_KG ... asks for RAG`."""
    assert gate.needs((REPO / RAG_FILE).read_text()) == {"rag"}
    plan, _, _ = _plan(role="worker", env=_worker_env(3))
    assert plan.env_for({"rag"}) == {"IVG_NAMESPACE": "IVG460FXGAB12R"}


def test_the_controller_makes_one_primary_namespace_per_worker_and_one_rag_namespace_and_drops_them():
    env = {x.RUN_ID_VAR: "AB12", x.WORKERS_VAR: "3"}
    plan, made, dropped = _plan(role="controller", env=env)
    plan.prepare_for_ids([f"{RAG_FILE}::test_a", f"{PRIMARY_FILE}::test_b"])
    assert sorted(made) == [("graph_kg", "IVG460FXGAB12W1P"), ("graph_kg", "IVG460FXGAB12W2P"),
                            ("graph_kg", "IVG460FXGAB12W3P"), ("rag", "IVG460FXGAB12R")]
    plan.finish()
    assert sorted(dropped) == sorted(ns for _, ns in made)


def test_a_controller_with_no_worker_count_refuses_to_guess_how_many_primary_namespaces_to_make():
    plan, made, _ = _plan(role="controller", env={x.RUN_ID_VAR: "AB12"})
    plan.prepare_for_ids([f"{PRIMARY_FILE}::test_a"])
    assert made == []
    with pytest.raises(RuntimeError, match=x.WORKERS_VAR):
        plan.check({"primary"})


def test_primary_spreads_over_workers_and_rag_keeps_its_files_together_in_their_serial_order():
    plan, _, _ = _plan(role="controller", env={x.RUN_ID_VAR: "AB12", x.WORKERS_VAR: "2"})
    assert plan.scheduling_groups(REPO / PRIMARY_FILE) == set()
    assert plan.scheduling_groups(REPO / RAG_FILE) == {"rag"}
    solo, _, _ = _plan(role="solo")
    assert solo.scheduling_groups(REPO / PRIMARY_FILE) == {"primary"}


def test_solo_still_makes_one_namespace_per_group():
    plan, made, _ = _plan(role="solo")
    plan.prepare({"rag", "primary"})
    assert sorted(made) == sorted([("rag", plan.names()["rag"]), ("graph_kg", plan.names()["primary"])])


def test_ids_outside_the_e2e_directory_need_no_namespace():
    plan, made, _ = _plan(role="controller", env={x.RUN_ID_VAR: "AB12", "IVG_NAMESPACE": "IVG470W1"})
    plan.prepare_for_ids(["tests/unit/test_whatever.py::test_a"])
    assert made == []


def test_solo_is_what_it_was():
    plan, made, dropped = _plan(role="solo", env={"IVG_NAMESPACE": "IVG470W1"})
    plan.prepare({"degtally"})
    assert made == [("graph_kg", plan.names()["degtally"])]
    plan.finish()
    assert dropped == [plan.names()["degtally"]]


# --------------------------------------------------------------------------- making the namespaces at the same time


def _timed_setup(made, peak, delay=0.15, fail=()):
    import threading
    import time

    lock = threading.Lock()
    state = {"now": 0}

    def setup(kind, ns):
        with lock:
            state["now"] += 1
            peak[0] = max(peak[0], state["now"])
        time.sleep(delay)
        with lock:
            state["now"] -= 1
        if ns in fail:
            raise RuntimeError(f"cannot make {ns}")
        made.append(ns)

    return setup


def _graph_kg_groups(n):
    return [g for g, grp in gate.GROUPS.items() if grp.kind == "graph_kg"][:n]


def _timed_plan(made, peak, env, fail=()):
    return gate.GateNamespaces(REPO, env=env, role="solo", available=lambda: True,
                               setup=_timed_setup(made, peak, fail=fail), drop=lambda ns: True)


def test_by_default_the_namespaces_are_made_one_after_another():
    made, peak = [], [0]
    plan = _timed_plan(made, peak, {})
    plan.prepare(_graph_kg_groups(4))
    assert len(made) == 4 and peak[0] == 1


def test_with_jobs_set_up_to_that_many_are_made_at_once_and_every_one_is_made():
    made, peak = [], [0]
    plan = _timed_plan(made, peak, {gate.MAKE_JOBS_VAR: "3"})
    groups = _graph_kg_groups(6)
    plan.prepare(groups)
    assert sorted(made) == sorted(plan.names()[g] for g in groups)
    assert 2 <= peak[0] <= 3, peak
    plan.check(groups)  # all recorded as made


def test_one_namespace_failing_does_not_stop_the_others_and_is_raised_for_its_own_tests_only():
    groups = _graph_kg_groups(4)
    env = {x.RUN_ID_VAR: "AB12", gate.MAKE_JOBS_VAR: "4"}
    bad = _timed_plan([], [0], env).names()[groups[1]]
    made, peak = [], [0]
    plan = _timed_plan(made, peak, env, fail={bad})
    plan.prepare(groups)
    assert sorted(made) == sorted(plan.names()[g] for g in groups if g != groups[1])
    with pytest.raises(RuntimeError, match="could not make"):
        plan.check({groups[1]})
    plan.check({groups[0], groups[2], groups[3]})


@pytest.mark.parametrize("bad", ["0", "-1", "x", "2.5"])
def test_a_jobs_value_that_is_not_a_positive_integer_is_refused(bad):
    plan = _timed_plan([], [0], {gate.MAKE_JOBS_VAR: bad})
    with pytest.raises(ValueError, match=gate.MAKE_JOBS_VAR):
        plan.prepare(_graph_kg_groups(2))
