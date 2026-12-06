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
import uuid
import warnings
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set

import pytest

ENABLE_VAR = "IVG_XDIST_NAMESPACES"
PREFIX_VAR = "IVG_XDIST_NS_PREFIX"
RUN_ID_VAR = "IVG_GATE_RUN_ID"
KEEP_VAR = "IVG_GATE_KEEP_NAMESPACES"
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

    def pytest_sessionfinish(self, session):
        if not hasattr(session.config, "workerinput"):
            failed = self.controller.finish()
            if failed:
                warnings.warn(f"could not drop the worker namespaces {failed}", stacklevel=1)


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
