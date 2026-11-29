"""Commit latency of the ledger with and without the state root (spec 265 SC-005). Live; scratch namespace only.

    IVG_NAMESPACE=IVG470SR IVG_PORT=31972 python scripts/bench/ledger_state_root_commit.py LABEL [--no-root] \
        [--base N] [--commits N] [--ops N] [--seed-graph]

LABEL names the class build under test and is printed with the numbers. `--no-root` removes the position marker of the
state tree (`^IVG.Ledger("sr","at")`) before the measured commits, so every commit chains with an empty root: the same
digests, the same chain hash, the same transaction, no tree. Against the classes of 4.7.2 (no chain at all) the same
script measures the whole ledger-chain-plus-root cost; the checkout under test is the Python client in both cases.

The ledger is purged and the scratch tables emptied first, so the run starts from `--base` nodes (and half as many
relationships) written before the ledger is enabled; the genesis is timed. Then 5 unmeasured and `--commits` measured
commits of `--ops` operations each (a third create_node with a label and two properties, a third set_property on a base
node, a third create_relationship with a qualifier). Prints one JSON line.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time

NS = os.environ.get("IVG_NAMESPACE", "")
PORT = int(os.environ.get("IVG_PORT", "31972"))
WARM = 5


def _arg(name: str, default: int) -> int:
    return int(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def main() -> int:
    import iris

    from iris_vector_graph import IRISGraphEngine
    from iris_vector_graph.ledger import Changeset

    if not NS.startswith("IVG470"):
        sys.exit(f"IVG_NAMESPACE={NS!r}: this script empties the namespace it runs in; use a scratch IVG470* one")
    label = sys.argv[1]
    no_root = "--no-root" in sys.argv
    base_n, commits, ops = _arg("--base", 2000), _arg("--commits", 60), _arg("--ops", 100)

    conn = iris.connect("localhost", PORT, NS, "_SYSTEM", "SYS")
    native = iris.createIRIS(conn)
    schema = native.get("^IVG.Deploy", "schema") or "Graph_KG"
    engine = IRISGraphEngine(conn, namespace=NS, schema_prefix=schema)
    led = engine.ledger

    native.classMethodValue("Graph.KG.Ledger", "PurgeAll")
    led._refresh_guard()
    cur = conn.cursor()
    for table in ("rdf_edges", "rdf_props", "rdf_labels", "nodes"):
        cur.execute(f"DELETE FROM {schema}.{table}")
    conn.commit()

    for i in range(base_n):
        engine.create_node(f"b{i}", labels=["B", f"K{i % 7}"], properties={"k": str(i)})
    for i in range(0, base_n, 2):
        engine.create_edge(f"b{i}", "R", f"b{(i * 7 + 1) % base_n}")

    t0 = time.perf_counter()
    led.enable()
    genesis_ms = (time.perf_counter() - t0) * 1000
    if no_root:
        native.kill("^IVG.Ledger", "sr", "at")

    def changeset(c: int):
        cs = Changeset(actor="bench", actor_type="human")
        for j in range(ops):
            if j % 3 == 0:
                cs.create_node(f"c{c}_{j}", ["C", f"K{j % 7}"], {"k": str(j), "c": str(c)})
            elif j % 3 == 1:
                cs.set_property(f"b{(c * 31 + j) % base_n}", "m", str(c * 1000 + j))
            else:
                cs.create_relationship(f"b{(c * 17 + j) % base_n}", "S", f"b{(c * 13 + j * 3) % base_n}", {"w": str(j)})
        return cs

    lat = []
    for c in range(WARM + commits):
        cs = changeset(c)
        t = time.perf_counter()
        led.commit(cs)
        dt = (time.perf_counter() - t) * 1000
        if c >= WARM:
            lat.append(dt)
    lat.sort()
    head = led.head()
    info = getattr(head, "state_root", None)
    print(
        json.dumps(
            {
                "label": label,
                "no_root": no_root,
                "base_nodes": base_n,
                "ops_per_commit": ops,
                "commits": commits,
                "genesis_ms": round(genesis_ms, 1),
                "median_ms": round(statistics.median(lat), 2),
                "mean_ms": round(statistics.fmean(lat), 2),
                "p95_ms": round(lat[max(0, int(0.95 * len(lat)) - 1)], 2),
                "max_ms": round(lat[-1], 2),
                "head_seq": head.seq,
                "head_state_root": info,
            }
        )
    )
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
