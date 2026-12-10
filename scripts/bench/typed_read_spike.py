"""Spec 266 SC-005 gate (T018): the read cost of typed storage's reads, typed reads on against off.

    IVG_NAMESPACE=IVG470R1 IVG_PORT=31972 python scripts/bench/typed_read_spike.py \
        [--nodes 100000] [--runs 10] [--warm 2] [--setup] [--shape NAME ...] [--budget F] [--noisy-load L] [--out FILE]

Scratch namespace only (scripts/dev/make_scratch_namespace.py, with this checkout installed). `--setup` empties the
graph tables and the marker globals, then loads `--nodes` nodes of label L (properties id, a, b, c, p) and as many R
relationships (one qualifier leaf p) through `bulk_create_nodes` / `bulk_create_edges`, sets markers in
^IVG.PropType / ^IVG.QualType for the values the data calls marked strings, and tunes the tables. The value mix is
the realistic one of `MIX` below: mostly plain strings and numbers, some booleans, lists and maps (whose text the readers
look a marker up for and find none), and about 1% marked strings.

Each shape is translated twice by this checkout's translator, `translator.TYPED_READS` off and on, and the two SQL
statements are run alternately (off-on, then on-off) `--runs` times after `--warm` unmeasured runs each, through the
DB-API with every row fetched. The answer is the median of each arm, its spread (min, max, and the interquartile
range), and on/off - 1; a shape passes when its on median is within the caller's budget of its off median: 5% for
a caller holding %All, 15% for any other (spec.md SC-005: the typed readers' privilege check passes at once for %All
and through a cached pass otherwise), or `--budget` (a fraction, 0.05 for 5%). The caller's $Roles, read in its own
process (Graph.KG.Cypher.TypedProps.CallerRoles over the Native API), are recorded with the budget. Prints one JSON document
and writes it to `--out` when given; the first run of each shape also counts the cells the two arms answer
differently (the marked values, and no other).

Each shape also stores every measured execution in order, as `sequence` (arm, seconds, run index, and the host's
1-minute load average before and after it), and a paired statistic: each run index runs the two arms next to each
other, so its on/off ratio cancels what slows both, and `paired` is the median of those ratios - 1 with a 95%
bootstrap CI (10000 resamples, `--seed`). A run is noisy when the load before or after an execution passes
`--noisy-load` (16); noisy runs are kept and marked, and `paired_quiet` leaves them out.

The native executor's typed reads (Graph.KG.Cypher.Exec and Gen, exempt from FR-026 by the spec's Clarifications
2026-12-09) are measured with `--native-against NS` and the `native_*` shapes: NS is a second scratch namespace with
the same data (`--setup` with the same `--seed` and `--nodes`) whose Exec and Gen are 4.8.0's (a checkout with those two
files from v4.8.0, installed by scripts/dev/make_scratch_namespace.py). The off arm runs the shape's plan in NS, the on
arm in IVG_NAMESPACE, both through the engine's plan runner (`_run_native_plan`, every page read) with one plan: this
checkout's, with "typed": 1 when the on arm's namespace is typed (the plan `_try_native` sends; 4.8.0's Exec ignores
the key), never parallel, in the compiled-walk mode `sync` (Graph.KG.Cypher.Gen) after the warm runs built it.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

SHAPES = {
    "return_abc": "MATCH (n:L) RETURN n.a, n.b, n.c",
    "properties": "MATCH (n:L) RETURN properties(n)",
    "order_by": "MATCH (n:L) RETURN n.id ORDER BY n.p",
    "filter": "MATCH (n:L) WHERE n.c = 'v7' RETURN n.a",
    "rel_return": "MATCH (a:L)-[r:R]->(b) RETURN r.p",
}

#: The native executor's shapes (`--native-against`): a returned property, ORDER BY with LIMIT, one hop ORDER BY, a
#: count grouped by a property after a label scan and after one hop.
NATIVE_SHAPES = {
    "native_return": "MATCH (n:L) RETURN n.a, n.b, n.c",
    "native_order_limit": "MATCH (n:L) RETURN n.node_id, n.p ORDER BY n.p LIMIT 10",
    "native_hop_order": "MATCH (a:L)-[:R]->(b) RETURN b.node_id, b.p ORDER BY b.p",
    "native_scan_group": "MATCH (n:L) RETURN n.p, count(*)",
    "native_hop_group": "MATCH (a:L)-[:R]->(b) RETURN b.p, count(*)",
}

#: (share, maker): the value of a property, by a uniform draw. "M" marks a string that 4.8.0 would read as another kind.
MIX = [
    (0.55, lambda i: ("plain", f"name_{i}")),
    (0.25, lambda i: ("plain", i * 7)),
    (0.06, lambda i: ("plain", i / 4)),
    (0.06, lambda i: ("plain", bool(i % 2))),
    (0.04, lambda i: ("plain", [i % 5, i % 3])),
    (0.03, lambda i: ("plain", {"k": i % 9})),
    (0.01, lambda i: ("M", random.choice(["true", "false", "[1, 2]", '{"a": 1}']))),
]
REL_MIX = [
    (0.55, lambda i: ("plain", i % 1000)),
    (0.15, lambda i: ("plain", i / 8)),
    (0.20, lambda i: ("plain", f"w{i % 50}")),
    (0.05, lambda i: ("plain", bool(i % 2))),
    (0.05, lambda i: ("M", random.choice(["0.95", "true", "1", "INF"]))),
]
NUL = "\x00"
#: SC-005's budget for on/off - 1: a caller holding %All, and any other caller.
BUDGET_ALL, BUDGET_OTHER = 0.05, 0.15


def budget_for(roles, override=None) -> float:
    """The budget of a caller with `roles` ($Roles, comma-separated), or `override` when given. Roles that could not
    be read (None) need the override."""
    if override is not None:
        return override
    if roles is None:
        raise SystemExit("the caller's roles could not be read (a build without CallerRoles): give --budget")
    return BUDGET_ALL if "%All" in roles.split(",") else BUDGET_OTHER


def caller_roles(native):
    """The caller's $Roles, read in its own process; None on a build without TypedProps.CallerRoles."""
    try:
        return str(native.classMethodValue("Graph.KG.Cypher.TypedProps", "CallerRoles"))
    except RuntimeError as e:
        if "METHOD DOES NOT EXIST" in str(e):
            return None
        raise


def passes(delta: float, budget: float) -> bool:
    return delta <= budget


def is_noisy(load_before: float, load_after: float, limit: float) -> bool:
    return max(load_before, load_after) > limit


def paired_ratios(sequence, quiet_only: bool = False) -> list:
    """on seconds / off seconds per run index of `sequence` (execution-order records), in run order; with
    `quiet_only`, only the runs with no noisy execution."""
    by_run = {}
    for r in sequence:
        by_run.setdefault(r["run"], {})[r["arm"]] = r
    out = []
    for k in sorted(by_run):
        pair = by_run[k]
        if quiet_only and any(r["noisy"] for r in pair.values()):
            continue
        out.append(pair["on"]["s"] / pair["off"]["s"])
    return out


def paired_bootstrap(ratios, n: int = 10000, seed: int = 266) -> dict:
    """The median of `ratios` - 1 and the 95% bootstrap CI of that median (`n` resamples with `seed`)."""
    if not ratios:
        return {"median": None, "ci": [None, None], "n": 0}
    rng = random.Random(seed)
    meds = sorted(statistics.median(rng.choices(ratios, k=len(ratios))) for _ in range(n))
    return {"median": round(statistics.median(ratios) - 1, 4),
            "ci": [round(meds[int(0.025 * n)] - 1, 4), round(meds[int(0.975 * n) - 1] - 1, 4)], "n": len(ratios)}


def _load() -> float:
    return round(os.getloadavg()[0], 2)


def _draw(mix, i):
    x, acc = random.random(), 0.0
    for share, make in mix:
        acc += share
        if x < acc:
            return make(i)
    return mix[0][1](i)


def _connect(ns: str, port: int):
    import iris

    conn = iris.connect(hostname=os.environ.get("IVG_HOST", "127.0.0.1"), port=port, namespace=ns,
                        username=os.environ.get("IRIS_USERNAME", "_SYSTEM"),
                        password=os.environ.get("IRIS_PASSWORD", "SYS"))
    return conn, iris.createIRIS(conn)


def _install_typed_functions(cur) -> None:
    from iris_vector_graph.schema import GraphSchema

    for ddl in GraphSchema.get_procedures_sql_list("Graph_KG"):
        if re.search(r"FUNCTION Graph_KG\.CY_\w+_(T|ID)\(", ddl.split("LANGUAGE", 1)[0]):
            cur.execute(ddl.strip())


def setup(conn, native, nodes: int, seed: int) -> dict:
    from iris_vector_graph.engine import IRISGraphEngine

    random.seed(seed)
    cur = conn.cursor()
    for t in ("rdf_edges", "rdf_props", "rdf_labels", "nodes"):
        cur.execute(f"DELETE FROM Graph_KG.{t}")
    conn.commit()
    native.kill("^IVG.PropType")
    native.kill("^IVG.QualType")
    engine = IRISGraphEngine(conn, embedding_dimension=768)
    marked = {"node": 0, "rel": 0, "node_values": 0, "rel_values": 0}
    batch, node_marks = [], []
    for i in range(nodes):
        props = {"id": i}
        for key in ("a", "b", "c", "p"):
            if key == "c":
                kind, v = "plain", f"v{i % 100}"
            else:
                kind, v = _draw(MIX, i)
            props[key] = v
            marked["node_values"] += 1
            if kind == "M":
                node_marks.append((f"n{i}", key))
        batch.append({"id": f"n{i}", "labels": ["L"], "properties": props})
        if len(batch) == 5000:
            engine.bulk_create_nodes(batch)
            batch = []
    if batch:
        engine.bulk_create_nodes(batch)
    edges, rel_marks = [], []
    for i in range(nodes):
        kind, v = _draw(REL_MIX, i)
        s, o = f"n{i}", f"n{random.randrange(nodes)}"
        edges.append({"source_id": s, "predicate": "R", "target_id": o, "qualifiers": {"p": v}})
        marked["rel_values"] += 1
        if kind == "M":
            rel_marks.append((s, o))
        if len(edges) == 5000:
            engine.bulk_create_edges(edges)
            edges = []
    if edges:
        engine.bulk_create_edges(edges)
    for s, key in node_marks:
        native.set("S", "^IVG.PropType", NUL, s, key)
    marked["node"] = len(node_marks)
    from iris import IRISList

    lb = IRISList()
    lb.add("p")
    lb.add("S")
    for s, o in set(rel_marks):
        native.set(lb.getBuffer(), "^IVG.QualType", NUL, s, "R", o, 0)
    marked["rel"] = len(set(rel_marks))
    _install_typed_functions(cur)
    for t in ("nodes", "rdf_labels", "rdf_props", "rdf_edges"):
        cur.execute(f"TUNE TABLE Graph_KG.{t}")
    conn.commit()
    return marked


def _translate(cypher: str, on: bool):
    from iris_vector_graph.cypher import translator
    from iris_vector_graph.cypher.parser import parse_query

    translator.TYPED_READS = on
    try:
        r = translator.translate_to_sql(parse_query(cypher), {})
    finally:
        translator.TYPED_READS = False
    sql = r.sql if isinstance(r.sql, str) else r.sql[-1]
    params = r.parameters[0] if r.parameters and isinstance(r.parameters[0], list) else list(r.parameters or [])
    return sql, params


def _run(cur, sql, params):
    t0 = time.perf_counter()
    cur.execute(sql, params)
    rows = cur.fetchall()
    return time.perf_counter() - t0, rows


def native_plan_for(engine, cypher: str) -> dict:
    """The plan both native arms run: this checkout's planner, the columns its translation names and, on a typed
    namespace, "typed": 1 (as `_try_native` adds them), never parallel."""
    from iris_vector_graph.cypher import native_plan
    from iris_vector_graph.cypher.parser import parse_query

    parsed = parse_query(cypher)
    plan = native_plan.plan_query(parsed, {})
    if plan is None:
        raise SystemExit(f"no native plan for {cypher}")
    columns = [a for a in engine._native_translation(parsed, {}).select_aliases if not a.startswith("__")]
    plan = dict(plan, columns=columns, parallel_min=-1, v=native_plan.PLAN_VERSION)
    return dict(plan, typed=1) if getattr(engine, "_typed_storage", False) else plan


def check_native_against(baseline: str, ns: str) -> None:
    if not baseline.startswith("IVG470") or baseline == ns:
        raise SystemExit("--native-against must name another IVG470* scratch namespace")


def _native_engine(conn, native):
    from iris_vector_graph.engine import IRISGraphEngine

    engine = IRISGraphEngine(conn, embedding_dimension=768, native_route_ms=0)
    native.classMethodValue("Graph.KG.Cypher.Gen", "Mode", "sync")
    return engine


def _run_native(engine, plan):
    t0 = time.perf_counter()
    rows = engine._run_native_plan(plan, {}).rows
    return time.perf_counter() - t0, rows


def measure_native(on_engine, off_engine, runs: int, warm: int, shapes, budget: float = BUDGET_ALL,
                   noisy_load: float = 16.0, seed: int = 266) -> dict:
    """The native shapes: the off arm in the baseline namespace (4.8.0's Exec and Gen), the on arm typed."""
    arms = {"off": off_engine, "on": on_engine}
    out = {}
    for name in shapes:
        plan = native_plan_for(on_engine, NATIVE_SHAPES[name])
        for _ in range(warm):
            for eng in arms.values():
                _run_native(eng, plan)
        times = {"off": [], "on": []}
        sequence, n_rows, diff_cells = [], None, 0
        for k in range(runs):
            order = ("off", "on") if k % 2 == 0 else ("on", "off")
            got = {}
            for arm in order:
                before = _load()
                dt, rows = _run_native(arms[arm], plan)
                after = _load()
                times[arm].append(dt)
                got[arm] = rows
                sequence.append({"arm": arm, "s": round(dt, 4), "run": k, "load_before": before, "load_after": after,
                                 "noisy": is_noisy(before, after, noisy_load)})
            if k == 0:
                a, b = got["off"], got["on"]
                n_rows = (len(a), len(b))
                if "order" not in name and "group" not in name:
                    diff_cells = sum(x != y for ra, rb in zip(a, b) for x, y in zip(ra, rb))
        so, sn = _stats(times["off"]), _stats(times["on"])
        delta = sn["median"] / so["median"] - 1
        paired = paired_bootstrap(paired_ratios(sequence), seed=seed)
        quiet = paired_bootstrap(paired_ratios(sequence, quiet_only=True), seed=seed)
        out[name] = {"off": so, "on": sn, "delta": round(delta, 4), "pass": passes(delta, budget), "paired": paired,
                     "paired_quiet": quiet, "noisy_runs": sorted({r["run"] for r in sequence if r["noisy"]}),
                     "sequence": sequence, "rows": n_rows, "cells_differing": diff_cells, "plan": plan}
        print(f"{name:18s} off {so['median']:.4f}s [{so['min']:.4f}-{so['max']:.4f}]  on {sn['median']:.4f}s "
              f"[{sn['min']:.4f}-{sn['max']:.4f}]  delta {delta * 100:+.2f}%  paired {_pct(paired)}  "
              f"noisy {len(out[name]['noisy_runs'])}  rows {n_rows}", file=sys.stderr, flush=True)
    return out


def _stats(xs):
    xs = sorted(xs)
    q = statistics.quantiles(xs, n=4) if len(xs) >= 4 else [xs[0], statistics.median(xs), xs[-1]]
    return {"median": statistics.median(xs), "min": xs[0], "max": xs[-1], "q1": q[0], "q3": q[2],
            "runs": [round(x, 4) for x in xs]}


def measure(conn, runs: int, warm: int, shapes, budget: float = BUDGET_ALL, noisy_load: float = 16.0,
            seed: int = 266) -> dict:
    cur = conn.cursor()
    out = {}
    for name in shapes:
        off_sql, off_p = _translate(SHAPES[name], False)
        on_sql, on_p = _translate(SHAPES[name], True)
        for _ in range(warm):
            _run(cur, off_sql, off_p)
            _run(cur, on_sql, on_p)
        t_off, t_on, sequence = [], [], []
        n_rows, diff_cells = None, 0
        for k in range(runs):
            order = (("off", off_sql, off_p, t_off), ("on", on_sql, on_p, t_on))
            if k % 2:
                order = order[::-1]
            got = {}
            for arm, sql, p, acc in order:
                before = _load()
                dt, rows = _run(cur, sql, p)
                after = _load()
                acc.append(dt)
                got[arm] = rows
                sequence.append({"arm": arm, "s": round(dt, 4), "run": k, "load_before": before, "load_after": after,
                                 "noisy": is_noisy(before, after, noisy_load)})
            if k == 0:
                a, b = got["off"], got["on"]
                n_rows = (len(a), len(b))
                if name != "order_by":
                    diff_cells = sum(x != y for ra, rb in zip(a, b) for x, y in zip(ra, rb))
        so, sn = _stats(t_off), _stats(t_on)
        delta = sn["median"] / so["median"] - 1
        paired = paired_bootstrap(paired_ratios(sequence), seed=seed)
        quiet = paired_bootstrap(paired_ratios(sequence, quiet_only=True), seed=seed)
        out[name] = {"off": so, "on": sn, "delta": round(delta, 4), "pass": passes(delta, budget), "paired": paired,
                     "paired_quiet": quiet, "noisy_runs": sorted({r["run"] for r in sequence if r["noisy"]}),
                     "sequence": sequence, "rows": n_rows, "cells_differing": diff_cells, "sql_on": on_sql}
        print(f"{name:12s} off {so['median']:.4f}s [{so['min']:.4f}-{so['max']:.4f}]  on {sn['median']:.4f}s "
              f"[{sn['min']:.4f}-{sn['max']:.4f}]  delta {delta * 100:+.2f}%  paired {_pct(paired)}  "
              f"noisy {len(out[name]['noisy_runs'])}  rows {n_rows}", file=sys.stderr, flush=True)
    return out


def _pct(p) -> str:
    if p["median"] is None:
        return "n/a"
    return f"{p['median'] * 100:+.2f}% [{p['ci'][0] * 100:+.2f}, {p['ci'][1] * 100:+.2f}]"


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--nodes", type=int, default=100000)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--warm", type=int, default=2)
    ap.add_argument("--seed", type=int, default=266)
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("--shape", action="append", choices=sorted(SHAPES) + sorted(NATIVE_SHAPES))
    ap.add_argument("--native-against", help="a scratch namespace of the same data with 4.8.0's Exec and Gen: "
                    "measure the native_* shapes against it")
    ap.add_argument("--budget", type=float, help="on/off - 1 a shape may reach (default: 0.05 with %%All, else 0.15)")
    ap.add_argument("--noisy-load", type=float, default=16.0,
                    help="a run is noisy when the 1-minute load average before or after an execution passes this")
    ap.add_argument("--out")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    ns = os.environ.get("IVG_NAMESPACE", "")
    if not ns.startswith("IVG470"):
        raise SystemExit("IVG_NAMESPACE must name an IVG470* scratch namespace")
    port = int(os.environ.get("IVG_PORT", "31972"))
    conn, native = _connect(ns, port)
    doc = {"namespace": ns, "nodes": args.nodes, "runs": args.runs, "warm": args.warm}
    if args.setup:
        t0 = time.perf_counter()
        doc["marked"] = setup(conn, native, args.nodes, args.seed)
        doc["setup_s"] = round(time.perf_counter() - t0, 1)
        print(f"setup {doc['setup_s']}s marked {doc['marked']}", file=sys.stderr, flush=True)
    roles = caller_roles(native)
    doc["caller"] = {"username": os.environ.get("IRIS_USERNAME", "_SYSTEM"), "roles": roles,
                     "budget": budget_for(roles, args.budget), "budget_overridden": args.budget is not None}
    doc["noisy_load"] = args.noisy_load
    if args.native_against:
        check_native_against(args.native_against, ns)
        off_conn, off_native = _connect(args.native_against, port)
        doc["native_against"] = args.native_against
        doc["shapes"] = measure_native(_native_engine(conn, native), _native_engine(off_conn, off_native), args.runs,
                                       args.warm, args.shape or list(NATIVE_SHAPES), doc["caller"]["budget"],
                                       args.noisy_load, args.seed)
    else:
        doc["shapes"] = measure(conn, args.runs, args.warm, args.shape or list(SHAPES), doc["caller"]["budget"],
                                args.noisy_load, args.seed)
    doc["pass"] = all(v["pass"] for v in doc["shapes"].values())
    text = json.dumps(doc, indent=1, default=str)
    if args.out:
        Path(args.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
