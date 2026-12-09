"""How long 4.9.0's upgrade of a 4.8.0 namespace holding 10 million property values takes (spec 266 SC-006). Live;
scratch namespace only.

    IVG_NAMESPACE=IVG470U5SC IVG_PORT=31972 IVG_VENV480=... \
        python scripts/bench/typed_upgrade_10m.py [--nodes N] [--per-node K] [--keep]

The namespace is made anew and set up by the released 4.8.0 wheel (tests/e2e/helpers/legacy_480.py). `--nodes` node
rows (1,000,000) and `--per-node` property rows each (10) are inserted by SQL, unjournaled, in the kinds 4.8.0 stores:
integers, floats, the strings 'true' and '[1, 2]', and plain text. Then this checkout's `initialize_schema()` runs once
and is timed whole, with its typed-storage step (`_install_typed_storage`) timed alone. Afterwards the row counts must
be what was inserted and the namespace must hold no type marker (an upgrade writes none for existing values). Prints
one JSON line; drops the namespace unless `--keep`.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "dev")]

NS = os.environ.get("IVG_NAMESPACE", "")
PORT = int(os.environ.get("IVG_PORT", "31972"))
DIM = 8
BATCH = 50_000
#: one value of each kind 4.8.0 stores, cycled over the property keys
VALUES = (7, 0.95, "true", "[1, 2]", "plain text")


def _arg(name: str, default: int) -> int:
    return int(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def _count(cur, table: str) -> int:
    cur.execute(f"SELECT COUNT(*) FROM Graph_KG.{table}")
    return int(cur.fetchone()[0])


def _fill(conn, nodes: int, per_node: int) -> float:
    cur = conn.cursor()
    t0 = time.perf_counter()
    for start in range(0, nodes, BATCH):
        ids = [f"sc:{i}" for i in range(start, min(start + BATCH, nodes))]
        cur.executemany("INSERT %NOJOURN INTO Graph_KG.nodes (node_id, graph_id) VALUES (?, '')", [[i] for i in ids])
        rows = [[i, f"k{k}", VALUES[(n + k) % len(VALUES)]] for n, i in enumerate(ids, start) for k in range(per_node)]
        for at in range(0, len(rows), BATCH):
            cur.executemany(
                "INSERT %NOJOURN INTO Graph_KG.rdf_props (graph_id, s, \"key\", val) VALUES ('', ?, ?, ?)",
                rows[at:at + BATCH])
        conn.commit()
    cur.close()
    return time.perf_counter() - t0


def main() -> int:
    import make_scratch_namespace

    from iris_vector_graph import IRISGraphEngine
    from tests.e2e import ns262
    from tests.e2e.helpers import legacy_480

    if not NS.startswith("IVG470U5SC"):
        print("refusing: IVG_NAMESPACE must be an IVG470U5SC* scratch namespace")
        return 2
    nodes, per_node = _arg("--nodes", 1_000_000), _arg("--per-node", 10)
    make_scratch_namespace.recreate(NS)
    try:
        legacy_480.initialize_schema(NS, port=PORT, dim=DIM)
        conn = ns262.connect(NS)
        fill_s = _fill(conn, nodes, per_node)
        cur = conn.cursor()
        before = {"nodes": _count(cur, "nodes"), "rdf_props": _count(cur, "rdf_props")}
        engine = IRISGraphEngine(conn, embedding_dimension=DIM, namespace=NS, native_cypher=False)
        typed_s = []
        install = engine._install_typed_storage

        def timed(cursor):
            t = time.perf_counter()
            try:
                return install(cursor)
            finally:
                typed_s.append(time.perf_counter() - t)

        engine._install_typed_storage = timed
        t0 = time.perf_counter()
        setup = engine.initialize_schema()
        upgrade_s = time.perf_counter() - t0
        after = {"nodes": _count(cur, "nodes"), "rdf_props": _count(cur, "rdf_props")}
        typed = engine.status().typed_storage or {}
        cur.close()
        conn.close()
        out = {
            "namespace": NS, "values": before["rdf_props"], "fill_s": round(fill_s, 1),
            "upgrade_s": round(upgrade_s, 2), "typed_step_s": [round(t, 3) for t in typed_s],
            "typed_storage": setup.get("typed_storage") if isinstance(setup, dict) else None,
            "rows_unchanged": before == after, "markers": sum(typed.get("markers", {}).values()),
            "on": typed.get("on"),
        }
        print(json.dumps(out))
        return 0 if out["rows_unchanged"] and out["markers"] == 0 and out["on"] else 1
    finally:
        if "--keep" not in sys.argv:
            make_scratch_namespace.drop(NS)


if __name__ == "__main__":
    sys.exit(main())
