"""How long the seal of a ledger written before 4.8.0 takes (spec 265 FR-006). Live; scratch namespace only.

    IVG_NAMESPACE=IVG470SEALT IVG_PORT=31972 IVG_TEST_CONTAINER=ivg-iris-enterprise \
        python scripts/bench/ledger_seal_timing.py [--base N] --revisions N --nodes N

The namespace is made anew and set up by this checkout (scripts/dev/make_scratch_namespace.py). `--base` nodes are
written with `bulk_create_nodes` first (one label and two properties each), so the ledger's genesis adopts them as the
records of its first revisions, as a ledger enabled on a graph that already existed does; then `--revisions` changesets of `--nodes` create_node operations each
committed (one label and two properties a node: four records), without the state tree (see below). Then the ledger is made to look as one written before 4.8.0
does: the chain, the record digests, the replayed state and tree, the chained marker and the seal record are killed
(`^IVG.Ledger` "chain", "rd", "sr", "sh", "tr", "sealed", ("meta","chained")); the records and revision rows stay. The
seal is `Graph.KG.LedgerChain.Seal`, the call `initialize_schema()` makes, timed alone and then through a second setup
run to show setup adds nothing once sealed. Journal growth is the size of the container's journal directory before and
after the seal. Prints one JSON line.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

NS = os.environ.get("IVG_NAMESPACE", "")
PORT = int(os.environ.get("IVG_PORT", "31972"))
CONTAINER = os.environ.get("IVG_TEST_CONTAINER", "ivg-iris-enterprise")
OLD = (("chain",), ("rd",), ("sr",), ("sh",), ("tr",), ("sealed",), ("meta", "chained"))


def _arg(name: str, default: int) -> int:
    return int(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def _journal_kb(directory: str) -> int:
    out = subprocess.run(["docker", "exec", CONTAINER, "du", "-sk", directory], check=True, capture_output=True,
                         text=True)
    return int(out.stdout.split()[0])


def main() -> int:
    import iris

    from iris_vector_graph import IRISGraphEngine
    from iris_vector_graph.ledger import Changeset

    if not NS.startswith("IVG470SEAL"):
        print("refusing: IVG_NAMESPACE must be an IVG470SEAL* scratch namespace")
        return 2
    base, revisions, nodes = _arg("--base", 0), _arg("--revisions", 100), _arg("--nodes", 100)
    conn = iris.connect("localhost", PORT, NS, "_SYSTEM", "SYS")
    nat = iris.createIRIS(conn)
    engine = IRISGraphEngine(conn, embedding_dimension=768, namespace=NS, native_cypher=False)
    led = engine.ledger
    if nat.get("^IVG.Ledger", "head") is not None:
        print(f"refusing: {NS} already has a ledger; make the namespace anew")
        return 2
    t0 = time.perf_counter()
    for start in range(0, base, 10_000):
        engine.bulk_create_nodes([{"id": f"g:{i}", "labels": ["Base"], "properties": {"name": f"g{i}", "k": str(i)}}
                                  for i in range(start, min(base, start + 10_000))])
    base_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    led.enable(max_ops=max(50_000, nodes))
    genesis_s = time.perf_counter() - t0
    # A 4.8.0 commit keeps the state tree, at a cost linear in the graph; a ledger 4.7.x wrote never had one. Without the
    # tree's position marker each commit chains with an empty root (as scripts/bench/ledger_state_root_commit.py
    # --no-root does), so the load is not quadratic. Everything the commits chained is killed before the seal anyway.
    nat.kill("^IVG.Ledger", "sr", "at")

    t0 = time.perf_counter()
    for r in range(revisions):
        cs = Changeset(actor="user:bench", actor_type="user", message=f"bench {r}")
        for i in range(nodes):
            cs.create_node(f"b:{r}:{i}", ["Bench"], {"name": f"n{r}-{i}", "k": str(i)})
        led.commit(cs)
    load_s = time.perf_counter() - t0

    head = int(nat.get("^IVG.Ledger", "head"))
    records = 0
    for seq in range(1, head + 1):
        last = nat.nextSubscript(True, "^IVG.Ledger", "rec", seq, "")
        records += int(last) if last not in (None, "") else 0
    for subs in OLD:
        nat.kill("^IVG.Ledger", *subs)
    assert int(nat.classMethodValue("Graph.KG.LedgerChain", "NeedsSeal")) == 1

    journal_dir = os.path.dirname(str(nat.classMethodValue("%SYS.Journal.System", "GetCurrentFileName")))
    kb0 = _journal_kb(journal_dir)
    t0 = time.perf_counter()
    result = led.seal()
    seal_s = time.perf_counter() - t0
    kb1 = _journal_kb(journal_dir)
    assert result.created and result.sealed_through == head, result
    chained = sum(1 for seq in range(1, head + 2) if int(nat.isDefined("^IVG.Ledger", "chain", seq)))

    t0 = time.perf_counter()
    again = engine.initialize_schema()
    setup_s = time.perf_counter() - t0
    print(json.dumps({
        "namespace": NS, "base_nodes": base, "base_s": round(base_s, 1), "genesis_s": round(genesis_s, 1),
        "revisions": head, "records": records, "nodes_per_revision": nodes,
        "load_s": round(load_s, 1), "seal_s": round(seal_s, 2), "records_per_s": round(records / seal_s),
        "journal_growth_mb": round((kb1 - kb0) / 1024, 1), "chain_entries": chained,
        "sealed_through": result.sealed_through, "seal_seq": result.seal_seq,
        "setup_after_seal_s": round(setup_s, 1), "setup_after_seal": again["ledger_seal"]["action"],
    }))
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
