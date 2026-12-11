"""4.9.0: no namespace is created or deleted while the parallel E2E workers run.

The first parallel gate on the release host (4 workers, 37 min) had 5,160 errors against 242 serially. Its audit log puts
every first `<COMMUNICATION LINK ERROR> Connection closed` of a worker inside the instant another worker's file
created or deleted a namespace (`Set switch 10` around `Create/Delete section Namespace`): 10:48:51.787 when
test_262_alt_schema_paths made IVG460FXG<run>ALT killed gw3's connection, 10:49:09.328 when test_262_fresh_namespace
deleted it killed gw1's. docs/dev/TCK.md records the same loss in the TCK. The serial gate never makes a namespace
mid-run for that reason (tests/e2e/gate.py `prepare`); the files that make or drop their own run serially, after the
parallel phase, and the parallel phase's namespaces are all made before its first test and dropped after its last.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import xdist_ivg as x
from tests.e2e import gate

REPO = Path(__file__).resolve().parents[2]
E2E = REPO / "tests" / "e2e"


# --------------------------------------------------------------------------- which files make namespaces

@pytest.mark.parametrize("source", [
    "ns262.recreate(NS)\n",
    "    make_scratch_namespace.drop(NS)\n",
    "    make_scratch_namespace.make(NS)\n",
    "    _msn().make(SPLIT_NS, split=True)\n",
    "f'Set sc=##class(Config.Namespaces).Create(\"{ns}\",.p)'\n",
    "f'Set sc=##class(Config.Namespaces).Delete(\"{ns}\")'\n",
    "    from build_release_namespace import build\n",
    "tcp_setup.drop_namespace(native, ns)\n",
])
def test_a_file_that_makes_or_drops_a_namespace_itself_is_serial(source):
    assert x.makes_namespaces(source, set())


def test_a_file_of_a_name_only_gate_group_is_serial_since_it_makes_and_drops_that_namespace_itself():
    assert gate.GROUPS["r173"].kind == "name"
    assert x.makes_namespaces("def test_a():\n    pass\n", {"r173"})


def test_a_file_that_only_reads_namespaces_the_run_made_is_not_serial():
    src = "from tests.e2e import ns463\n# scripts/dev/make_scratch_namespace.py IVG463A, in a docstring\n"
    assert not x.makes_namespaces(src, {"primary"})
    assert not x.makes_namespaces(src, {"degtally", "rag"})


def test_the_real_tree_puts_the_files_the_studio_run_saw_make_namespaces_in_the_serial_set():
    serial = {Path(p).name for p in x.serial_files(REPO, [E2E])}
    for name in ("test_262_alt_schema_paths.py", "test_262_fresh_namespace.py", "test_embedded_irispython_e2e.py",
                 "test_262_vendored.py", "test_460_upgrade_ledger_history_e2e.py",
                 "test_460_legacy_manifest_400_e2e.py", "test_460_r173_refusal_snapshot_e2e.py",
                 "test_480_bulk_ingest_endpoint_id_cost_e2e.py"):
        assert name in serial, name
    for name in ("test_480_cs_list_plus_e2e.py", "test_460_r314_graph_values_e2e.py",
                 "test_460_r306_algorithm_oracle_e2e.py", "test_460_degree_centrality_call_e2e.py",
                 "test_460_r308_crosstype_e2e.py"):
        assert name not in serial, name


def test_a_file_that_runs_only_in_user_is_serial_since_a_worker_runs_in_a_namespace_of_its_own():
    """Run 2 on the release host: test_236_reader_gate's 10 tests and the wgproto file skipped on every worker ("runs
    only in USER ...; this run's namespace is IVG470W1"). Serially they run in USER."""
    src = 'pytestmark = requires_user_namespace("the Arno readers read USER\'s ^KG")\n'
    assert x.serial_reason("tests/e2e/test_x.py", src, set()) == "runs only in USER"
    serial = {Path(p).name for p in x.serial_files(REPO, [E2E])}
    assert {"test_236_reader_gate.py", "test_embedded_wgproto_e2e.py"} <= serial
    for f in sorted(E2E.glob("test_*.py")):
        if "requires_user_namespace(" in f.read_text():
            assert f.name in serial, f.name


def test_a_file_whose_answer_depends_on_what_the_files_before_it_left_is_serial_and_says_why():
    """Run 2: r247 read an HNSW index on a routed vector table another file left in the namespace it shared; the
    opt-out file's snapshot held no ledger in a worker namespace no ledger test had run in yet."""
    serial = set(x.serial_files(REPO, [E2E]))
    for rel in ("tests/e2e/test_460_r247_reader_hnsw_status_e2e.py",
                "tests/e2e/test_temporal_structural_optout_e2e.py"):
        assert rel in serial, rel
        assert x.serial_reason(rel, (REPO / rel).read_text(), set()) == x.ORDER_SENSITIVE[rel]
    for rel in x.ORDER_SENSITIVE:
        assert (REPO / rel).is_file(), rel  # a renamed file would silently go back to the workers


def test_a_file_that_makes_namespaces_says_so():
    assert x.serial_reason("tests/e2e/test_x.py", "ns262.recreate(NS)\n", set()) == "makes or drops namespaces"
    assert x.serial_reason("tests/e2e/test_x.py", "def test_a():\n    pass\n", {"primary"}) is None


def test_every_file_of_a_name_only_group_is_serial():
    serial = set(x.serial_files(REPO, [E2E]))
    for f in sorted(E2E.glob("test_*.py")):
        if any(gate.GROUPS[g].kind == "name" for g in gate.needs(f.read_text())):
            assert str(f.relative_to(REPO)) in serial, f.name


def test_serial_files_keeps_to_the_paths_given_and_reads_a_node_id_as_its_file():
    alt = "tests/e2e/test_262_alt_schema_paths.py"
    assert x.serial_files(REPO, [REPO / alt]) == [alt]
    assert x.serial_files(REPO, [f"{alt}::test_merge"]) == [alt]
    assert x.serial_files(REPO, ["tests/e2e/test_480_cs_list_plus_e2e.py"]) == []


def test_the_command_line_prints_the_serial_files_one_a_line():
    out = subprocess.run([sys.executable, "-m", "tests.xdist_ivg", "serial-files", "tests/e2e/test_262_vendored.py",
                          "tests/e2e/test_480_cs_list_plus_e2e.py"],
                         cwd=REPO, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["tests/e2e/test_262_vendored.py"]


# --------------------------------------------------------------------------- a worker refuses a serial file

def _plugin(env):
    controller = x.XdistController(env=env, make=lambda ns: None, drop=lambda ns: True)
    return x.XdistPlugin(controller, groups_of=lambda p: gate.needs(Path(p).read_text()), scan_root=E2E, base=REPO)


def test_a_worker_with_its_own_namespace_refuses_to_run_a_file_that_makes_namespaces():
    env = {x.ENABLE_VAR: "1", "PYTEST_XDIST_WORKER": "gw0"}
    items = [SimpleNamespace(path=E2E / "test_262_alt_schema_paths.py"), SimpleNamespace(path=E2E / "test_480_cs_list_plus_e2e.py")]
    with pytest.raises(pytest.UsageError, match="test_262_alt_schema_paths.py"):
        _plugin(env).pytest_collection_modifyitems(session=None, config=None, items=items)


def test_outside_a_worker_the_same_items_are_left_alone():
    items = [SimpleNamespace(path=E2E / "test_262_alt_schema_paths.py")]
    _plugin({}).pytest_collection_modifyitems(session=None, config=None, items=items)
    assert len(items) == 1


# --------------------------------------------------------------------------- everything made before the first test

def test_the_controller_says_when_its_namespaces_are_made_so_the_crosstype_slices_start_after(tmp_path):
    ready = tmp_path / "ready"
    env = {x.READY_VAR: str(ready)}
    calls = []
    controller = x.XdistController(env=env, make=lambda ns: None, drop=lambda ns: True)
    plugin = x.XdistPlugin(controller, groups_of=lambda p: set(), scan_root=E2E, base=REPO,
                           on_collected=lambda ids: calls.append(list(ids)) or ready.exists() and calls.append("early"))
    plugin.pytest_xdist_node_collection_finished(node=None, ids=["a"])
    assert calls == [["a"]] and ready.exists()
    plugin.pytest_xdist_node_collection_finished(node=None, ids=["a"])
    assert calls == [["a"]]


def test_the_controller_records_the_worker_count_for_the_gate():
    env = {x.ENABLE_VAR: "1", "SKIP_IRIS_TESTS": "true"}
    config = SimpleNamespace(option=SimpleNamespace(numprocesses=3, dist="loadgroup"))
    x.XdistController(env=env).start(config)
    assert env[x.WORKERS_VAR] == "3" and env[x.RUN_ID_VAR]


def test_the_run_namespaces_are_every_worker_namespace_its_primary_namespace_and_the_gate_names_of_the_run():
    names = x.run_namespaces("AB12", 2, {})
    for ns in ("IVG470W1", "IVG470W2", "IVG460FXGAB12W1P", "IVG460FXGAB12W2P", "IVG460FXGAB12ALT", "IVG460FXGAB12P",
               "IVG460FXGAB12OC"):
        assert ns in names, ns
    assert len(names) == len(set(names))
    assert all(ns.startswith(("IVG470W", "IVG460FXGAB12")) for ns in names)


def test_drop_run_drops_each_and_reports_the_ones_it_could_not(capsys):
    dropped = []

    def drop(ns):
        dropped.append(ns)
        if ns == "IVG470W2":
            raise RuntimeError("busy")
        return ns == "IVG470W1"

    failed = x.drop_run("AB12", 2, {}, drop=drop)
    assert set(dropped) == set(x.run_namespaces("AB12", 2, {}))
    assert failed == ["IVG470W2"]


def test_the_command_line_refuses_a_run_id_it_did_not_get():
    out = subprocess.run([sys.executable, "-m", "tests.xdist_ivg", "drop-run", "--workers", "2"],
                         cwd=REPO, capture_output=True, text=True, timeout=60,
                         env={k: v for k, v in os.environ.items() if k != x.RUN_ID_VAR})
    assert out.returncode == 2 and "--run-id" in out.stderr


# --------------------------------------------------------------------------- USER-only checks a worker can see

def _hand_rolled_user_skips(source: str) -> list:
    """The functions of `source` with an `if <x> != "USER":` whose body calls pytest.skip: a USER-only check made
    inside a fixture or test, which collection never sees, so `serial_reason` and the simulated worker miss it."""
    import ast

    def user_ne(test):
        return any(isinstance(n, ast.Compare) and any(isinstance(op, ast.NotEq) for op in n.ops)
                   and any(isinstance(c, ast.Constant) and c.value == "USER" for c in [n.left, *n.comparators])
                   for n in ast.walk(test))

    def skips(body):
        return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "skip"
                   for stmt in body for n in ast.walk(stmt))

    out = []
    for fn in ast.walk(ast.parse(source)):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(n, ast.If) and user_ne(n.test) and skips(n.body) for n in ast.walk(fn)):
            out.append(fn.name)
    return out


def test_the_hand_rolled_check_is_recognised():
    src = ('@pytest.fixture\ndef g(iris_connection):\n    ns = iris_connection.namespace\n'
           '    if ns != "USER":\n        pytest.skip("USER only")\n')
    assert _hand_rolled_user_skips(src) == ["g"]
    assert _hand_rolled_user_skips('def f(n):\n    if n.upper() != "USER":\n        return n\n') == []
    # the opposite check (test_arno_namespace_kept_e2e: skip when no non-USER namespace is found) is not one
    assert _hand_rolled_user_skips('def f(ns):\n    c = [n for n in ns if n != "USER"]\n    if not c:\n'
                                   '        pytest.skip("needs a non-USER namespace")\n') == []


def test_no_e2e_file_skips_outside_user_by_hand_where_a_worker_cannot_see_it():
    """Run 3 on the release host: test_build2hop_exact_arno.py's fixture skipped its 7 tests on a worker ("the Arno
    library's readers read USER only; this run is in IVG470W2"); it checked the namespace by hand, so it was not in
    the serial phase. A USER-only file says so with conftest's `requires_user_namespace`, which `serial_reason` reads."""
    found = {f.name: names for f in sorted(E2E.glob("test_*.py")) if (names := _hand_rolled_user_skips(f.read_text()))}
    assert found == {}
    assert "tests/e2e/test_build2hop_exact_arno.py" in x.serial_files(REPO, [E2E])


# --------------------------------------------------------------------------- the whole-tree test's place

def test_the_whole_tree_collection_test_is_out_of_the_default_unit_run_and_ci_parity_runs_it():
    """test_490_worker_namespaces_pass_skip_checks.py collects tests/e2e twice (about 2 min 40 s): the `whole_tree`
    marker keeps it out of every unit run that does not ask for it (CI's unit job, quick.sh, a bare pytest), and
    scripts/ci-parity.sh asks for it, before any push."""
    import tomllib

    cfg = tomllib.loads((REPO / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"]
    addopts = cfg["addopts"]
    assert "not whole_tree" in addopts[addopts.index("-m") + 1]
    assert any(m.startswith("whole_tree:") for m in cfg["markers"])
    src = (REPO / "tests/unit/test_490_worker_namespaces_pass_skip_checks.py").read_text()
    assert "pytest.mark.whole_tree" in src
    for script in ("scripts/dev/quick.sh", ".github/workflows/ci.yml"):
        assert "whole_tree" not in (REPO / script).read_text(), script  # neither overrides the default -m
    parity = (REPO / "scripts/ci-parity.sh").read_text()
    assert "-m whole_tree tests/unit/test_490_worker_namespaces_pass_skip_checks.py" in parity


def test_a_file_that_rebuilds_its_namespaces_tables_is_serial_and_says_why():
    """Gates 1 and 2 on fa515166: the worker that ran test_227_migration (gw1, then gw3) read numbers as text for the
    rest of its run ('5' for 5, '.94999999999999995559' for 0.95), and every other worker did not. The file drops
    every Graph_KG table of the namespace it is given and replays 3.2.0's frozen DDL; test_234's downgrade drops
    rdf_edges' triggers, ekey and ^IVG.Typed("on"); the snapshot-restore file sets the namespace up at an old
    release's width (rewidth) and restores its archive. In a worker's own namespace the files after them inherit
    that, so they run in the serial phase, each for its reason."""
    serial = set(x.serial_files(REPO, [E2E]))
    for rel in ("tests/e2e/test_227_migration.py", "tests/e2e/test_234_multigraph_storage_e2e.py",
                "tests/e2e/test_upgrade_snapshot_restore_e2e.py", "tests/e2e/test_230_ifind_helper_repair_e2e.py",
                "tests/e2e/test_235_lazy_fhir_tables_e2e.py", "tests/e2e/test_upgrade_migrate_globals_e2e.py",
                "tests/e2e/test_230_embedding_width_isolation.py", "tests/e2e/test_252_drifted_install_e2e.py",
                "tests/e2e/test_props_value_key_index_e2e.py"):
        assert rel in serial, rel
        assert x.serial_reason(rel, (REPO / rel).read_text(), set()) == x.RESHAPES_NAMESPACE[rel]
    for rel in x.RESHAPES_NAMESPACE:
        assert (REPO / rel).is_file(), rel  # a renamed file would silently go back to the workers
