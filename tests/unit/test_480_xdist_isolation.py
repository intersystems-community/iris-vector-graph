"""4.8.0: parallel E2E, one scratch namespace per pytest-xdist worker.

The E2E suite ran serially in one namespace (about 2h45m, one core of a 32-core host). Running it under pytest-xdist
is only safe when no two workers can read or write the same namespace, and when the files that assume a namespace to
themselves (the gate's scratch groups, the FHIR session namespace, the files that create users and roles) stay on one
worker each. The pieces, all in tests/xdist_ivg.py:

- a worker's namespace is a function of its worker id (gw0 -> IVG470W1), applied to the environment before
  tests/conftest.py reads IVG_NAMESPACE;
- the controller makes the worker namespaces and the run's gate namespaces once, and drops them at the end;
- a worker that would connect to a namespace other than its own fails, and so does an xdist run that did not ask for
  per-worker namespaces;
- every E2E item is put in an xdist_group, so `--dist loadgroup` keeps a file (or a connected set of gate groups)
  on one worker.

These cases need no container; the live proof (two workers cannot see each other's rows) is
tests/e2e/test_480_xdist_namespace_isolation_e2e.py.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests import xdist_ivg as x

REPO = Path(__file__).resolve().parents[2]
E2E = REPO / "tests" / "e2e"


# --------------------------------------------------------------------------- a worker's namespace


@pytest.mark.parametrize("worker, number", [("gw0", 1), ("gw1", 2), ("gw11", 12)])
def test_worker_number_counts_from_one(worker, number):
    assert x.worker_number({"PYTEST_XDIST_WORKER": worker}) == number


@pytest.mark.parametrize("environ", [{}, {"PYTEST_XDIST_WORKER": "master"}])
def test_no_worker_number_outside_a_worker(environ):
    assert x.worker_number(environ) is None


def test_a_worker_id_that_is_not_gwN_is_an_error_not_a_guess():
    with pytest.raises(ValueError, match="gwfoo"):
        x.worker_number({"PYTEST_XDIST_WORKER": "gwfoo"})


def test_the_namespace_is_per_worker_only_when_asked_for():
    worker = {"PYTEST_XDIST_WORKER": "gw2"}
    assert x.worker_namespace(worker) is None
    assert x.worker_namespace({**worker, x.ENABLE_VAR: "1"}) == "IVG470W3"
    assert x.worker_namespace({x.ENABLE_VAR: "1"}) is None  # the controller and a serial run keep theirs


def test_the_prefix_can_change_but_stays_a_scratch_name_that_gate_may_drop():
    env = {"PYTEST_XDIST_WORKER": "gw0", x.ENABLE_VAR: "1", x.PREFIX_VAR: "IVG460FXQ"}
    assert x.worker_namespace(env) == "IVG460FXQ1"
    for bad in ("USER", "ivg470w", "IVGTEST", " "):
        with pytest.raises(ValueError):
            x.worker_namespace({**env, x.PREFIX_VAR: bad})


def test_namespaces_for_n_workers_are_distinct_and_numbered_from_one():
    names = x.namespaces_for(4, {})
    assert names == ["IVG470W1", "IVG470W2", "IVG470W3", "IVG470W4"]
    assert len(set(names)) == 4


def test_apply_sets_the_namespace_the_conftest_will_read():
    env = {"PYTEST_XDIST_WORKER": "gw1", x.ENABLE_VAR: "1", "IVG_NAMESPACE": "IVG470U1"}
    assert x.apply_worker_namespace(env) == "IVG470W2"
    assert env["IVG_NAMESPACE"] == "IVG470W2"


def test_apply_leaves_a_serial_run_alone():
    env = {"IVG_NAMESPACE": "IVG470U1", x.ENABLE_VAR: "1"}
    assert x.apply_worker_namespace(env) is None
    assert env["IVG_NAMESPACE"] == "IVG470U1"


# --------------------------------------------------------------------------- refusing a shared namespace


def test_a_worker_connecting_to_another_workers_namespace_is_refused():
    env = {"PYTEST_XDIST_WORKER": "gw0", x.ENABLE_VAR: "1"}
    x.require_own_namespace(env, "IVG470W1")  # its own: fine
    with pytest.raises(RuntimeError, match="IVG470W1"):
        x.require_own_namespace(env, "IVG470W2")
    with pytest.raises(RuntimeError, match="USER"):
        x.require_own_namespace(env, "USER")


def test_an_xdist_run_that_did_not_ask_for_per_worker_namespaces_is_refused():
    with pytest.raises(RuntimeError, match=x.ENABLE_VAR):
        x.require_own_namespace({"PYTEST_XDIST_WORKER": "gw0"}, "IVG470U1")


def test_a_serial_run_is_never_refused():
    x.require_own_namespace({}, "USER")
    x.require_own_namespace({x.ENABLE_VAR: "1"}, "IVG470U1")


# --------------------------------------------------------------------------- the controller


class _Opt:
    def __init__(self, numprocesses, dist="loadgroup"):
        self.numprocesses = numprocesses
        self.dist = dist


class _Config:
    def __init__(self, numprocesses=None, dist="loadgroup", worker=False):
        self.option = _Opt(numprocesses, dist)
        if worker:
            self.workerinput = {"workerid": "gw0"}


def _controller(env=None, made=None, dropped=None, fail=None):
    made = [] if made is None else made
    dropped = [] if dropped is None else dropped

    def make(ns):
        if fail and ns == fail:
            raise RuntimeError("no licence")
        made.append(ns)

    def drop(ns):
        dropped.append(ns)
        return True

    env = {x.ENABLE_VAR: "1", **(env or {})}
    return x.XdistController(env=env, make=make, drop=drop), env, made, dropped


def test_the_controller_makes_one_namespace_per_worker_and_a_run_id_the_workers_share():
    ctl, env, made, _ = _controller()
    ctl.start(_Config(numprocesses=3))
    assert made == ["IVG470W1", "IVG470W2", "IVG470W3"]
    assert len(env[x.RUN_ID_VAR]) == 4  # the gate's names for this run: every worker reads this one


def test_it_keeps_a_run_id_the_caller_set():
    ctl, env, _, _ = _controller({x.RUN_ID_VAR: "AB12"})
    ctl.start(_Config(numprocesses=2))
    assert env[x.RUN_ID_VAR] == "AB12"


def test_with_skip_iris_tests_nothing_is_made_but_the_run_still_gets_its_id():
    """A run that skips every IRIS test (SKIP_IRIS_TESTS=true: a laptop with no container) has nothing to make them on."""
    ctl, env, made, _ = _controller({"SKIP_IRIS_TESTS": "true"})
    ctl.start(_Config(numprocesses=2))
    assert made == [] and len(env[x.RUN_ID_VAR]) == 4 and ctl.active


def test_the_controller_drops_what_it_made_and_only_that():
    ctl, _, made, dropped = _controller()
    ctl.start(_Config(numprocesses=2))
    ctl.finish()
    assert dropped == made


def test_keep_namespaces_leaves_them():
    ctl, _, _, dropped = _controller({"IVG_GATE_KEEP_NAMESPACES": "1"})
    ctl.start(_Config(numprocesses=2))
    ctl.finish()
    assert dropped == []


def test_a_namespace_that_cannot_be_made_stops_the_run_and_the_ones_made_are_dropped():
    ctl, _, made, dropped = _controller(fail="IVG470W3")
    with pytest.raises(x.IsolationSetupError, match="IVG470W3"):
        ctl.start(_Config(numprocesses=3))
    assert made == ["IVG470W1", "IVG470W2"]
    assert dropped == made


@pytest.mark.parametrize("config", [_Config(numprocesses=None), _Config(numprocesses=0), _Config(worker=True,
                                                                                              numprocesses=2)])
def test_a_serial_run_and_a_worker_make_nothing(config):
    ctl, _, made, _ = _controller()
    ctl.start(config)
    assert made == []


def test_without_the_switch_the_controller_makes_nothing():
    made = []
    ctl = x.XdistController(env={}, make=made.append, drop=lambda ns: True)
    ctl.start(_Config(numprocesses=4))
    assert made == []


@pytest.mark.parametrize("n", ["auto", "logical", 1.5, -2])
def test_the_worker_count_must_be_a_positive_integer(n):
    ctl, _, made, _ = _controller()
    with pytest.raises(x.IsolationSetupError, match="-n"):
        ctl.start(_Config(numprocesses=n))
    assert made == []


@pytest.mark.parametrize("dist", ["load", "loadfile", "each", "no"])
def test_only_loadgroup_keeps_a_group_on_one_worker(dist):
    ctl, _, made, _ = _controller()
    with pytest.raises(x.IsolationSetupError, match="loadgroup"):
        ctl.start(_Config(numprocesses=2, dist=dist))
    assert made == []


# --------------------------------------------------------------------------- which worker a file runs on


def test_gate_groups_a_file_shares_are_one_component():
    comps = x.components({"a.py": {"r470wr"}, "b.py": {"r470wr", "paros"}, "c.py": {"paros"}, "d.py": {"fx8"},
                          "e.py": set()})
    assert comps["r470wr"] == comps["paros"]
    assert comps["fx8"] != comps["r470wr"]
    assert "e.py" not in comps


def test_a_file_with_no_shared_state_is_its_own_group():
    assert x.group_for("tests/e2e/test_x.py::test_a[1]", "tests/e2e/test_x.py", set(), {}, "") == "file:tests/e2e/test_x.py"


def test_files_on_a_gate_group_go_with_that_groups_component():
    comps = x.components({"a.py": {"r470wr"}, "b.py": {"r470wr", "paros"}})
    g1 = x.group_for("a.py::t", "a.py", {"r470wr"}, comps, "")
    g2 = x.group_for("b.py::t", "b.py", {"paros"}, comps, "")
    assert g1 == g2 and g1.startswith("gate:")


FHIR_SRC = "def test_x(fhir_conn):\n    pass\n"
GLOBAL_SRC = "from tests.e2e import ns262\n\ndef test_x():\n    ns262.make_user('u', 'p', 'r', 'NS')\n"


@pytest.mark.parametrize("src, kind", [
    (FHIR_SRC, "fhir"),
    ("def test_x(genomics_loaded):\n    pass\n", "fhir"),
    (GLOBAL_SRC, "global"),
    ("conn.execute('CREATE USER u IDENTIFIED BY p')\n", "global"),
    ("import subprocess\nsubprocess.run(['docker', 'exec', 'c', 'ls'])\n", "global"),
    ("def test_x(iris_connection):\n    assert 1\n", None),
])
def test_files_that_touch_the_whole_container_are_serial(src, kind):
    assert x.container_wide_kind(src) == kind


def test_a_container_wide_file_is_in_the_serial_group_of_its_kind():
    assert x.group_for("f.py::t", "f.py", set(), {}, "fhir") == "serial:fhir"
    assert x.group_for("f.py::t", "f.py", set(), {}, "global") == "serial:global"


@pytest.mark.parametrize("nodeid, key", [
    ("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_kg_pagerank[arno-seed0-20]", "arno-seed0"),
    ("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_closeness[no_arno-bipartite_scc-both-classical]",
     "no_arno-bipartite_scc"),
    ("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_scc[arno-walkthrough]", "arno-walkthrough"),
    # pytest 8 puts the graph before the mode in some ids of the same file: the same unit either way
    ("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_kg_pagerank[seed0-arno-20]", "arno-seed0"),
    ("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_closeness[bipartite_scc-no_arno-both-classical]",
     "no_arno-bipartite_scc"),
    ("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_ppr[seed3-no_arno-30-1e-06-0]", "no_arno-seed3"),
])
def test_the_oracle_file_is_split_by_mode_and_seed(nodeid, key):
    assert x.split_key(nodeid) == key
    assert x.group_for(nodeid, nodeid.split("::")[0], set(), {}, "").endswith(key)


def test_a_file_not_in_the_split_table_is_never_split():
    assert x.split_key("tests/e2e/test_x.py::test_a[1-2]") is None


def test_a_split_file_with_an_id_the_rule_cannot_read_fails_loudly():
    with pytest.raises(ValueError, match="r306"):
        x.split_key("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_scc")
    with pytest.raises(ValueError, match="r306"):  # the mode is in neither of the first two places
        x.split_key("tests/e2e/test_460_r306_algorithm_oracle_e2e.py::test_ppr[30-1e-06-arno]")


# --------------------------------------------------------------------------- the real file list


def test_every_e2e_file_gets_exactly_one_group_and_no_two_kinds_collide():
    files = sorted(E2E.glob("test_*.py"))
    assert len(files) > 500
    kinds = {}
    for f in files:
        kinds[f.name] = x.container_wide_kind(f.read_text())
    assert any(k == "fhir" for k in kinds.values())
    assert any(k == "global" for k in kinds.values())
    # the FHIR session namespace is the only fixed namespace the suite resets: every file that asks for its fixtures
    # must be serial, whatever it is called
    for f in files:
        if "fhir_conn" in f.read_text() or "genomics_loaded" in f.read_text() or "synthea_loaded" in f.read_text():
            assert kinds[f.name] in ("fhir", "global"), f.name


def test_the_oracle_file_splits_into_many_groups_on_its_real_ids():
    """A real collection: 7,600 ids, every one readable, and enough groups to spread over many workers."""
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/e2e/test_460_r306_algorithm_oracle_e2e.py", "--collect-only", "-q",
         "-p", "no:cacheprovider", "-o", "addopts=", "-m", "not perf"],
        cwd=REPO, capture_output=True, text=True, timeout=300,
        env={**__import__("os").environ, "SKIP_IRIS_TESTS": "true", "DOCKER_HOST": "unix:///nonexistent/x.sock"},
    ).stdout
    ids = [ln for ln in out.splitlines() if "::" in ln]
    assert len(ids) > 5000, out[-500:]
    keys = {x.split_key(i) for i in ids}
    assert None not in keys
    assert 80 <= len(keys) <= 400, len(keys)


# --------------------------------------------------------------------------- real xdist: the groups stay together


def _project(tmp_path: Path) -> Path:
    """A throwaway project: three files, one gate-style shared group between a.py and b.py, plus the plugin."""
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -p no:cacheprovider\n")
    (tmp_path / "conftest.py").write_text(textwrap.dedent(f"""
        import os, sys
        sys.path.insert(0, {str(REPO)!r})
        from tests import xdist_ivg as x
        x.apply_worker_namespace(os.environ)

        def pytest_configure(config):
            x.register(config, groups_of=lambda path: {{"a.py": {{"g"}}, "b.py": {{"g"}}}}.get(path.name, set()),
                       make=lambda ns: None, drop=lambda ns: True, scan_root=config.rootpath)
    """))
    body = "import os\n\ndef test_{n}_{i}():\n    open(os.environ['LOGDIR'] + '/' + os.environ['PYTEST_XDIST_WORKER'] + '-{f}-{i}', 'w').write(os.environ['IVG_NAMESPACE'])\n"
    for name in ("a", "b", "c"):
        (tmp_path / f"{name}.py").write_text("")
        (tmp_path / f"test_{name}.py").write_text("".join(body.format(n=name, i=i, f=name) for i in range(6)))
    return tmp_path


def _glue(tmp_path):
    # a.py / b.py are the gate-group carriers: the test files read as test_a.py / test_b.py, so name them that
    (tmp_path / "conftest.py").write_text((tmp_path / "conftest.py").read_text().replace('"a.py"', '"test_a.py"').replace(
        '"b.py"', '"test_b.py"'))


def test_under_real_xdist_a_file_and_its_gate_group_stay_on_one_worker_and_workers_get_distinct_namespaces(tmp_path):
    proj = _project(tmp_path)
    _glue(proj)
    logs = proj / "logs"
    logs.mkdir()
    env = {**__import__("os").environ, "LOGDIR": str(logs), x.ENABLE_VAR: "1"}
    env.pop("SKIP_IRIS_TESTS", None)
    res = subprocess.run([sys.executable, "-m", "pytest", "-n", "3", "--dist", "loadgroup", "-q", "test_a.py",
                          "test_b.py", "test_c.py"], cwd=proj, capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    by_file = {}
    ns_by_worker = {}
    for p in logs.iterdir():
        worker, f, _ = p.name.split("-")
        by_file.setdefault(f, set()).add(worker)
        ns_by_worker.setdefault(worker, set()).add(p.read_text())
    assert all(len(w) == 1 for w in by_file.values()), by_file  # no file is split across workers
    assert by_file["a"] == by_file["b"], by_file  # the gate group's two files share one
    assert all(len(v) == 1 for v in ns_by_worker.values()), ns_by_worker
    assert len({next(iter(v)) for v in ns_by_worker.values()}) == len(ns_by_worker), ns_by_worker  # distinct
    assert {n for v in ns_by_worker.values() for n in v} <= {"IVG470W1", "IVG470W2", "IVG470W3"}


def test_mutation_without_loadgroup_the_same_project_splits_a_file(tmp_path):
    """The known-bad run: plain `--dist load` is refused by the controller, so the split cannot happen silently."""
    proj = _project(tmp_path)
    _glue(proj)
    logs = proj / "logs"
    logs.mkdir()
    env = {**__import__("os").environ, "LOGDIR": str(logs), x.ENABLE_VAR: "1"}
    res = subprocess.run([sys.executable, "-m", "pytest", "-n", "3", "--dist", "load", "-q", "test_a.py"], cwd=proj,
                         capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode != 0
    assert "loadgroup" in res.stdout + res.stderr
    assert not list(logs.iterdir()), "no test ran"


# --------------------------------------------------------------------------- the isolation cases run first


ISO = "test_480_xdist_namespace_isolation_e2e.py"
ISO_CASE = f"tests/e2e/{ISO}::test_a_worker_sees_only_its_own_namespace"


def test_each_isolation_case_is_its_own_unit_and_goes_first():
    assert x.group_for(f"{ISO_CASE}[w3]", f"tests/e2e/{ISO}", set(), {}, "") == "first:isolation#w3"
    assert x.group_for(f"{ISO_CASE}[w4]", f"tests/e2e/{ISO}", set(), {}, "") == "first:isolation#w4"


def test_the_real_isolation_file_has_cases_for_more_workers_than_a_run_will_have():
    out = subprocess.run(
        [sys.executable, "-m", "pytest", f"tests/e2e/{ISO}", "--collect-only", "-q", "-p", "no:cacheprovider",
         "-o", "addopts=", "-m", "not perf"], cwd=REPO, capture_output=True, text=True, timeout=300,
        env={**os.environ, "SKIP_IRIS_TESTS": "true", "DOCKER_HOST": "unix:///nonexistent/x.sock"},
    ).stdout
    ids = [ln for ln in out.splitlines() if "::" in ln]
    assert len(ids) >= 12, out[-400:]
    assert len({x.group_for(i, i.split("::")[0], set(), {}, "") for i in ids}) == len(ids)


_FIRST_CONFTEST = """
import os, sys
sys.path.insert(0, {repo!r})
from tests import xdist_ivg as x
x.apply_worker_namespace(os.environ)

def pytest_configure(config):
    x.register(config, groups_of=lambda path: set(), make=lambda ns: None, drop=lambda ns: True,
               scan_root=config.rootpath)
"""
_LOGGING_TEST = (
    "import os, time\n\n"
    "def test_{n}_{i}():\n"
    "    name = str(time.time_ns()) + '.' + os.environ['PYTEST_XDIST_WORKER'] + '.{f}'\n"
    "    open(os.environ['LOGDIR'] + '/' + name, 'w').write('x')\n"
    "    time.sleep(0.05)\n")


def _first_project(tmp_path: Path) -> Path:
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -p no:cacheprovider\n")
    (tmp_path / "conftest.py").write_text(_FIRST_CONFTEST.format(repo=str(REPO)))
    for name in ("big1", "big2", "big3", "big4"):  # a size-sorted queue starts with these
        (tmp_path / f"test_{name}.py").write_text("".join(_LOGGING_TEST.format(n=name, i=i, f=name) for i in range(8)))
    (tmp_path / ISO).write_text(
        "import os, time\nimport pytest\n\n@pytest.mark.parametrize('case', ['w0', 'w1', 'w2', 'w3', 'w4', 'w5'])\n"
        "def test_a_worker_sees_only_its_own_namespace(case):\n"
        "    name = str(time.time_ns()) + '.' + os.environ['PYTEST_XDIST_WORKER'] + '.iso'\n"
        "    open(os.environ['LOGDIR'] + '/' + name, 'w').write(case)\n"
        "    time.sleep(0.05)\n")
    return tmp_path


def test_under_real_xdist_every_worker_starts_with_an_isolation_case(tmp_path):
    proj = _first_project(tmp_path)
    logs = proj / "logs"
    logs.mkdir()
    env = {**os.environ, "LOGDIR": str(logs), x.ENABLE_VAR: "1"}
    res = subprocess.run([sys.executable, "-m", "pytest", "-n", "3", "--dist", "loadgroup", "-q", "."], cwd=proj,
                         capture_output=True, text=True, env=env, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    first = {}
    for p in sorted(logs.iterdir(), key=lambda q: int(q.name.split(".")[0])):
        _, worker, f = p.name.split(".")
        first.setdefault(worker, f)
    assert len(first) == 3 and set(first.values()) == {"iso"}, first


# --------------------------------------------------------------------------- every worker must collect the same ids


def _collect_ids(seed: str):
    return subprocess.Popen(
        [sys.executable, "-m", "pytest", "tests/e2e", "--collect-only", "-q", "-p", "no:cacheprovider", "-o", "addopts=",
         "-m", "not perf"], cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        env={**os.environ, "SKIP_IRIS_TESTS": "true", "DOCKER_HOST": "unix:///nonexistent/x.sock",
             "PYTHONHASHSEED": seed, "PYTEST_XDIST_TESTRUNUID": "one-run"})  # what every worker of a run has


def test_two_separate_collections_of_the_e2e_tree_give_the_same_ids():
    """pytest-xdist aborts the run ("Different tests were collected between gw0 and gw1") when a test id holds a value
    drawn at import: a uuid, a time, a set's order. test_lone_label_count_e2e.py named its graph with a uuid."""
    a, b = _collect_ids("1"), _collect_ids("2")
    ids_a = [ln for ln in a.communicate(timeout=600)[0].splitlines() if "::" in ln]
    ids_b = [ln for ln in b.communicate(timeout=600)[0].splitlines() if "::" in ln]
    assert len(ids_a) > 10000
    differ = sorted({i.split("::")[0] for i in set(ids_a) ^ set(ids_b)})
    assert not differ, f"collected differently in two processes (an xdist run would abort): {differ}"
    assert ids_a == ids_b, "same ids, different order: xdist compares the list in order"


def test_a_unit_run_under_xdist_with_no_container_skips_the_live_tests_instead_of_erroring():
    """The CI shape (SKIP_IRIS_TESTS=true, no Docker daemon) under -n: the live-container fixtures must skip, not raise.

    The first version of the namespace guard ran before `arno_iris_connection` looked for its container, so every live
    test in tests/unit errored under -n (12 errors on the first timed unit run)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "IVG_"))}
    env.update({"SKIP_IRIS_TESTS": "true", "DOCKER_HOST": "unix:///nonexistent/guard.sock"})
    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-n", "2", "-q", "-p", "no:cacheprovider", "-rs",
         "tests/unit/test_structural_guard_e2e.py"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-1000:]
    assert " skipped" in res.stdout and "error" not in res.stdout.lower()
