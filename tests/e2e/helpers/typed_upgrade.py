"""Spec 266 US5: namespaces an older IVG release wrote, what 4.8.0 reads in them, and a whole-namespace snapshot.

An upgrade test starts from what a release itself wrote (TESTING_POLICY: legacy installs are built from frozen DDL or
real old releases). So each namespace here is built by that release's own code from a worktree of its tag
(``scripts/fixtures/build_release_namespace.py``: its ``initialize_schema()`` and seed), and the value fixture
(``tests/fixtures/typed_values.py``) is written through that release's ``create_node`` and ``create_edge``
(:func:`write_values`).

FR-011 and FR-017 hold 4.9.0 to the reading 4.8.0's ``RETURN x.p`` gives, so the expected answers are 4.8.0's own:
the released 4.8.0 wheel (``tests/e2e/helpers/legacy_480.py``) brings the namespace to 4.8.0 the way an operator did
(:func:`upgrade_480`: its ``initialize_schema()``, and ``upgrade_to_4_0_0()`` for a 2.x or 3.x install) and reads every
value (:func:`read_480`) before 4.9.0 touches the namespace. Nothing expected is taken from 4.9.0.

    from tests.e2e.helpers import typed_upgrade as tu
    tu.build("v3.2.0", ns)
    written = tu.write_values("v3.2.0", ns, "u5")
    tu.upgrade_480(ns, pre_400=True)
    before = tu.read_480(ns, "u5")          # {"node": {case: answer}, "rel": {case: answer}}
"""

from __future__ import annotations

import hashlib
import math
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from tests.e2e.helpers import legacy_480

REPO = Path(__file__).resolve().parents[3]
#: the releases an upgrade starts from: a 2.x and a 3.x install, the last 4.7.x and 4.8.0
RELEASES = ("v2.20.0", "v3.2.0", "v4.7.2", "v4.8.0")
#: the installs whose upgrade also runs ``upgrade_to_4_0_0()``
PRE_400 = ("v2.20.0", "v3.2.0")
#: the seed's vector width (generate_old_snapshot.EMBEDDING_DIM)
DIM = 8
LABEL = "T266U5"
REL = "T266U5R"
#: the pre-4.1.0 boolean spellings (FR-012), written as strings by every release (a 2.x or 3.x release also writes a
#: boolean as ``str(v)``, ``'True'``/``'False'``)
SPELLINGS = {"sp_1": "1", "sp_0": "0", "sp_True": "True", "sp_False": "False"}


def _builder():
    path = str(REPO / "scripts" / "fixtures")
    if path not in sys.path:
        sys.path.insert(0, path)
    import build_release_namespace

    return build_release_namespace


def build(tag: str, ns: str) -> dict:
    """`ns` dropped, created and set up by `tag`'s own code, with the seed (``build_release_namespace.build``)."""
    return _builder().build(tag, ns)


def cases() -> Dict[str, Any]:
    """The value fixture and the pre-4.1.0 spellings, ``{case id: value}``."""
    from tests.fixtures.typed_values import CASES

    out = {c.id: c.value for c in CASES}
    out.update(SPELLINGS)
    return out


def node_id(prefix: str, case: str) -> str:
    return f"{prefix}n_{case}"


def rel_ids(prefix: str, case: str):
    return f"{prefix}a_{case}", f"{prefix}b_{case}"


def write_values(tag: str, ns: str, prefix: str, values: Optional[Dict[str, Any]] = None) -> dict:
    """Every case written by `tag`'s own ``create_node`` (property ``p`` of node :func:`node_id`) and ``create_edge``
    (qualifier ``p`` of ``a -[:T266U5R]-> b``, :func:`rel_ids`). Answers ``{"node"|"rel": {case: error or None}}``: what
    the release refused is part of the namespace it left."""
    values = cases() if values is None else values
    return _builder().run_values(tag, ns, prefix, {k: legacy_480.encode(v) for k, v in values.items()},
                                 label=LABEL, rel=REL)


_ENCODE = """
import math
def encode(v):
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return {"$f": repr(v)}
    if isinstance(v, (list, tuple)):
        return [encode(x) for x in v]
    if isinstance(v, dict):
        return {"$m": {k: encode(x) for k, x in v.items()}}
    return {"$other": type(v).__name__ + ":" + str(v)}
"""

_UPGRADE_480 = legacy_480._CONNECT + """
from iris_vector_graph.migrations import upgrade_to_4_0_0
IRISGraphEngine(conn, embedding_dimension=payload["dim"]).initialize_schema()
blocked = []
if payload["pre_400"]:
    report = upgrade_to_4_0_0(conn)
    blocked = [f"{s.name}: {s.blocked_because}" for s in report.steps if s.blocked]
    IRISGraphEngine(conn, embedding_dimension=payload["dim"]).initialize_schema()
conn.close()
print(json.dumps({"blocked": blocked}))
"""

#: one query per case, so that a value 4.8.0 cannot read fails its own case and not the rest
_READ = """
def read_all(eng, prefix, label, rel, ids):
    out = {"node": {}, "rel": {}}
    for case in ids:
        for store, q, nid in (
            ("node", f"MATCH (n:{label} {{node_id: $id}}) RETURN n.p", f"{prefix}n_{case}"),
            ("rel", f"MATCH (a:{label} {{node_id: $id}})-[r:{rel}]->(b) RETURN r.p", f"{prefix}a_{case}"),
        ):
            try:
                rows = eng.execute_cypher(q, {"id": nid}, raise_on_error=True).rows
                out[store][case] = {"rows": [[encode(v) for v in row] for row in rows]}
            except Exception as ex:
                try:
                    eng.conn.rollback()
                except Exception:
                    pass
                out[store][case] = {"error": f"{type(ex).__name__}: {ex}"[:300]}
    return out
"""

_READ_480 = legacy_480._CONNECT + _ENCODE + _READ + """
eng = IRISGraphEngine(conn, embedding_dimension=payload["dim"])
out = read_all(eng, payload["prefix"], payload["label"], payload["rel"], payload["ids"])
conn.close()
print(json.dumps(out))
"""


def upgrade_480(ns: str, *, pre_400: bool) -> dict:
    """The 4.8.0 wheel's upgrade of `ns`: ``initialize_schema()``, and for a 2.x or 3.x install ``upgrade_to_4_0_0()``
    and ``initialize_schema()`` again. Answers ``{"blocked": [...]}``, the 4.0.0 steps that could not run."""
    return legacy_480._run(_UPGRADE_480, {"ns": ns, "port": legacy_480.PORT, "dim": DIM, "pre_400": pre_400})


def read_480(ns: str, prefix: str, ids: Optional[Iterable[str]] = None) -> dict:
    """4.8.0's ``RETURN n.p`` and ``RETURN r.p`` of every case: ``{"node"|"rel": {case: {"rows"} or {"error"}}}``,
    values decoded."""
    ids = list(cases()) if ids is None else list(ids)
    got = legacy_480._run(_READ_480, {"ns": ns, "port": legacy_480.PORT, "dim": DIM, "prefix": prefix,
                                      "label": LABEL, "rel": REL, "ids": ids})
    return {store: {case: _decoded(ans) for case, ans in by.items()} for store, by in got.items()}


def read_490(engine, prefix: str, ids: Optional[Iterable[str]] = None) -> dict:
    """The same reads through a 4.9.0 engine (this checkout), in the same shape as :func:`read_480`."""
    ids = list(cases()) if ids is None else list(ids)
    scope: Dict[str, Any] = {}
    exec(_ENCODE + _READ, scope)  # the very code the 4.8.0 child runs
    got = scope["read_all"](engine, prefix, LABEL, REL, ids)
    return {store: {case: _decoded(ans) for case, ans in by.items()} for store, by in got.items()}


def _decoded(answer: dict) -> dict:
    if "rows" in answer:
        return {"rows": [[decode(v) for v in row] for row in answer["rows"]]}
    return answer


def decode(v: Any) -> Any:
    if isinstance(v, list):
        return [decode(x) for x in v]
    if isinstance(v, dict):
        if "$f" in v:
            return float(v["$f"])
        if "$other" in v:
            return ("other", v["$other"])
        return {k: decode(x) for k, x in v["$m"].items()}
    return v


#: The one pre-upgrade value 4.9.0 reads otherwise than 4.8.0 did: a relationship ``-0.0`` (stored as the JSON
#: ``-0.0``), which 4.8.0 read as ``0.0`` and 4.9.0 reads as written. The same kind and an equal number.
SIGN_KEPT = {("rel", "float_neg0")}


def same_as_480(store: str, case: str, got: Any, want: Any) -> bool:
    """:func:`same` for rows 4.9.0 read (`got`) and rows 4.8.0 read (`want`); in :data:`SIGN_KEPT`'s case 4.8.0's
    ``0.0`` may also be 4.9.0's ``-0.0``."""
    if (store, case) in SIGN_KEPT and same(want, [[0.0]]) and same(got, [[-0.0]]):
        return True
    return same(got, want)


def same(a: Any, b: Any) -> bool:
    """`a` and `b` are the same openCypher value: the same Python type (a bool is no integer), NaN equal to NaN,
    ``-0.0`` apart from ``0.0``, lists and maps element by element."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


# ------------------------------------------------------------------------------------------- whole-namespace snapshot

#: IVG's globals beyond ns262.IVG_GLOBALS that setup or typed storage write
TYPED_GLOBALS = ("^IVG.PropType", "^IVG.QualType", "^IVG.EdgePropType", "^IVG.Typed", "^IVG.GraphMode",
                 "^IVG.Schema", "^IVG.RoutineRecord")


def _table_digest(conn, schema: str, table: str) -> str:
    """sha256 of every row of `schema.table`, each as text, in sorted order."""
    from tests.e2e import ns262

    h = hashlib.sha256()
    for row in sorted(repr(tuple(str(v) for v in r)) for r in ns262.rows(conn, f'SELECT * FROM "{schema}"."{table}"')):
        h.update(row.encode())
    return h.hexdigest()


def whole_snapshot(conn) -> dict:
    """What a dry run must leave as it found it: ``ns262.deep_snapshot`` (schemas, tables, routines, classes, row
    counts, IVG's globals) plus the rows of every Graph_KG table, each Graph.KG class's compile time, the triggers on
    every table, and the type-marker and state globals."""
    from tests.e2e import ns262

    snap = ns262.deep_snapshot(conn)
    nat = ns262.native(conn)
    snap["typed_globals"] = {g: ns262.global_digest(nat, g) for g in TYPED_GLOBALS}
    snap["graph_kg_rows"] = {t: _table_digest(conn, s, t) for s, t in snap["tables"] if s == "Graph_KG"}
    snap["class_times"] = sorted(
        (str(i), str(t)) for i, t in ns262.rows(
            conn, "SELECT ID, TimeChanged FROM %Dictionary.CompiledClass WHERE ID %STARTSWITH 'Graph.KG'"))
    snap["triggers"] = sorted(
        (str(c), str(n)) for c, n in ns262.rows(
            conn, "SELECT parent, Name FROM %Dictionary.TriggerDefinition WHERE parent %STARTSWITH 'Graph'"))
    return snap


def diff(before: dict, after: dict) -> dict:
    """The parts of two snapshots that differ, ``{part: (before, after)}``; nested maps by key."""
    out = {}
    for k in set(before) | set(after):
        b, a = before.get(k), after.get(k)
        if isinstance(b, dict) and isinstance(a, dict):
            sub = {kk: (b.get(kk), a.get(kk)) for kk in set(b) | set(a) if b.get(kk) != a.get(kk)}
            if sub:
                out[k] = sub
        elif b != a:
            out[k] = (b, a)
    return out
