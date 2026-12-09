"""Spec 266 T003: a namespace written by the released IVG 4.8.0 wheel, holding the value-kind fixture.

The 4.8.0 wheel from PyPI goes into a venv of its own, made on first use and reused after:

* ``IVG_VENV480`` when set;
* else ``~/.cache/ivg-bench/spec-266/venv480``.

Never under ``/tmp``. 4.8.0 runs in a child interpreter of that venv, started with ``-I`` (no ``PYTHONPATH``, no
current directory on the path), so it imports the wheel and never this checkout; the child checks that its
``iris_vector_graph`` comes from the venv and that the distribution is 4.8.0.

    from tests.e2e.helpers import legacy_480
    legacy_480.initialize_schema(ns)                    # 4.8.0's setup, classes from the wheel
    written = legacy_480.write_fixture(ns, prefix="t266a", graph=None)
    written["node"]["create_node"]["str_true"]           # {"id": ..., "error": None}

``write_fixture`` writes every case of ``tests/fixtures/typed_values.py`` through each 4.8.0 writer in
:data:`NODE_WRITERS` and :data:`EDGE_WRITERS`, one node or relationship per case, and answers what it wrote and what
4.8.0 refused (a refusal is recorded, not raised: what 4.8.0 cannot write is part of the legacy namespace).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

VERSION = "4.8.0"
DIST = "iris-vector-graph"
PORT = int(os.environ.get("IVG_PORT", "31972"))

#: The 4.8.0 node writers write_fixture drives (inventory 1a ids). Each writes the case value as property ``p``.
NODE_WRITERS = ("create_node", "store_node", "bulk_create_nodes", "cypher_create", "cypher_set")
#: The 4.8.0 relationship writers (inventory 1b ids), each writing qualifier ``p``.
EDGE_WRITERS = ("create_edge", "cypher_create_rel", "cypher_set_rel")
ROUTES = {"create_node": "N1", "store_node": "N2", "bulk_create_nodes": "N3", "cypher_create": "N16",
          "cypher_set": "N17", "create_edge": "E1", "cypher_create_rel": "E10", "cypher_set_rel": "E13"}


def venv_dir(version: str = VERSION) -> Path:
    """The venv of `version` (4.8.0 by default; spec 266 T050 also runs 4.7.2): ``IVG_VENV<digits>`` when set (e.g.
    ``IVG_VENV480``, ``IVG_VENV472``), else ``~/.cache/ivg-bench/spec-266/venv<digits>``."""
    digits = version.replace(".", "")
    if os.environ.get(f"IVG_VENV{digits}"):
        return Path(os.environ[f"IVG_VENV{digits}"]).expanduser()
    return Path.home() / ".cache" / "ivg-bench" / "spec-266" / f"venv{digits}"


def _python(venv: Path) -> Path:
    return venv / "bin" / "python"


_PROBE = """
import importlib.metadata as md, json, sys
from pathlib import Path
import iris_vector_graph
print(json.dumps({"version": md.version("iris-vector-graph"), "file": iris_vector_graph.__file__,
                  "prefix": sys.prefix}))
"""


def installed_version(venv: Optional[Path] = None) -> Optional[str]:
    """The iris-vector-graph version the venv imports, or None (no venv, nothing installed, or imported from
    outside the venv)."""
    venv = venv or venv_dir()
    py = _python(venv)
    if not py.is_file():
        return None
    out = subprocess.run([str(py), "-I", "-c", _PROBE], capture_output=True, text=True, cwd=str(venv), timeout=120)
    if out.returncode != 0:
        return None
    probe = json.loads(out.stdout.strip().splitlines()[-1])
    if not Path(probe["file"]).resolve().is_relative_to(venv.resolve()):
        return None
    return probe["version"]


def ensure_venv(venv: Optional[Path] = None, version: str = VERSION) -> Path:
    """The venv's python, with the `version` wheel (4.8.0 by default) installed from PyPI (made on first use)."""
    venv = venv or venv_dir(version)
    if installed_version(venv) == version:
        return _python(venv)
    if str(venv.resolve()).startswith(("/tmp", "/private/tmp")) or str(venv).startswith("/tmp"):
        raise RuntimeError(f"refusing a venv under /tmp ({venv}): it does not survive a reboot")
    venv.parent.mkdir(parents=True, exist_ok=True)
    if not _python(venv).is_file():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=600)
    subprocess.run([str(_python(venv)), "-I", "-m", "pip", "install", "--quiet", "--only-binary", DIST,
                    f"{DIST}=={version}"], check=True, cwd=str(venv), timeout=1800)
    got = installed_version(venv)
    if got != version:
        raise RuntimeError(f"{venv} imports iris-vector-graph {got!r} after installing {version}")
    return _python(venv)


# ------------------------------------------------------------------------------------------------- values over JSON


def encode(v: Any) -> Any:
    """A JSON form of a case value that keeps NaN, the infinities, -0.0 and the int/float split:
    ``{"$f": text}`` for every float, ``{"$m": {...}}`` for every map."""
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return {"$f": repr(v)}
    if isinstance(v, (list, tuple)):
        return [encode(x) for x in v]
    if isinstance(v, dict):
        return {"$m": {k: encode(x) for k, x in v.items()}}
    raise TypeError(type(v).__name__)


#: The child's half of :func:`encode` (kept in the child's source: the child cannot import this checkout).
_DECODE = """
def decode(v):
    if isinstance(v, list):
        return [decode(x) for x in v]
    if isinstance(v, dict):
        if "$f" in v:
            return float(v["$f"])
        return {k: decode(x) for k, x in v["$m"].items()}
    return v
"""


def _run(code: str, payload: dict, timeout: int = 1800, version: str = VERSION) -> dict:
    """Run `code` in the `version` child (4.8.0 by default) with `payload` as JSON on stdin; answer the JSON of its
    last stdout line."""
    py = ensure_venv(version=version)
    venv = py.parent.parent
    prologue = (
        "import json, sys\nfrom pathlib import Path\nimport importlib.metadata as md\nimport iris_vector_graph\n"
        f"assert md.version('iris-vector-graph') == {version!r}, md.version('iris-vector-graph')\n"
        f"assert Path(iris_vector_graph.__file__).resolve().is_relative_to(Path({str(venv.resolve())!r})), "
        "iris_vector_graph.__file__\n"
        "payload = json.loads(sys.stdin.read())\n"
    )
    child = subprocess.run([str(py), "-I", "-c", prologue + _DECODE + code], input=json.dumps(payload),
                           capture_output=True, text=True, cwd=str(venv), timeout=timeout,
                           env=dict(os.environ, IVG_FORCE_CLASS_DEPLOY="1"))
    if child.returncode != 0:
        raise RuntimeError(f"the {version} child failed ({child.returncode}):\n{child.stderr[-4000:]}")
    return json.loads(child.stdout.strip().splitlines()[-1])


_CONNECT = """
import iris
from iris_vector_graph import IRISGraphEngine
conn = iris.connect("localhost", payload["port"], payload["ns"], "_SYSTEM", "SYS")
"""

_INIT = _CONNECT + """
IRISGraphEngine(conn, embedding_dimension=payload["dim"]).initialize_schema()
fp = iris.createIRIS(conn).get("^IVG.Deploy", "fingerprint")
conn.close()
print(json.dumps({"fingerprint": fp}))
"""


def initialize_schema(ns: str, *, port: int = PORT, dim: int = 768) -> dict:
    """4.8.0's ``initialize_schema()`` in `ns`, deploying the wheel's classes; answers ``{"fingerprint": ...}``
    (``^IVG.Deploy("fingerprint")`` after it)."""
    return _run(_INIT, {"ns": ns, "port": port, "dim": dim})


_WRITE = _CONNECT + """
eng = IRISGraphEngine(conn, embedding_dimension=payload["dim"])
graph = payload["graph"]
use = f"USE GRAPH '{graph}' " if graph else ""
prefix = payload["prefix"]
out = {"node": {}, "edge": {}}

def attempt(store, writer, case_id, entity, fn):
    try:
        fn()
        out[store].setdefault(writer, {})[case_id] = {"id": entity, "error": None}
    except Exception as ex:
        try:
            conn.rollback()
        except Exception:
            pass
        out[store].setdefault(writer, {})[case_id] = {"id": entity, "error": f"{type(ex).__name__}: {ex}"[:400]}

for case_id, raw in payload["cases"].items():
    v = decode(raw)
    for writer in payload["node_writers"]:
        nid = f"{prefix}_{writer}_{case_id}"
        if writer == "create_node":
            fn = lambda: eng.create_node(nid, labels=["T266"], properties={"p": v}, graph=graph)
        elif writer == "store_node":
            fn = lambda: eng.store_node(nid, properties={"p": v}, labels=["T266"], graph=graph)
        elif writer == "bulk_create_nodes":
            fn = lambda: eng.bulk_create_nodes([{"id": nid, "labels": ["T266"], "properties": {"p": v}}], graph=graph)
        elif writer == "cypher_create":
            fn = lambda: eng.execute_cypher(use + "CREATE (:T266 {id: $id, p: $v})", {"id": nid, "v": v},
                                            raise_on_error=True)
        elif writer == "cypher_set":
            def fn():
                eng.execute_cypher(use + "CREATE (:T266 {id: $id})", {"id": nid}, raise_on_error=True)
                eng.execute_cypher(use + "MATCH (n:T266 {id: $id}) SET n.p = $v", {"id": nid, "v": v},
                                   raise_on_error=True)
        attempt("node", writer, case_id, nid, fn)
    for writer in payload["edge_writers"]:
        a, b = f"{prefix}_{writer}_{case_id}_a", f"{prefix}_{writer}_{case_id}_b"
        ent = [a, "T266R", b]
        if writer == "create_edge":
            def fn():
                eng.create_node(a, labels=["T266"], graph=graph)
                eng.create_node(b, labels=["T266"], graph=graph)
                if not eng.create_edge(a, "T266R", b, qualifiers={"p": v}, graph=graph):
                    raise RuntimeError("create_edge answered False")
        elif writer == "cypher_create_rel":
            def fn():
                eng.execute_cypher(use + "CREATE (:T266 {id: $a}), (:T266 {id: $b})", {"a": a, "b": b},
                                   raise_on_error=True)
                eng.execute_cypher(use + "MATCH (x:T266 {id: $a}), (y:T266 {id: $b}) "
                                   "CREATE (x)-[:T266R {p: $v}]->(y)", {"a": a, "b": b, "v": v}, raise_on_error=True)
        elif writer == "cypher_set_rel":
            def fn():
                eng.execute_cypher(use + "CREATE (:T266 {id: $a})-[:T266R]->(:T266 {id: $b})", {"a": a, "b": b},
                                   raise_on_error=True)
                eng.execute_cypher(use + "MATCH (:T266 {id: $a})-[r:T266R]->(:T266 {id: $b}) SET r.p = $v",
                                   {"a": a, "b": b, "v": v}, raise_on_error=True)
        attempt("edge", writer, case_id, ent, fn)
conn.close()
print(json.dumps(out))
"""


def write_fixture(ns: str, *, prefix: str, graph: Optional[str] = None, cases: Optional[Dict[str, Any]] = None,
                  node_writers: Iterable[str] = NODE_WRITERS, edge_writers: Iterable[str] = EDGE_WRITERS,
                  port: int = PORT, dim: int = 768) -> dict:
    """Write the T002 cases (or `cases`, ``{id: value}``) through 4.8.0's writers into `ns` (set up by 4.8.0 or
    4.9.0 already), one entity per writer and case: node ``<prefix>_<writer>_<case>``, relationship
    ``(<...>_a)-[:T266R]->(<...>_b)``, property ``p``. Answers ``{"node"|"edge": {writer: {case: {"id", "error"}}}}``."""
    if cases is None:
        from tests.fixtures.typed_values import CASES

        cases = {c.id: c.value for c in CASES}
    payload = {"ns": ns, "port": port, "dim": dim, "graph": graph, "prefix": prefix,
               "cases": {k: encode(v) for k, v in cases.items()},
               "node_writers": list(node_writers), "edge_writers": list(edge_writers)}
    return _run(_WRITE, payload)

