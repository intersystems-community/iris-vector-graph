"""4.9.0: parallel E2E under pytest-xdist, one scratch namespace per worker.

Switch: `IVG_XDIST_NAMESPACES=1` (scripts/dev/e2e_parallel.sh sets it). Off, `-n` still works for the unit suite, and
an E2E run under xdist is refused where it connects (`require_own_namespace`), never run in a namespace the workers
share.

What each process does:

controller   makes IVG470W1..IVG470Wn (one per worker; `make_scratch_namespace`, IVG installed from this checkout) and a
             run id the gate's names are built from, and drops them at the end (`XdistController`); it makes the
             gate's per-group namespaces once, when the first worker has collected, instead of once per worker
             (`tests/e2e/gate.py`, role "controller").
worker       `apply_worker_namespace` puts its own name in IVG_NAMESPACE before tests/conftest.py reads it. The
             gate's namespace groups are not made again, only checked (role "worker").
scheduling   every item is put in an `xdist_group`, so `--dist loadgroup` keeps together what shares state:
             a file; the files that share a gate group (a connected set, `components`); the FHIR files (the one
             IVGFHIR namespace); the files that create users, roles or call docker (the whole container, `global`).
             One huge file, the algorithm oracle, is split by (mode, seed): each seed erases and reloads its own graph.

Namespace names and the prefix rules are the ones scripts/dev/make_scratch_namespace.py enforces: upper case, starting
IVG262/IVG460/IVG463/IVG470, so nothing outside the scratch space can be made or dropped.
"""

from __future__ import annotations

import os
import re
import sys
import uuid
import warnings
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set

import pytest

ENABLE_VAR = "IVG_XDIST_NAMESPACES"
PREFIX_VAR = "IVG_XDIST_NS_PREFIX"
RUN_ID_VAR = "IVG_GATE_RUN_ID"
KEEP_VAR = "IVG_GATE_KEEP_NAMESPACES"
#: Set by the controller: how many workers, so the gate makes one primary namespace per worker (tests/e2e/gate.py
#: PER_WORKER).
WORKERS_VAR = "IVG_XDIST_WORKERS"
#: A file the controller creates once every namespace of the parallel phase is made, before the first test runs:
#: scripts/dev/e2e_parallel.sh starts the crosstype slices only then, so no namespace is made while they run.
READY_VAR = "IVG_XDIST_READY_FILE"
DEFAULT_PREFIX = "IVG470W"
_ALLOWED = ("IVG262", "IVG460", "IVG463", "IVG470")


class IsolationSetupError(RuntimeError):
    """The run cannot give its workers namespaces of their own: say why and stop."""


# --------------------------------------------------------------------------- a worker's namespace


def worker_number(environ) -> Optional[int]:
    """1 for gw0, 2 for gw1 ...; None outside an xdist worker (the controller's id is `master`)."""
    wid = environ.get("PYTEST_XDIST_WORKER")
    if not wid or wid == "master":
        return None
    m = re.fullmatch(r"gw(\d+)", wid)
    if not m:
        raise ValueError(f"unrecognised PYTEST_XDIST_WORKER {wid!r}; expected gw<N>")
    return int(m.group(1)) + 1


def _prefix(environ) -> str:
    prefix = (environ.get(PREFIX_VAR) or DEFAULT_PREFIX).strip()
    if not prefix or prefix != prefix.upper() or not prefix.startswith(_ALLOWED):
        raise ValueError(
            f"{PREFIX_VAR}={prefix!r}: an upper-case name starting {'/'.join(_ALLOWED)}, which "
            "scripts/dev/make_scratch_namespace.py may make and drop")
    return prefix


def namespaces_for(n: int, environ) -> List[str]:
    prefix = _prefix(environ)
    return [f"{prefix}{i}" for i in range(1, n + 1)]


def worker_namespace(environ) -> Optional[str]:
    """This worker's namespace when per-worker namespaces are on; None otherwise (controller, serial run, off)."""
    if environ.get(ENABLE_VAR) != "1":
        return None
    n = worker_number(environ)
    return None if n is None else f"{_prefix(environ)}{n}"


def apply_worker_namespace(environ) -> Optional[str]:
    """Called before tests/conftest.py reads IVG_NAMESPACE: a worker's own name replaces the caller's."""
    ns = worker_namespace(environ)
    if ns is not None:
        environ["IVG_NAMESPACE"] = ns
    return ns


def require_own_namespace(environ, namespace: str) -> None:
    """Raise when this process is an xdist worker and `namespace` is not the one it owns."""
    n = worker_number(environ)
    if n is None:
        return
    if environ.get(ENABLE_VAR) != "1":
        raise RuntimeError(
            f"pytest-xdist workers would share the namespace {namespace}; run through scripts/dev/e2e_parallel.sh or "
            f"set {ENABLE_VAR}=1 with --dist loadgroup, so each worker gets one of its own")
    own = worker_namespace(environ)
    if namespace.upper() != own:
        raise RuntimeError(f"worker {environ.get('PYTEST_XDIST_WORKER')} owns {own} and was about to use {namespace}; "
                           "two workers must never share a namespace")


# --------------------------------------------------------------------------- the controller


def _default_make(ns: str) -> None:
    from tests.e2e import gate

    gate.default_setup("graph_kg", ns)


def _default_drop(ns: str) -> bool:
    from tests.e2e import gate

    return gate.default_drop(ns)


class XdistController:
    """Makes and drops the per-worker namespaces. `make` and `drop` are replaceable for the unit tests."""

    def __init__(self, env=None, make: Callable[[str], None] = _default_make,
                 drop: Callable[[str], bool] = _default_drop):
        self.env = os.environ if env is None else env
        self._make, self._drop = make, drop
        self.made: List[str] = []
        self.active = False

    def start(self, config) -> None:
        if self.env.get(ENABLE_VAR) != "1" or hasattr(config, "workerinput"):
            return
        n = getattr(config.option, "numprocesses", None)
        if not n:  # None or 0: a serial run
            return
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise IsolationSetupError(f"-n {n!r}: give a positive integer, so one namespace is made per worker")
        dist = getattr(config.option, "dist", None)
        if dist != "loadgroup":
            raise IsolationSetupError(
                f"--dist {dist}: use --dist loadgroup, which keeps the tests of one group on one worker (a file, a "
                "gate group, the FHIR namespace); another mode splits a file across namespaces")
        self.active = True
        self.env.setdefault(RUN_ID_VAR, uuid.uuid4().hex[:4].upper())
        self.env[WORKERS_VAR] = str(n)
        if self.env.get("SKIP_IRIS_TESTS", "false").lower() == "true":
            return  # every IRIS test skips: no container to make them on (the gate's own rule, tests/e2e/gate.py)
        for ns in namespaces_for(n, self.env):
            try:
                self._make(ns)
            except Exception as exc:  # noqa: BLE001 - reported with the namespace, after the others are dropped
                self.finish()
                raise IsolationSetupError(f"could not make {ns}: {type(exc).__name__}: {exc}") from exc
            self.made.append(ns)

    def finish(self) -> List[str]:
        """Drop what this run made (unless IVG_GATE_KEEP_NAMESPACES=1); the names it could not drop."""
        if self.env.get(KEEP_VAR) == "1":
            return []
        failed = []
        for ns in self.made:
            try:
                if not self._drop(ns):
                    failed.append(ns)
            except Exception:  # noqa: BLE001
                failed.append(ns)
        self.made = []
        return failed


# --------------------------------------------------------------------------- which worker a file runs on

#: Files that read or reset the one FHIR-capable namespace (tests/e2e/fhir_conftest.py: IVGFHIR, emptied each session).
_FHIR = re.compile(r"fhir_conn|fhir_engine|fhir_loader|genomics_loaded|synthea_loaded|_fhir_session|fhir_conftest|"
                   r"IVGFHIR|IVG_NS_IVGFHIR")
#: Files that create users, roles or web applications, or call docker: they act on the whole container.
_GLOBAL = re.compile(r"Security\.|CREATE\s+USER|CREATE\s+ROLE|\bmake_user\b|\bmake_role\b|drop_users_and_roles|"
                     r"[\"']docker[\"']|\bdocker\(|\b_docker\(|\bdocker_")


def container_wide_kind(source: str) -> Optional[str]:
    kinds = []
    if _FHIR.search(source):
        kinds.append("fhir")
    if _GLOBAL.search(source):
        kinds.append("global")
    return "+".join(kinds) or None


def _kind_members(kind: Optional[str]) -> Set[str]:
    return {"@" + k for k in (kind or "").split("+") if k}


def _label(members: Set[str]) -> str:
    if all(m.startswith("@") for m in members):
        return "serial:" + "+".join(sorted(m[1:] for m in members))
    return "gate:" + "+".join(sorted(members))


def components(file_groups: Dict[str, Set[str]]) -> Dict[str, str]:
    """{group name: label of the connected set it belongs to}. Two groups one file needs are one set: that file runs
    in both namespaces, so nothing else may be in either at the same time."""
    parent: Dict[str, str] = {}

    def find(a: str) -> str:
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for groups in file_groups.values():
        names = sorted(groups)
        for g in names:
            find(g)
        for g in names[1:]:
            parent[find(g)] = find(names[0])
    members: Dict[str, Set[str]] = {}
    for g in list(parent):
        members.setdefault(find(g), set()).add(g)
    out = {}
    for ms in members.values():
        label = _label(ms)
        for m in ms:
            out[m] = label
    return out


#: Files to split into work units, and the part of an item's id that names its unit: (name, pattern, first). `first`: the
#: units go to the head of the queue, so each worker starts with one (the isolation cases must meet each other).
_MODES = ("arno", "no_arno")


def _oracle_key(nodeid: str) -> Optional[str]:
    """`mode-graph` of an oracle id. `[arno-seed0-20]`, `[no_arno-bipartite_scc-both-classical]`: the mode, then the
    seed or periodic family; pytest 8 writes some ids of the same file graph first (`[seed0-arno-20]`), so the mode
    is looked for in either of the first two places. A test with no graph fixture keys on its mode and first
    parameter, which is a unit of its own."""
    m = re.search(r"\[([^\]]*)\]$", nodeid)
    if not m:
        return None
    parts = m.group(1).split("-")
    if parts[0] in _MODES and len(parts) > 1:
        return f"{parts[0]}-{parts[1]}"
    if len(parts) > 1 and parts[1] in _MODES:
        return f"{parts[1]}-{parts[0]}"
    return None


def _isolation_key(nodeid: str) -> Optional[str]:
    m = re.search(r"\[(w\d+)\]", nodeid)
    return m.group(1) if m else None


_SPLIT: Dict[str, tuple] = {
    "test_460_r306_algorithm_oracle_e2e.py": ("r306", _oracle_key, False),
    "test_480_xdist_namespace_isolation_e2e.py": ("isolation", _isolation_key, True),
}
FIRST_PREFIX = "first:"


def _split(nodeid: str):
    path = nodeid.split("::", 1)[0]
    rule = _SPLIT.get(path.rsplit("/", 1)[-1])
    if rule is None:
        return None
    name, key_of, first = rule
    key = key_of(nodeid)
    if key is None:
        raise ValueError(f"{name}: no unit key in the id {nodeid!r}; fix tests/xdist_ivg.py _SPLIT")
    return name, key, first


def split_key(nodeid: str) -> Optional[str]:
    found = _split(nodeid)
    return None if found is None else found[1]


def group_for(nodeid: str, path: str, groups: Iterable[str], comps: Dict[str, str], kind: Optional[str]) -> str:
    """The xdist_group of one item. `groups`: the gate groups its file needs that this run did not name itself."""
    members = set(groups) | _kind_members(kind)
    if members:
        labels = {comps[m] for m in members if m in comps}
        if len(labels) > 1:
            raise ValueError(f"{path}: groups {sorted(members)} are in different sets {sorted(labels)}")
        return labels.pop() if labels else _label(members)
    found = _split(nodeid)
    if found is None:
        return f"file:{path}"
    name, key, first = found
    return f"{FIRST_PREFIX}{name}#{key}" if first else f"file:{path}#{key}"


class XdistPlugin:
    """Registered by `register`: puts every item in its group and drops the controller's namespaces at the end."""

    def __init__(self, controller: XdistController, groups_of: Callable[[Path], Set[str]], scan_root: Path,
                 on_collected: Optional[Callable[[Iterable[str]], None]] = None, active: bool = False,
                 base: Optional[Path] = None):
        self.controller = controller
        self._groups_of = groups_of
        self._root = Path(scan_root)
        self._base = Path(base) if base is not None else self._root
        self._on_collected = on_collected
        self.active = active
        self._file: Dict[Path, tuple] = {}
        self._comps: Optional[Dict[str, str]] = None

    def _info(self, path: Path) -> tuple:
        path = Path(path)
        if path not in self._file:
            kind = container_wide_kind(path.read_text(errors="replace")) if path.suffix == ".py" else None
            self._file[path] = (set(self._groups_of(path)), kind)
        return self._file[path]

    def _components(self) -> Dict[str, str]:
        if self._comps is None:
            fg = {}
            for p in sorted(self._root.rglob("test_*.py")):
                groups, kind = self._info(p)
                fg[str(p)] = groups | _kind_members(kind)
            self._comps = components(fg)
        return self._comps

    def scope_of(self, nodeid: str) -> str:
        """The work unit a test id belongs to: everything with the same scope runs on one worker, in order."""
        rel = nodeid.split("::", 1)[0]
        groups, kind = self._info(self._base / rel)
        return group_for(nodeid, rel, groups, self._components(), kind)

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_make_scheduler(self, config, log):
        """Our own scheduling by `scope_of`. xdist's `--dist loadgroup` reads an `xdist_group` mark through a private
        attribute (`item._nodeid`) that pytest 9.2 no longer reads, so with pytest 9.2.0 and xdist 3.8.0 it groups
        nothing and says nothing; a scheduler over the ids the workers report does not depend on that."""
        if not self.active:
            return None
        from xdist.scheduler import LoadScopeScheduling

        plugin = self

        class _Scheduling(LoadScopeScheduling):
            def _split_scope(self, nodeid: str) -> str:
                return plugin.scope_of(nodeid)

            def _assign_work_unit(self, node):
                # the first-wave units (FIRST_PREFIX) are taken before the size-sorted rest
                for scope in list(self.workqueue):
                    if scope.startswith(FIRST_PREFIX):
                        self.workqueue.move_to_end(scope, last=False)
                        break
                super()._assign_work_unit(node)

        return _Scheduling(config, log)

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node, ids):  # controller; xdist adds the hook spec
        if self._on_collected is not None:
            cb, self._on_collected = self._on_collected, None  # once: the first worker's list is every worker's
            cb(ids)
            ready = self.controller.env.get(READY_VAR)
            if ready:  # every namespace of this phase is made: the worker namespaces at start, the gate's just now
                Path(ready).write_text("ready\n")

    def pytest_collection_modifyitems(self, session, config, items):
        """A worker with a namespace of its own refuses a file that makes or drops namespaces: creating or deleting
        one closes other processes' connections to the instance (the release-host run, 2026-12-06), so those files run
        serially after the parallel phase (scripts/dev/e2e_parallel.sh)."""
        if worker_namespace(self.controller.env) is None:
            return
        found = sorted({str(Path(str(it.path)).relative_to(self._base)) for it in items
                        if self._makes_namespaces(Path(str(it.path)))})
        if found:
            raise pytest.UsageError(
                "these files make or drop namespaces, which closes the other workers' connections; run them "
                "serially (scripts/dev/e2e_parallel.sh does, after the workers): " + " ".join(found))

    def _makes_namespaces(self, path: Path) -> bool:
        if path.suffix != ".py" or not path.name.startswith("test_"):
            return False
        from tests.e2e import gate

        src = path.read_text(errors="replace")
        return makes_namespaces(src, gate.needs(src))  # every group it needs, the caller's too: it still makes them

    def pytest_sessionfinish(self, session):
        if not hasattr(session.config, "workerinput"):
            failed = self.controller.finish()
            if failed:
                warnings.warn(f"could not drop the worker namespaces {failed}", stacklevel=1)


# --------------------------------------------------------------------------- files that must run alone

#: Calls that create or delete a namespace. A docstring that names scripts/dev/make_scratch_namespace.py is not one,
#: and neither is ns460alt.make_namespace(), which makes its namespace only when it is missing (the gate made it).
_MAKES_NS = re.compile(
    r"build_release_namespace|\brecreate\(|\bmake_scratch_namespace\.(?:make|drop|recreate)\(|"
    r"\b_msn\(\)\.(?:make|drop|recreate)\(|Config\.Namespaces\)?\.(?:Create|Delete)\(|\b(?:make|drop)_namespace\((?!\))")


def makes_namespaces(source: str, groups: Iterable[str]) -> bool:
    """True for a file that creates or deletes a namespace while it runs: it calls one of _MAKES_NS, or it needs a
    name-only gate group (the gate hands it a name; the file makes and drops that namespace itself)."""
    from tests.e2e import gate

    return any(gate.GROUPS[g].kind == "name" for g in groups if g in gate.GROUPS) or bool(_MAKES_NS.search(source))


#: Files whose answer depends on what the files before them left in their namespace, and why. A worker's namespace
#: holds other files, or the same files in another order, than the serial gate's (release-host run 2, 2026-12-06).
ORDER_SENSITIVE = {
    "tests/e2e/test_460_r247_reader_hnsw_status_e2e.py":
        "reads 'no HNSW index' over every routed vector table of its namespace; a file that leaves one makes it fail",
    "tests/e2e/test_temporal_structural_optout_e2e.py":
        "asserts its snapshot carries a ledger, which only a namespace that earlier ledger tests wrote to holds",
}


#: Files that rebuild the IVG tables or state of the namespace they are given, and how. In a worker's own namespace
#: every file after them on that worker inherits it: gates 1 and 2 on fa515166 read numbers as text ('5' for 5) for the
#: rest of the run on the worker that ran test_227_migration, and on no other worker.
RESHAPES_NAMESPACE = {
    "tests/e2e/test_227_migration.py":
        "drops every Graph_KG table of its namespace and replays 3.2.0's frozen DDL",
    "tests/e2e/test_234_multigraph_storage_e2e.py":
        "its pre-234 downgrade drops rdf_edges' ekey and triggers and turns typed storage off",
    "tests/e2e/test_upgrade_snapshot_restore_e2e.py":
        "sets its namespace up at an old release's embedding width (rewidth) and restores that release's archive",
    "tests/e2e/test_230_ifind_helper_repair_e2e.py":
        "recompiles the Graph.KG package (CompilePackage ck-d), which drops kg_RRF_FUSE until it is declared again",
    "tests/e2e/test_235_lazy_fhir_tables_e2e.py":
        "drops its namespace's FHIR graph tables and runs setup without deploying the classes",
    "tests/e2e/test_upgrade_migrate_globals_e2e.py":
        "kills its namespace's ^KG and writes an old release's layout there for the migration to move",
    "tests/e2e/test_230_embedding_width_isolation.py":
        "narrows its namespace's embedding table (rewidth) and relies on a later test to widen it back",
    "tests/e2e/test_252_drifted_install_e2e.py":
        "drops its namespace's adjacency index idx_edges_adj and relies on teardown to declare it again",
    "tests/e2e/test_props_value_key_index_e2e.py":
        "drops rdf_props.val_key to build a pre-4.3 table, which leaves an empty storage slot in its namespace",
}


def serial_reason(rel: str, source: str, groups: Iterable[str]) -> Optional[str]:
    """Why the test file `rel` (relative to the repo) runs in the serial phase, or None: it makes or drops namespaces,
    it runs only in USER (a worker runs in a namespace of its own), it is ORDER_SENSITIVE, or it RESHAPES_NAMESPACE."""
    if makes_namespaces(source, groups):
        return "makes or drops namespaces"
    if "requires_user_namespace(" in source:
        return "runs only in USER"
    return ORDER_SENSITIVE.get(rel) or RESHAPES_NAMESPACE.get(rel)


def serial_files(repo: Path, paths: Iterable) -> List[str]:
    """The test files under `paths` (files, directories or node ids) that run serially after the workers
    (`serial_reason`), relative to `repo`, sorted: the ones scripts/dev/e2e_parallel.sh runs in its phase B."""
    from tests.e2e import gate

    repo = Path(repo)
    files: Set[Path] = set()
    for p in paths:
        path = Path(str(p).split("::", 1)[0])
        path = path if path.is_absolute() else repo / path
        if path.is_dir():
            files.update(path.rglob("test_*.py"))
        elif path.is_file():
            files.add(path)
    out = []
    for f in files:
        if not f.name.startswith("test_"):
            continue
        src = f.read_text(errors="replace")
        rel = str(f.resolve().relative_to(repo.resolve()))
        if serial_reason(rel, src, gate.needs(src)):
            out.append(rel)
    return sorted(out)


def run_namespaces(run_id: str, workers: int, environ) -> List[str]:
    """Every namespace a parallel phase with this run id and worker count may have made: the worker namespaces, each
    worker's own namespace of the per-worker gate groups, and the gate's names for the run."""
    from tests.e2e import gate

    plan = gate.GateNamespaces(Path(__file__).resolve().parents[1], run_id=run_id, env={}, available=lambda: True)
    names = namespaces_for(workers, environ)
    names += [plan.worker_name(g, k) for g in gate.PER_WORKER for k in range(1, workers + 1)]
    for ns in plan.names().values():
        if ns not in names:
            names.append(ns)
    return names


def drop_run(run_id: str, workers: int, environ, drop: Callable[[str], bool] = _default_drop) -> List[str]:
    """Drop every namespace of `run_namespaces` that exists (drop answers False for one that does not); the names it
    could not drop."""
    failed = []
    for ns in run_namespaces(run_id, workers, environ):
        try:
            drop(ns)
        except Exception:  # noqa: BLE001 - named in the list returned and printed by main
            failed.append(ns)
    return failed


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python -m tests.xdist_ivg")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sf = sub.add_parser("serial-files", help="the test files under the paths that make or drop namespaces")
    sf.add_argument("paths", nargs="*", default=["tests/e2e"])
    dr = sub.add_parser("drop-run", help="drop the namespaces of a parallel phase")
    dr.add_argument("--run-id", default=os.environ.get(RUN_ID_VAR))
    dr.add_argument("--workers", type=int, required=True)
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[1]
    if args.cmd == "serial-files":
        for f in serial_files(repo, args.paths):
            print(f)
        return 0
    if not args.run_id:
        parser.error(f"--run-id (or {RUN_ID_VAR}) names the run whose namespaces are dropped")
    failed = drop_run(args.run_id, args.workers, os.environ)
    for ns in failed:
        print(f"could not drop {ns}", file=sys.stderr)
    return 1 if failed else 0


def register(config, groups_of: Callable[[Path], Set[str]], make=_default_make, drop=_default_drop,
             scan_root: Optional[Path] = None, on_collected=None, env=None) -> XdistPlugin:
    """Called from tests/conftest.py's pytest_configure, before the gate plugin: the run id it shares is set here."""
    env = os.environ if env is None else env
    controller = XdistController(env=env, make=make, drop=drop)
    try:
        controller.start(config)
    except IsolationSetupError as exc:
        raise pytest.UsageError(str(exc)) from exc
    root = Path(str(config.rootpath))
    plugin = XdistPlugin(controller, groups_of, scan_root or (root / "tests" / "e2e"), on_collected=on_collected,
                         active=controller.active, base=root)
    config.pluginmanager.register(plugin, "ivg-xdist")
    return plugin


if __name__ == "__main__":
    sys.exit(main())
