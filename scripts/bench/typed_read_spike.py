"""Spec 266 SC-005 gate (T018): the read cost of typed storage's guarded reads, spike on against spike off.

    IVG_NAMESPACE=IVG470R1 IVG_PORT=31972 python scripts/bench/typed_read_spike.py \
        [--nodes 100000] [--runs 10] [--warm 2] [--setup] [--shape NAME ...] [--mode guard|rowid] [--key-flag] [--out FILE]

Scratch namespace only (scripts/dev/make_scratch_namespace.py, with this checkout installed). `--setup` empties the
graph tables and the marker globals, then loads `--nodes` nodes of label L (properties id, a, b, c, p) and as many R
relationships (one qualifier leaf p) through `bulk_create_nodes` / `bulk_create_edges`, sets markers in
^IVG.PropType / ^IVG.QualType for the values the data calls marked strings, and tunes the tables. The value mix is
the realistic one of `MIX` below: mostly plain strings and numbers, some booleans, lists and maps (which the guard lets
through and the lookup finds unmarked), and about 1% marked strings.

Each shape is translated twice by this checkout's translator, `translator.TYPED_READS` off and on, and the two SQL
statements are run alternately (off-on, then on-off) `--runs` times after `--warm` unmeasured runs each, through the
DB-API with every row fetched. The answer is the median of each arm, its spread (min, max, and the interquartile
range), and on/off - 1; a shape passes when its on median is within 5% of its off median. Prints one JSON document
and writes it to `--out` when given; the first run of each shape also counts the cells the two arms answer
differently (the marked values, and no other). `--mode` picks the on arm's spelling (translator.TYPED_READS_MODE:
"guard", a SQL CASE in front of CY_TYPED_T / CY_SORT_T; "rowid", CY_TYPED_ID / CY_SORT_ID of the row's %ID);
`--key-flag` adds research R2's per-key flag (only keys holding a marker are read typed).
"""

from __future__ import annotations

import argparse
import json
import os
import random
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
        if "_T(" in ddl.split("LANGUAGE", 1)[0] and "FUNCTION Graph_KG.CY_" in ddl:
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


#: Set by main: the translator's TYPED_READS_MODE for the "on" arm, and the per-key flag's keys (None: not used).
ON_MODE = "guard"
ON_KEYS = None


def marked_keys(native) -> set:
    """The keys that hold any node marker (the per-key flag of research R2, read from ^IVG.PropType itself)."""
    keys, g = set(), ""
    while True:
        g = native.nextSubscript(False, "^IVG.PropType", g)
        if g is None:
            break
        s = ""
        while True:
            s = native.nextSubscript(False, "^IVG.PropType", g, s)
            if s is None:
                break
            k = ""
            while True:
                k = native.nextSubscript(False, "^IVG.PropType", g, s, k)
                if k is None:
                    break
                keys.add(k)
    return keys


def _translate(cypher: str, on: bool):
    from iris_vector_graph.cypher import translator
    from iris_vector_graph.cypher.parser import parse_query

    translator.TYPED_READS, translator.TYPED_READS_MODE, translator.TYPED_KEYS = on, ON_MODE, ON_KEYS
    try:
        r = translator.translate_to_sql(parse_query(cypher), {})
    finally:
        translator.TYPED_READS, translator.TYPED_KEYS = False, None
    sql = r.sql if isinstance(r.sql, str) else r.sql[-1]
    params = r.parameters[0] if r.parameters and isinstance(r.parameters[0], list) else list(r.parameters or [])
    return sql, params


def _run(cur, sql, params):
    t0 = time.perf_counter()
    cur.execute(sql, params)
    rows = cur.fetchall()
    return time.perf_counter() - t0, rows


def _stats(xs):
    xs = sorted(xs)
    q = statistics.quantiles(xs, n=4) if len(xs) >= 4 else [xs[0], statistics.median(xs), xs[-1]]
    return {"median": statistics.median(xs), "min": xs[0], "max": xs[-1], "q1": q[0], "q3": q[2],
            "runs": [round(x, 4) for x in xs]}


def measure(conn, runs: int, warm: int, shapes) -> dict:
    cur = conn.cursor()
    out = {}
    for name in shapes:
        off_sql, off_p = _translate(SHAPES[name], False)
        on_sql, on_p = _translate(SHAPES[name], True)
        for _ in range(warm):
            _run(cur, off_sql, off_p)
            _run(cur, on_sql, on_p)
        t_off, t_on = [], []
        n_rows, diff_cells = None, 0
        for k in range(runs):
            order = ((off_sql, off_p, t_off), (on_sql, on_p, t_on))
            if k % 2:
                order = order[::-1]
            got = {}
            for sql, p, acc in order:
                dt, rows = _run(cur, sql, p)
                acc.append(dt)
                got[id(acc)] = rows
            if k == 0:
                a, b = got[id(t_off)], got[id(t_on)]
                n_rows = (len(a), len(b))
                if name != "order_by":
                    diff_cells = sum(x != y for ra, rb in zip(a, b) for x, y in zip(ra, rb))
        so, sn = _stats(t_off), _stats(t_on)
        delta = sn["median"] / so["median"] - 1
        out[name] = {"off": so, "on": sn, "delta": round(delta, 4), "pass": delta <= 0.05, "rows": n_rows,
                     "cells_differing": diff_cells, "sql_on": on_sql}
        print(f"{name:12s} off {so['median']:.4f}s [{so['min']:.4f}-{so['max']:.4f}]  on {sn['median']:.4f}s "
              f"[{sn['min']:.4f}-{sn['max']:.4f}]  delta {delta * 100:+.2f}%  rows {n_rows}", file=sys.stderr, flush=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--nodes", type=int, default=100000)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--warm", type=int, default=2)
    ap.add_argument("--seed", type=int, default=266)
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("--shape", action="append", choices=sorted(SHAPES))
    ap.add_argument("--mode", choices=("guard", "rowid"), default="guard", help="the on arm's TYPED_READS_MODE")
    ap.add_argument("--key-flag", action="store_true", help="the on arm reads typed only the keys holding a marker")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    global ON_MODE, ON_KEYS
    ns = os.environ.get("IVG_NAMESPACE", "")
    if not ns.startswith("IVG470"):
        raise SystemExit("IVG_NAMESPACE must name an IVG470* scratch namespace")
    conn, native = _connect(ns, int(os.environ.get("IVG_PORT", "31972")))
    ON_MODE = args.mode
    doc = {"namespace": ns, "nodes": args.nodes, "runs": args.runs, "warm": args.warm, "mode": args.mode}
    if args.setup:
        t0 = time.perf_counter()
        doc["marked"] = setup(conn, native, args.nodes, args.seed)
        doc["setup_s"] = round(time.perf_counter() - t0, 1)
        print(f"setup {doc['setup_s']}s marked {doc['marked']}", file=sys.stderr, flush=True)
    if args.key_flag:
        ON_KEYS = marked_keys(native)
        doc["key_flag"] = sorted(ON_KEYS)
    doc["shapes"] = measure(conn, args.runs, args.warm, args.shape or list(SHAPES))
    doc["pass"] = all(v["pass"] for v in doc["shapes"].values())
    text = json.dumps(doc, indent=1, default=str)
    if args.out:
        Path(args.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
