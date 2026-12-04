"""4.8.0, live: a ledger commit or bulk_create_nodes that grows a graph table past the size its statistics were taken
at tunes it (Graph.KG.TableTune), and a commit at 200,000 nodes stays fast.

Schema setup tunes the tables while they are empty. The ledger's lookups by subject (Graph.KG.LedgerApply SetProp,
AddLabel) were then answered from idx_props_key and idx_labels_label, every row holding the key or label: a
1,000-node commit took 5.4 s at 10,000 nodes, 22 s at 50,000 and 81 s at 200,000 (2026-12-03, mac-studio; 4.7.2 the
same), and 0.42 s at each size once the tables were tuned.

The namespace is IVG_RETUNE_NAMESPACE, one of the E2E gate's (tests/e2e/gate.py, group retune480): tuning drops the
namespace's cached plans, and the budget case needs tables that start near empty, so the module has a namespace to
itself. The policy cases set the threshold relative to the counters they find (^IVG.TableTune("cfg")), so they
assert the same thing on a namespace with rows left in it; the budget case needs one whose nodes table has fewer
than 10,000 rows ever inserted (a fresh one: the gate makes it).

The budget case grows the graph through commits by ADMIN_GUIDE section 3's writing role (no %ALTER_TABLE): its
commits tune (GatherTableStats), and the lookups' warm global references show the plan they leave.

Every assertion reads the database after the call: Graph.KG.TableTune.Status (the state), %ExtentMgr.TableStatsInfo
(the statistics TUNE TABLE took), the revision the commit wrote.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid

import pytest

from tests.e2e import own_data_ns
from tests.e2e import reading_role460 as rr
from tests.e2e.tune_probe import load_probe

pytestmark = [pytest.mark.e2e]

VAR = "IVG_RETUNE_NAMESPACE"
SCHEMA = "Graph_KG"
TUNE = "Graph.KG.TableTune"
#: the ceiling for a 1,000-node commit at 200,000 nodes: 0.42 s measured tuned, 81 s untuned (5.4 s at 10,000)
COMMIT_CEILING_S = 2.0


class Env:
    def __init__(self, conn, ns):
        import iris

        from iris_vector_graph import IRISGraphEngine

        self.conn, self.ns = conn, ns
        self.nat = iris.createIRIS(conn)
        self.engine = IRISGraphEngine(conn, embedding_dimension=768, namespace=ns)
        self.engine.initialize_schema()  # capabilities known; the tables tuned as setup leaves them
        self.engine.ledger.enable(max_ops=50_000)
        self.run = uuid.uuid4().hex[:6]

    # -- state
    def status(self) -> dict:
        out = json.loads(self.nat.classMethodValue(TUNE, "Status", SCHEMA))
        return {t["table"]: t for t in out["tables"]}

    def rows(self, table: str = "nodes") -> int:
        """The size Graph.KG.TableTune compares: the highest row ID in the table's data global."""
        return self.status()[table]["rows"]

    def ceiling(self, table: str = "nodes") -> int:
        """The table's $Sequence counter: no row a write makes from now on has a lower ID than this plus one, unless
        a process still holds a range it reserved below it."""
        return max(int(self.nat.get(self.status()[table]["global"]) or 0), self.rows(table))

    def configure(self, first, factor) -> None:
        for key, value in (("first", first), ("factor", factor)):
            if value is None:
                self.nat.kill("^IVG.TableTune", "cfg", key)
            else:
                self.nat.set(int(value), "^IVG.TableTune", "cfg", key)
        self.nat.classMethodValue(TUNE, "Reset", SCHEMA)

    def stats_taken(self, table_class: str = "Graph.KG.nodes"):
        """(ExtentSize, EndTime, UserName) of the last statistics taken for the class, or None."""
        cur = self.conn.cursor()
        try:
            cur.execute("SELECT TOP 1 ExtentSize, EndTime, UserName FROM %ExtentMgr.TableStatsInfo "
                        "WHERE TableStats = ? ORDER BY EndTime DESC", [table_class])
            row = cur.fetchone()
            # read before close: the row dies with it
            out = None if row is None else (int(row[0]), str(row[1]), str(row[2]))
        finally:
            cur.close()
        return out

    # -- writes
    def changeset(self, tag: str, n: int):
        from iris_vector_graph.ledger import Changeset

        cs = Changeset(actor="user:retune", actor_type="user", message=f"retune {tag}")
        for i in range(n):
            cs.create_node(f"rt{self.run}:{tag}:{i}", ["Retune"], {"name": f"n{i}", "k": str(i)})
        return cs

    def commit(self, tag: str, n: int):
        return self.engine.ledger.commit(self.changeset(tag, n))

    def commit_from_objectscript(self, tag: str, n: int, nat=None) -> dict:
        """Graph.KG.Ledger.Commit called as an ObjectScript caller would, with no Python layer reading its answer."""
        cs = self.changeset(tag, n)
        meta = {"fingerprint": cs.fingerprint(), "expected_head": None, "idempotency_key": None,
                "kind": "changeset", "schema": SCHEMA, "staged": False}
        raw = (nat or self.nat).classMethodValue("Graph.KG.Ledger", "Commit", cs.canonical_json(), json.dumps(meta))
        return json.loads(str(raw))

    def bulk(self, tag: str, start: int, stop: int):
        return self.engine.bulk_create_nodes(
            [{"id": f"rt{self.run}:{tag}:{i}", "labels": ["Retune"], "properties": {"name": f"b{i}", "k": str(i)}}
             for i in range(start, stop)])


@pytest.fixture(scope="module")
def env():
    conn, ns = own_data_ns.connect(VAR)
    e = Env(conn, ns)
    try:
        yield e
    finally:
        e.configure(None, None)
        conn.close()


# --------------------------------------------------------------------------- policy (small thresholds)


def test_a_commit_below_the_threshold_tunes_nothing(env):
    # above every ID the 50 rows can take, whichever range the process draws them from
    first = env.ceiling() + 200
    env.configure(first, 10)
    out = env.commit_from_objectscript("below", 50)
    # the threshold is every table's: rdf_props, three rows a node, may be past it; nodes is not
    assert out["ok"] is True and "nodes" not in {t["table"] for t in (out.get("table_stats") or {}).get("tuned", [])}
    st = env.status()["nodes"]
    assert st["rows"] < first and st["due"] == first and st["tuned_rows"] == 0 and st["tuned_at"] == ""


def test_the_commit_that_crosses_it_tunes_once_and_the_next_does_not(env):
    # The process that wrote last (the case above) writes again: its IDs continue above the highest there. One row
    # past the table's size is due.
    first = env.rows() + 1
    env.configure(first, 10)
    before = env.stats_taken()
    out = env.commit_from_objectscript("cross", 120)
    assert out["ok"] is True
    tuned = {t["table"]: t for t in out["table_stats"]["tuned"]}
    assert "nodes" in tuned and out["table_stats"]["failed"] == []
    st = env.status()["nodes"]
    assert st["tuned_rows"] >= first and st["tuned_rows"] == tuned["nodes"]["rows"]
    assert st["due"] == 10 * st["tuned_rows"] and st["error"] == ""
    # the statistics TUNE TABLE took are new, and measured the rows that are there (a sample: the size, roughly)
    taken = env.stats_taken()
    assert taken is not None and taken != before
    cur = env.conn.cursor()
    cur.execute(f"SELECT COUNT(*) FROM {SCHEMA}.nodes")
    count = int(cur.fetchone()[0])
    cur.close()
    assert taken[0] >= count * 0.5, (taken, count)

    out2 = env.commit_from_objectscript("after", 5)
    assert out2["ok"] is True and "table_stats" not in out2
    assert env.status()["nodes"]["tuned_rows"] == st["tuned_rows"]
    assert env.stats_taken() == taken


def test_bulk_create_nodes_tunes_when_it_is_due(env, caplog):
    """The tables are due before the write (first 1); nothing tunes them until bulk_create_nodes asks."""
    env.configure(1, 10)
    assert env.status()["nodes"]["tuned_rows"] == 0
    with caplog.at_level(logging.INFO, logger="iris_vector_graph.table_tune"):
        created = env.bulk("bulk", 0, 150)
    assert len(created) == 150
    st = env.status()["nodes"]
    assert st["tuned_rows"] >= 150, st
    assert any("bulk_create_nodes: tuned Graph_KG.nodes" in r.getMessage() for r in caplog.records)


def test_a_commit_in_the_callers_transaction_leaves_the_tune_to_a_later_write(env):
    env.configure(1, 10)  # every table is due before the commit
    cur = env.conn.cursor()
    cur.execute("START TRANSACTION")
    try:
        env.commit("intxn", 80)
    finally:
        env.conn.commit()
        cur.close()
    assert env.status()["nodes"]["tuned_rows"] == 0  # committed with the caller's transaction, not tuned in it
    out = env.commit_from_objectscript("later", 1)
    assert "nodes" in {t["table"] for t in out["table_stats"]["tuned"]}


def test_a_held_lock_skips_the_tune_and_the_next_write_does_it(env):
    import iris

    env.configure(1, 10)  # due before the commit
    other = iris.connect(own_data_ns.HOST, own_data_ns.PORT, env.ns, "_SYSTEM", "SYS")
    holder = iris.createIRIS(other)
    try:
        holder.lock("", 5, "^IVG.TableTune", "lock", SCHEMA)
        out = env.commit_from_objectscript("busy", 60)
        assert out["ok"] is True and out["table_stats"]["busy"] is True and out["table_stats"]["tuned"] == []
        assert env.status()["nodes"]["tuned_rows"] == 0
    finally:
        holder.unlock("", "^IVG.TableTune", "lock", SCHEMA)
        other.close()
    out = env.commit_from_objectscript("free", 1)
    assert out["table_stats"]["busy"] is False and "nodes" in {t["table"] for t in out["table_stats"]["tuned"]}


def test_a_failed_tune_is_in_the_answer_and_the_state_and_waits_for_twice_the_rows(env):
    """A table whose statistics cannot be taken: a name GatherTableStats refuses (no such table), given a state that
    makes it due (the nodes table's data global, so its size is the nodes table's). The answer names it and IRIS's
    error, the state keeps the error and the rows it failed at, and the table is due again at twice those rows."""
    env.configure(1, 10)
    nodes = env.status()["nodes"]
    from tests.helpers.iris_lines import run

    try:
        # the nodes table's data global, as if `nosuch` held the nodes' rows, due at 1
        run([f'set ^IVG.TableTune("t","{SCHEMA}","nosuch")=$ListBuild("{nodes["global"]}",1,0,"","","","")'],
            env.ns, check=True)
        out = json.loads(str(env.nat.classMethodValue(TUNE, "AfterWrite", SCHEMA, "nosuch")))
        [failed] = out["failed"]
        assert failed["table"] == "nosuch" and failed["rows"] == nodes["rows"] and failed["error"], out
        assert out["tuned"] == [] and out["busy"] is False
        st = json.loads(str(env.nat.classMethodValue(TUNE, "Status", SCHEMA, "nosuch")))["tables"][0]
        assert st["error"] == failed["error"] and st["error_rows"] == nodes["rows"] and st["tuned_rows"] == 0
        assert st["due"] == 2 * nodes["rows"]
        # not tried again until it has twice the rows
        assert env.nat.classMethodValue(TUNE, "AfterWrite", SCHEMA, "nosuch") in ("", None)
    finally:
        env.nat.kill("^IVG.TableTune", "t", SCHEMA, "nosuch")


def test_a_tune_writes_nothing_to_the_device(env):
    """GatherTableStats logs to the null device, not the current one; a Native API caller (and an `iris session` user) reads only the
    answer. The lines run in a process of their own, whose device text is everything written."""
    from tests.helpers.iris_lines import run

    env.configure(1, 10)  # every table due
    out = run(['set r=##class(Graph.KG.TableTune).AfterWrite("Graph_KG")', 'write "<<",r,">>"'], env.ns, check=True)
    text = out.output
    assert text.startswith("<<{"), text[:300]
    report = json.loads(text[2:text.rindex(">>")])
    assert report["failed"] == [] and {t["table"] for t in report["tuned"]} >= {"nodes", "rdf_props", "rdf_labels"}


def test_the_check_reads_a_few_globals_when_nothing_is_due(env):
    """Every commit runs the check: with nothing due it reads the state and the highest row ID of each of the five
    tables, and writes nothing. Measured warm on one process, net of the measuring calls themselves."""
    env.configure(10**12, 10)
    nat = env.nat
    for _ in range(2):  # warm: the state is found once a process
        assert nat.classMethodValue(TUNE, "AfterWrite", SCHEMA) in ("", None)  # Native answers None for ""

    pid = nat.classMethodValue("%SYSTEM.SYS", "ProcessID")

    def grefs():
        return int(nat.classMethodValue("%SYSTEM.Process", "GlobalReferences", pid))

    base = [grefs() for _ in range(4)]
    idle = min(b - a for a, b in zip(base, base[1:]))  # what a measuring call itself costs
    a = grefs()
    assert nat.classMethodValue(TUNE, "AfterWrite", SCHEMA) in ("", None)  # Native answers None for ""
    b = grefs()
    check = (b - a) - idle
    assert check <= 25, (b - a, idle)


# --------------------------------------------------------------------------- the budget


def _timed_commit(env, tag) -> float:
    cs = env.changeset(tag, 1000)
    t = time.perf_counter()
    env.engine.ledger.commit(cs)
    return time.perf_counter() - t


def test_a_1000_node_commit_at_200k_nodes_stays_fast(env, capsys):
    """Grown through commits and bulk_create_nodes alone (no bulk_load_session), from the tables as setup tuned
    them. IVG_RETUNE_FACTOR overrides the factor (0: tune once) to measure whether statistics taken at ~10,000 rows
    keep the commit fast at 200,000."""
    factor = os.environ.get("IVG_RETUNE_FACTOR")
    env.configure(None, None if factor is None else int(factor))
    start = env.rows()
    assert start < 10_000, f"{env.ns}: nodes has {start} rows ever inserted; this case needs a fresh namespace"
    times, t0 = {}, time.perf_counter()
    # 20,000 nodes through commits by ADMIN_GUIDE section 3's writing role, which holds no %ALTER_TABLE: the commit
    # that crosses 10,000 tunes, server-side, after TCOMMIT, as that user (GatherTableStats)
    import iris

    tag = "R480RT"
    user = rr.make_reader(tag, rr.reading_resources(database="RW", namespace=env.ns),
                          sql_privileges=("SELECT", "EXECUTE", "INSERT", "UPDATE", "DELETE"), namespace=env.ns)
    wconn = rr.connect(user, rr.PASSWORD, namespace=env.ns)
    try:
        w = iris.createIRIS(wconn)
        for i in range(4):
            out = env.commit_from_objectscript(f"grow{i}", 5000, nat=w)
            assert out["ok"] is True and not (out.get("table_stats") or {}).get("failed"), out.get("table_stats")
        after_commits = env.status()
        for table, cls in (("nodes", "Graph.KG.nodes"), ("rdf_labels", "Graph.KG.rdflabels"),
                           ("rdf_props", "Graph.KG.rdfprops")):
            assert after_commits[table]["tuned_rows"] >= 10_000 and after_commits[table]["error"] == "", (
                after_commits[table])
            extent, _end, by = env.stats_taken(cls)
            assert extent >= 5_000 and by.upper() == user.upper(), (table, extent, by)
        # the plan the next commit runs: each lookup reads the subject's rows, not every row of the key or label
        load_probe(env.nat)
        grefs = json.loads(str(w.classMethodValue("IVGProbe.Tune", "LookupGrefs")))
        assert grefs["SetProp"] <= 9 and grefs["AddLabel"] <= 9, grefs
    finally:
        wconn.close()
        rr.drop_reader(tag, namespace=env.ns)
        env.nat.classMethodValue("%SYSTEM.OBJ", "Delete", "IVGProbe.Tune", "-d")
    times["20k"] = _timed_commit(env, "t20k")
    size = start + 21_000
    for target, label in ((50_000, "50k"), (200_000, "200k")):
        while size < target:
            n = min(10_000, target - size)
            env.bulk(f"b{size}", 0, n)
            size += n
        times[label] = _timed_commit(env, f"t{label}")
        size += 1000
    grow_s = time.perf_counter() - t0
    st = env.status()
    taken = env.stats_taken()
    with capsys.disabled():
        print(json.dumps({
            "case": "retune-budget", "ns": env.ns, "factor": factor or "default",
            "commit_s": {k: round(v, 3) for k, v in times.items()}, "grow_s": round(grow_s, 1),
            "tables": {t: {k: st[t][k] for k in ("rows", "tuned_rows", "due", "seconds", "error")}
                       for t in ("nodes", "rdf_labels", "rdf_props")},
            "stats_taken_nodes": taken and taken[0]}))
    assert st["nodes"]["rows"] >= 200_000
    assert st["nodes"]["error"] == "" and st["rdf_props"]["error"] == "" and st["rdf_labels"]["error"] == ""
    assert taken is not None and taken[0] >= 5_000  # the statistics are no longer the empty table's
    for label, seconds in times.items():
        assert seconds <= COMMIT_CEILING_S, (label, times)
