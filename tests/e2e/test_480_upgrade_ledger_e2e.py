"""4.8.0 (spec 265 story 1 scenario 8, FR-006, FR-009; story 7): a ledger written by 4.7.2 upgrades in place. Live.

The starting point is 4.7.2's own code, not a ledger made to look old: `scripts/fixtures/build_release_namespace.py`
checks the tag out, sets a scratch namespace up with it, and runs `run_legacy_history` through it (rows written before
the ledger, the ledger enabled, four changesets, an erase and a redaction; the history is spelled out in
`_legacy_history_child`). Then this checkout upgrades the namespace in place: `initialize_schema()`, the call the
upgrade notes name, which seals the ledger (FR-006); `ledger.seal()` after it finds nothing to do. A second 4.7.2 ledger
gets this checkout's classes without setup (`deploy_packaged_classes`, as an operator who compiles the classes some
other way does): it stays unsealed until its first commit seals it.

Two scratch namespaces, each dropped and made anew by the fixture (IVG_NS_IVG470UP: the legacy one; IVG_NS_IVG470UPL: a
fresh deploy for comparison):

    export IVG_NS_IVG470UP=IVG470UP IVG_NS_IVG470UPL=IVG470UPL IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972
    .venv/bin/pytest tests/e2e/test_480_upgrade_ledger_e2e.py -p no:cacheprovider

The answers come from what the legacy history built, written out by hand below (GRAPH_AT_SEAL, GRAPH_AFTER). The roots
are computed with `tests.unit.test_480_ledger_state_root._ref_root`, the plain-hashlib implementation of
docs/ledger-state-root.md, never from IVG's own roots.
"""

from __future__ import annotations

import os
import re

import pytest

from tests.e2e import ns262, scratch_vars

pytestmark = [
    pytest.mark.e2e,
    ns262.requires_container,
    scratch_vars.requires("IVG_NS_IVG470UP", "IVG_NS_IVG470UPL"),
]

NS = os.environ.get("IVG_NS_IVG470UP", "")
NS_FRESH = os.environ.get("IVG_NS_IVG470UPL", "")
SCHEMA = "Graph_KG"
TABLES = ("nodes", "rdf_edges", "rdf_props", "rdf_labels", "ledger_revisions", "ledger_stats")
#: What the upgrade adds, and what a ledger written before it lacks.
NEW_CLASSES = ("Graph.KG.LedgerChain", "Graph.KG.LedgerState", "Graph.KG.LedgerShapeLog")
#: 4.8.0 adds these columns to ledger_revisions (spec 265 story 8); a revision written before it holds NULL in each.
NEW_COLUMNS = {"obs_instance", "obs_connection", "obs_read_ms"}

# The graph the 4.7.2 history leaves at its head (revision 6), by hand from `_legacy_history_child`. t1|* were erased
# and redacted; c:1 was deleted in revision 4. `create_node` also stores an `id` property (a copy of the node id, in
# rdf_props); `id` is a reserved name (replay.RESERVED_PROPERTIES), not graph content, so the ledger and its root never
# hold it.
GRAPH_AT_SEAL = (
    {
        "pre:a": (["Person", "Employee"], {"name": "Ada", "age": "41"}),
        "pre:b": (["Person"], {"name": "Zoë"}),
    },
    {("pre:a", "KNOWS", "pre:b", None): {"since": "1990"}},
)
# ... and after the one changeset committed on 4.8.0 after the seal.
GRAPH_AFTER = (
    {
        **GRAPH_AT_SEAL[0],
        "pre:b": (["Person"], {"name": "Zoë", "age": "7"}),
        "post:n": (["Late"], {"s": "é"}),
    },
    {**GRAPH_AT_SEAL[1], ("post:n", "KNOWS", "pre:a", None): {"w": "9"}},
)


def _hand_root(graph) -> str:
    from tests.unit.test_480_ledger_state_root import _ref_root

    return _ref_root(*graph)


# --------------------------------------------------------------------------- #
# what the namespace holds
# --------------------------------------------------------------------------- #


def _dump_table(conn, table):
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM {SCHEMA}.{table}")
    cols = [d[0] for d in cur.description]
    return cols, sorted((tuple(repr(v) for v in row) for row in cur.fetchall()))


def _dump_global(nat, name):
    """{subscripts: value} of every valued node under `name`."""
    out = {}

    def walk(prefix):
        current = nat.nextSubscript(False, name, *prefix, "")
        while current is not None and current != "":
            subs = prefix + (current,)
            if int(nat.isDefined(name, *subs)) in (1, 11):
                try:
                    out[subs] = repr(nat.getBytes(name, *subs))
                except Exception:
                    out[subs] = repr(nat.getString(name, *subs))
            walk(subs)
            current = nat.nextSubscript(False, name, *prefix, current)

    walk(())
    return out


def _snapshot(conn):
    nat = ns262.native(conn)
    return {
        "tables": {t: _dump_table(conn, t) for t in TABLES},
        "ledger": _dump_global(nat, "^IVG.Ledger"),
        "kg": _dump_global(nat, "^KG"),
        "classes": _classes(conn),
    }


#: `Graph.KG.docs.<random>` and `Graph.KG.rdfprops.<random>`: the classes a table's indices compile into, named afresh
#: by each namespace that makes them.
_GENERATED = re.compile(r"^Graph\.KG\.[a-z_]+\.[A-Za-z0-9]+$")


def _classes(conn):
    names = {str(r[0]) for r in ns262.rows(conn, "SELECT Name FROM %Dictionary.CompiledClass WHERE Name %STARTSWITH 'Graph.KG.'")}
    return {n for n in names if not _GENERATED.match(n)}


def _kg_part(snap, part):
    return {k: v for k, v in snap["kg"].items() if k[:1] == (part,)}


def _same_old_columns(before, after, table):
    """Every row `before` holds is in `after`, column for column, on the columns `before` has."""
    (cols_b, rows_b), (cols_a, rows_a) = before["tables"][table], after["tables"][table]
    idx = [cols_a.index(c) for c in cols_b]
    return rows_b == sorted(tuple(row[i] for i in idx) for row in rows_a), cols_a


# --------------------------------------------------------------------------- #
# the whole upgrade, once
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def up():
    import iris_vector_graph
    from build_release_namespace import build, run_legacy_history

    from iris_vector_graph import IRISGraphEngine
    from iris_vector_graph._engine.class_deploy import deploy_packaged_classes
    from iris_vector_graph.ledger import Changeset
    from iris_vector_graph.ledger.errors import LedgerNotSealedError

    assert str(iris_vector_graph.__file__).startswith(str(ns262.REPO)), iris_vector_graph.__file__
    ev = {}
    build("v4.7.2", NS, seed=False)
    ev["legacy"] = run_legacy_history("v4.7.2", NS)
    conn = ns262.connect(NS)
    nat = ns262.native(conn)
    ev["before"] = _snapshot(conn)
    engine = IRISGraphEngine(conn, embedding_dimension=8, namespace=NS, native_cypher=False)
    led = engine.ledger

    ev["dry"] = engine.initialize_schema(dry_run=True)
    ev["after_dry"] = _snapshot(conn)
    ev["status"] = engine.initialize_schema()
    ev["mid"] = _snapshot(conn)
    ev["status_again"] = engine.initialize_schema()
    ev["mid_again"] = _snapshot(conn)

    ev["stats0"] = led.stats()
    ev["v0"] = led.verify()
    ev["head0"] = led.head()
    ev["history0"] = sorted(led.history(limit=50).revisions, key=lambda r: r.seq)
    ev["reconstruct0"] = _reconstruct(led, ev["history0"][4].revision_id)
    ev["anchor0"] = led.anchor()

    ev["seal1"] = led.seal()
    ev["post"] = _snapshot(conn)
    ev["v1"] = led.verify()
    ev["anchor"] = led.anchor()
    ev["seal2"] = led.seal()
    ev["head_after_seal2"] = led.head()
    ev["post2"] = _snapshot(conn)

    # tampering with the sealed history, one edit at a time, each put back before the next
    ev["tamper"] = _tamper(conn, nat, led)
    ev["v_restored"] = led.verify(anchor=ev["anchor"])

    cs = Changeset(actor="user:ada", actor_type="user", message="after the upgrade")
    cs.create_node("post:n", ["Late"], {"s": "é"})
    cs.create_relationship("post:n", "KNOWS", "pre:a", {"w": "9"})
    cs.set_property("pre:b", "age", "7")
    ev["after"] = led.commit(cs).revision
    ev["v2"] = led.verify()
    ev["roots"] = {r.seq: led.state_root(r.revision_id) for r in led.history(limit=50).revisions if r.seq >= 6}
    ev["history2"] = sorted(led.history(limit=50).revisions, key=lambda r: r.seq)
    ev["classes_up"] = _classes(conn)
    ev["tables_up"] = ns262.rows(conn, "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ? "
                                       "AND TABLE_TYPE = 'BASE TABLE' ORDER BY 1", [SCHEMA])
    conn.close()

    # a second 4.7.2 ledger with this checkout's classes and no setup: unsealed until its first commit on 4.8.0, which
    # seals it in the same transaction
    build("v4.7.2", NS_FRESH, seed=False)
    run_legacy_history("v4.7.2", NS_FRESH)
    cconn = ns262.connect(NS_FRESH)
    deployed = deploy_packaged_classes(cconn)
    assert deployed is not None and not deployed.failed, deployed
    cengine = IRISGraphEngine(cconn, embedding_dimension=8, namespace=NS_FRESH, native_cypher=False)
    cled = cengine.ledger
    unsealed = {"verify": cled.verify(), "head": cled.head(), "classes": _classes(cconn)}
    unsealed["history"] = sorted(cled.history(limit=50).revisions, key=lambda r: r.seq)
    unsealed["reconstruct"] = _reconstruct(cled, unsealed["history"][4].revision_id)
    try:
        cled.anchor()
        unsealed["anchor_error"] = None
    except LedgerNotSealedError as exc:
        unsealed["anchor_error"] = exc
    ev["unsealed"] = unsealed
    cs = Changeset(actor="user:ada", actor_type="user", message="after the upgrade")
    cs.create_node("post:n", ["Late"], {"s": "é"})
    cs.create_relationship("post:n", "KNOWS", "pre:a", {"w": "9"})
    cs.set_property("pre:b", "age", "7")
    cengine.ledger.commit(cs)
    ev["commit_seals"] = {
        "history": sorted(cengine.ledger.history(limit=50).revisions, key=lambda r: r.seq),
        "verify": cengine.ledger.verify(),
        "seal": cengine.ledger.seal(),
    }
    cconn.close()

    # a fresh namespace of this checkout, for comparison
    ns262.recreate(NS_FRESH)
    fconn = ns262.connect(NS_FRESH)
    fengine = IRISGraphEngine(fconn, embedding_dimension=8, namespace=NS_FRESH, native_cypher=False)
    ev["fresh_status"] = fengine.initialize_schema()
    ev["fresh_classes"] = _classes(fconn)
    ev["fresh_tables"] = ns262.rows(fconn, "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ? "
                                           "AND TABLE_TYPE = 'BASE TABLE' ORDER BY 1", [SCHEMA])
    fled = fengine.ledger
    fled.enable()
    ev["fresh_verify"] = fled.verify()
    ev["fresh_anchor"] = fled.anchor()
    ev["fresh_seal"] = fled.seal()
    cs = Changeset(actor="user:ada", actor_type="user")
    cs.create_node("f:1", ["Thing"], {"k": "v"})
    fled.commit(cs)
    ev["fresh_verify2"] = fled.verify()
    ev["fresh_history"] = sorted(fled.history(limit=50).revisions, key=lambda r: r.seq)
    fnat = ns262.native(fconn)
    ev["fresh_shapes_set"] = _can_write_shape_log(fnat)
    fconn.close()
    yield ev


def _reconstruct(led, revision_id):
    """The nodes and relationships `reconstruct(revision_id)` gives, comparable by value."""
    state = led.reconstruct(revision_id)
    return ({i: (sorted(n.labels), dict(n.props)) for i, n in state.nodes.items()},
            sorted((st.s, st.p, st.o) for st in state.statements.values()))


def _can_write_shape_log(nat) -> bool:
    """`Graph.KG.LedgerShapeLog.Record` works in the namespace: it writes ^IVG.LedgerShapes, which the namespace's
    database must hold."""
    out = nat.classMethodValue("Graph.KG.LedgerShapeLog", "Record", "r" * 32, "d" * 64)
    ok = out == "ok" and nat.classMethodValue("Graph.KG.LedgerShapeLog", "Get", "r" * 32) == "d" * 64
    nat.classMethodValue("Graph.KG.LedgerShapeLog", "Clear")
    return bool(ok)


def _tamper(conn, nat, led):
    """One stored edit at a time in the span the seal hashed after the fact, then put back. Returns the reports."""
    import iris

    from iris_vector_graph.ledger import chain as C

    out = {}

    def rec_set(seq, ordinal, element, text):
        rec = iris.IRISList(nat.getBytes("^IVG.Ledger", "rec", seq, ordinal))
        was = rec.get(element)
        rec.set(element, text)
        nat.set(rec.getBuffer(), "^IVG.Ledger", "rec", seq, ordinal)
        return was

    # 1. one character of one record: revision 3's first record is set_prop age = "41"; the new value is element 6
    was = rec_set(3, 1, 6, "S42")
    out["record"] = led.verify()
    rec_set(3, 1, 6, was)

    # 2. the same, and the stored digest rewritten to match it: the digests the chain hashed no longer add up
    old_rd = nat.getString("^IVG.Ledger", "rd", 3, 1)
    rec_set(3, 1, 6, "S42")
    nat.set(_digest_now(conn, nat, 3, 1), "^IVG.Ledger", "rd", 3, 1)
    out["record_and_digest"] = led.verify()
    nat.set(old_rd, "^IVG.Ledger", "rd", 3, 1)
    rec_set(3, 1, 6, was)

    # 3. the whole chain of revisions 3 to 6 rewritten consistently over the edited record: only the seal, which holds
    # the old tip, can say so. Everything it needs is read from the ledger and put back afterwards.
    saved_chain = {s: nat.getBytes("^IVG.Ledger", "chain", s) for s in range(3, 8)}
    saved_rd = nat.getString("^IVG.Ledger", "rd", 3, 1)
    rows = {e["seq"]: e for e in led._call_json("Inspect", 1, 50, cls="Graph.KG.LedgerChain")["revisions"]}
    rec_set(3, 1, 6, "S42")
    new_digest = _digest_now(conn, nat, 3, 1)
    nat.set(new_digest, "^IVG.Ledger", "rd", 3, 1)
    prev = rows[2]["chain"]["hash"]
    for seq in range(3, 7):
        e = rows[seq]
        ordinals = range(1, e["op_count"] + 1)
        digests = [nat.getString("^IVG.Ledger", "rd", seq, o) for o in ordinals]
        acc = C.records_digest(digests)
        h = C.chain_hash(prev, seq, e["kind"], e["committed_ms"], e["actor"], e["actor_type"], e["conn_user"],
                         e["op_count"], e["chain"]["state_root"], acc)
        link = iris.IRISList()
        for v in (prev, h, e["chain"]["state_root"], acc):
            link.add(v)
        nat.set(link.getBuffer(), "^IVG.Ledger", "chain", seq)
        prev = h
    out["rewritten_chain"] = led.verify()
    # an anchor kept from before the rewriting names the hash revision 6 had
    out["rewritten_chain_anchor"] = led.verify(anchor=C.Anchor(seq=6, hash=rows[6]["chain"]["hash"]))
    for seq, buf in saved_chain.items():
        nat.set(buf, "^IVG.Ledger", "chain", seq)
    nat.set(saved_rd, "^IVG.Ledger", "rd", 3, 1)
    rec_set(3, 1, 6, was)
    return out


def _digest_now(conn, nat, seq, ordinal) -> str:
    return nat.classMethodValue("Graph.KG.LedgerChain", "RecordDigest", seq, ordinal)


# --------------------------------------------------------------------------- #
# the starting point is a 4.7.2 ledger
# --------------------------------------------------------------------------- #


def test_the_starting_point_is_a_ledger_4_7_2_wrote(up):
    kinds = [(seq, kind) for seq, _rid, kind in up["legacy"]["revisions"]]
    assert kinds == [(1, "genesis"), (2, "changeset"), (3, "changeset"), (4, "changeset"), (5, "changeset"),
                     (6, "redaction")]
    before = up["before"]
    assert not any(c in before["classes"] for c in NEW_CLASSES)
    assert not any(k[:1] == ("chain",) or k[:1] == ("rd",) for k in before["ledger"])  # no chain, no digests
    cols = before["tables"]["ledger_revisions"][0]
    assert NEW_COLUMNS.isdisjoint(c.lower() for c in cols)


# --------------------------------------------------------------------------- #
# (b) initialize_schema() on a namespace that already holds IVG data
# --------------------------------------------------------------------------- #


def test_a_dry_run_changes_nothing_in_the_namespace(up):
    assert up["after_dry"] == up["before"]


def test_a_dry_run_says_it_would_seal_the_ledger(up):
    plan = up["dry"]["ledger_seal"]
    assert (plan["action"], plan["sealed_through"], plan["seal_seq"]) == ("would_seal", 6, 7)


def test_initialize_schema_adds_the_new_classes(up):
    assert set(NEW_CLASSES) <= up["mid"]["classes"]
    assert up["status"]["objectscript_deployed"]


def test_initialize_schema_loses_no_row_and_changes_none(up):
    for table in ("nodes", "rdf_edges", "rdf_props", "rdf_labels"):
        assert up["mid"]["tables"][table] == up["before"]["tables"][table], table
        assert up["before"]["tables"][table][1], f"the fixture has no row in {table}"


def test_ledger_revisions_keeps_every_old_column_and_gains_the_new_ones_empty(up):
    """The six rows 4.7.2 wrote, column for column, and the seal's row (revision 7) added by setup."""
    (cols_b, rows_b), (cols_a, rows_a) = up["before"]["tables"]["ledger_revisions"], up["mid"]["tables"]["ledger_revisions"]
    idx = [cols_a.index(c) for c in cols_b]
    assert set(rows_b) <= {tuple(row[i] for i in idx) for row in rows_a}
    assert len(rows_b) == 6 and len(rows_a) == 7
    assert NEW_COLUMNS <= {c.lower() for c in cols_a}
    for name in NEW_COLUMNS:
        i = [c.lower() for c in cols_a].index(name)
        assert {row[i] for row in rows_a} <= {"None", "''"}, name


def test_ledger_stats_keeps_every_old_column(up):
    """The counters row 4.7.2 wrote (one row): head, commit counts, the last verify and the enabled time. Every old
    column is as it was but the two the seal's revision moves, the head and the commit count, each by one."""
    (cols_b, [row_b]), (cols_a, rows_a) = up["before"]["tables"]["ledger_stats"], up["mid"]["tables"]["ledger_stats"]
    [row_a] = rows_a
    after = {c.lower(): v for c, v in zip(cols_a, row_a)}
    for c, v in zip(cols_b, row_b):
        if c.lower() in ("head_seq", "commits_ok"):
            assert int(after[c.lower()]) == int(v) + 1, c
        else:
            assert after[c.lower()] == v, c
    assert "unchanged_commits" in after


def test_stats_reads_the_counters_4_7_2_wrote(up):
    """The row as the table holds it before the upgrade (read through SQL), against what `stats()` reports after."""
    cols, rows = up["before"]["tables"]["ledger_stats"]
    [row] = rows
    raw = {c.lower(): v for c, v in zip(cols, row)}
    stats = up["stats0"]  # after setup, whose seal is one more revision
    assert stats.state == "enabled" and stats.head_seq == int(raw["head_seq"]) + 1 == 7
    assert stats.commits_ok == int(raw["commits_ok"]) + 1 > 1
    assert repr(stats.enabled_ms) == raw["enabled_ms"]
    assert repr(stats.last_verify_ms) == raw["last_verify_ms"] and raw["last_verify_ms"] != "None"
    assert stats.last_verify_result == "equal"
    assert stats.unchanged_commits == 0  # a counter 4.7.2 never wrote reads as none counted, not as someone else's value


def test_initialize_schema_seals_the_ledger_once(up):
    seal = up["status"]["ledger_seal"]
    assert (seal["action"], seal["sealed_through"], seal["seal_seq"]) == ("sealed", 6, 7)
    assert not [w for w in up["status"]["warnings"] if "seal" in w]
    mid, before = up["mid"]["ledger"], up["before"]["ledger"]
    # every ^IVG.Ledger node the 4.7.2 ledger held is there with its value, but the head pointer, which names the seal
    for subs, value in before.items():
        if subs != ("head",):
            assert mid.get(subs) == value, subs
    assert {int(k[1]) for k in mid if k[:1] == ("chain",) and len(k) == 2} == {1, 2, 3, 4, 5, 6, 7}
    assert up["head0"].seq == 7
    # ^KG is derived from the rows (setup rebuilds the counters beside it); the adjacency itself is what it was
    for part in ("out", "in"):
        assert _kg_part(up["mid"], part) == _kg_part(up["before"], part) != {}, part


def test_a_second_initialize_schema_changes_nothing(up):
    assert up["status_again"]["ledger_seal"]["action"] == "none"
    assert up["mid_again"]["tables"] == up["mid"]["tables"]
    assert up["mid_again"]["ledger"] == up["mid"]["ledger"]
    assert up["mid_again"]["classes"] == up["mid"]["classes"]


def test_the_namespace_holds_the_same_ledger_classes_and_tables_as_a_fresh_deploy(up):
    assert up["classes_up"] == up["fresh_classes"]
    assert up["tables_up"] == up["fresh_tables"]
    assert up["fresh_shapes_set"]


# --------------------------------------------------------------------------- #
# (a) a 4.7.2 ledger with 4.8.0's classes and no setup: unsealed until its first commit
# --------------------------------------------------------------------------- #


def test_the_unsealed_namespace_has_the_new_classes(up):
    assert set(NEW_CLASSES) <= up["unsealed"]["classes"]


def test_before_the_seal_verify_says_unsealed_and_not_intact(up):
    report = up["unsealed"]["verify"]
    assert report.chain.status == "unsealed"
    assert not report.chain.intact and not report.ok
    assert report.chain.failures == []  # a ledger that was never sealed is not a broken one
    assert report.result == "equal"  # the store is what the 4.7.2 history says


def test_before_the_seal_the_history_reads_as_it_did(up):
    got = up["unsealed"]
    assert [r.kind for r in got["history"]] == [k for _s, _r, k in up["legacy"]["revisions"]]
    assert got["head"].seq == 6 and got["head"].chain_hash is None


def test_before_the_seal_there_is_no_anchor_to_keep(up):
    error = up["unsealed"]["anchor_error"]
    assert error is not None and "seal()" in str(error)


# --------------------------------------------------------------------------- #
# (a) the seal setup made
# --------------------------------------------------------------------------- #


def _expected_revision_5(rec):
    """Revision 5, by hand: pre:a and pre:b as they were (c:1 was deleted in 4). The tenant's three nodes and their
    relationship were created in 2 and 5, and the redaction in 6 tombstoned every record of them: a tombstone keeps the
    record's digest and nothing to replay, so they are not in the reconstruction."""
    nodes, rels = rec
    assert nodes == {
        "pre:a": (["Employee", "Person"], {"name": "Ada", "age": "41"}),
        "pre:b": (["Person"], {"name": "Zoë"}),
    }
    assert rels == [("pre:a", "KNOWS", "pre:b")]


def test_a_past_revision_reconstructs_from_the_4_7_2_records_before_and_after_the_seal(up):
    _expected_revision_5(up["unsealed"]["reconstruct"])
    _expected_revision_5(up["reconstruct0"])


def test_after_setup_the_history_is_the_4_7_2_history_and_the_seal(up):
    assert [(r.seq, r.revision_id, r.kind) for r in up["history0"][:6]] == [tuple(r) for r in up["legacy"]["revisions"]]
    assert [(r.seq, r.kind, r.actor) for r in up["history0"][6:]] == [(7, "seal", "system:ledger-seal")]
    assert up["head0"].seq == 7 and up["head0"].chain_hash
    assert up["anchor0"].seq == 7 and up["anchor0"].hash == up["head0"].chain_hash


def test_after_setup_verify_is_intact_and_names_the_sealed_span(up):
    report = up["v0"]
    assert report.ok, [str(f) for f in report.chain.failures] + [str(report.roots)]
    assert (report.chain.status, report.chain.sealed_through, report.chain.original_from) == ("intact", 6, 7)
    assert report.result == "equal"


def test_seal_after_setup_writes_nothing(up):
    seal = up["seal1"]
    assert not seal.created and (seal.seal_seq, seal.sealed_through) == (7, 6)
    assert up["post"]["ledger"] == up["mid"]["ledger"]
    assert [(r.seq, r.kind) for r in up["history2"] if r.seq >= 7] == [(7, "seal"), (8, "changeset")]
    assert [r.kind for r in up["history2"]].count("seal") == 1


def test_the_seal_edits_no_earlier_revision_row_record_or_graph_row(up):
    before, post = up["before"], up["post"]
    for table in ("nodes", "rdf_edges", "rdf_props", "rdf_labels"):
        assert post["tables"][table] == before["tables"][table], table
    same, _cols = _same_old_columns(before, post, "ledger_revisions")
    # the old rows are all there on the old columns; the seal's own row is the one added
    (cols_b, rows_b), (cols_p, rows_p) = before["tables"]["ledger_revisions"], post["tables"]["ledger_revisions"]
    idx = [cols_p.index(c) for c in cols_b]
    assert set(rows_b) <= {tuple(row[i] for i in idx) for row in rows_p} and len(rows_p) == len(rows_b) + 1, same
    # every ^IVG.Ledger node the 4.7.2 ledger held is still there with its value, but the head pointer
    for subs, value in before["ledger"].items():
        if subs == ("head",):
            continue
        assert post["ledger"].get(subs) == value, subs
    for part in ("out", "in"):
        assert _kg_part(post, part) == _kg_part(before, part)


def test_after_the_seal_verify_is_intact_and_says_which_span_was_sealed(up):
    report = up["v1"]
    assert report.ok, [str(f) for f in report.chain.failures] + [str(report.roots)]
    assert report.chain.status == "intact"
    assert (report.chain.sealed_through, report.chain.original_from) == (6, 7)
    assert report.chain.revisions_checked == 7


def test_a_second_seal_writes_nothing(up):
    again = up["seal2"]
    assert not again.created and again.seal_seq == 7 and again.sealed_through == 6
    assert up["head_after_seal2"].seq == 7
    assert up["post2"]["ledger"] == up["post"]["ledger"]
    # ledger_stats holds when verify() last ran, and verify() ran between the two snapshots
    for table in ("nodes", "rdf_edges", "rdf_props", "rdf_labels", "ledger_revisions"):
        assert up["post2"]["tables"][table] == up["post"]["tables"][table], table


def test_the_anchor_taken_after_the_seal_verifies(up):
    assert up["anchor"].seq == 7
    assert up["v_restored"].ok  # with the anchor, after the tampering below was put back


# --------------------------------------------------------------------------- #
# (a) tampering with the span the seal hashed
# --------------------------------------------------------------------------- #


def test_one_edited_byte_in_the_sealed_span_names_the_revision_and_the_record(up):
    report = up["tamper"]["record"]
    assert not report.ok and report.chain.status == "broken"
    [f] = [f for f in report.chain.failures if f.kind == "record_digest_mismatch"]
    assert (f.seq, f.ordinal) == (3, 1) and f.revision_id == up["legacy"]["revisions"][2][1]
    assert report.result == "diverges"  # and the replay of the store says the same from the other side


def test_an_edit_with_its_digest_rewritten_is_still_found_at_the_revision(up):
    report = up["tamper"]["record_and_digest"]
    assert not report.ok
    assert [(f.kind, f.seq) for f in report.chain.failures] == [("record_digests_changed", 3)]


def test_a_chain_rewritten_consistently_over_the_edit_is_found_at_the_seal(up):
    report = up["tamper"]["rewritten_chain"]
    assert not report.ok
    seal_rid = [r.revision_id for r in up["history2"] if r.seq == 7][0]
    [f] = [f for f in report.chain.failures if f.seq == 7]
    assert f.kind == "link_broken" and f.revision_id == seal_rid
    assert all(f.seq == 7 for f in report.chain.failures)
    anchored = up["tamper"]["rewritten_chain_anchor"]
    assert any(f.kind == "anchor_hash_differs" for f in anchored.chain.failures)


# --------------------------------------------------------------------------- #
# (a) state roots from the seal on, against the hand-kept graph
# --------------------------------------------------------------------------- #


def test_the_seal_records_the_root_of_the_hand_kept_graph(up):
    assert up["v1"].chain.state_roots[7] == _hand_root(GRAPH_AT_SEAL)
    assert up["roots"][7] == _hand_root(GRAPH_AT_SEAL)


def test_a_commit_after_the_seal_records_the_root_of_the_hand_kept_graph(up):
    assert up["v2"].chain.state_roots[8] == _hand_root(GRAPH_AFTER)
    assert up["roots"][8] == _hand_root(GRAPH_AFTER)


def test_the_root_of_the_redaction_revision_is_computed_on_demand_from_the_remaining_records(up):
    # revision 6 recorded none (it was hashed after the fact); the construction still gives it a root: the live graph
    assert up["roots"][6] == _hand_root(GRAPH_AT_SEAL)


def test_the_revisions_the_seal_hashed_after_the_fact_record_no_root(up):
    assert sorted(up["v2"].chain.state_roots) == [7, 8]


def test_verify_after_a_commit_on_the_upgraded_ledger_is_ok(up):
    report = up["v2"]
    assert report.ok, [str(f) for f in report.chain.failures] + [str(report.roots)]
    assert (report.chain.sealed_through, report.chain.original_from) == (6, 7)


def test_the_first_commit_on_an_unsealed_4_7_2_ledger_seals_it_once_in_the_same_transaction(up):
    got = up["commit_seals"]
    assert [(r.seq, r.kind) for r in got["history"]] == [
        (1, "genesis"), (2, "changeset"), (3, "changeset"), (4, "changeset"), (5, "changeset"), (6, "redaction"),
        (7, "seal"), (8, "changeset"),
    ]
    report = got["verify"]
    assert report.ok, [str(f) for f in report.chain.failures] + [str(report.roots)]
    assert (report.chain.sealed_through, report.chain.original_from) == (6, 7)
    assert report.chain.state_roots[8] == _hand_root(GRAPH_AFTER)
    assert not got["seal"].created and got["seal"].seal_seq == 7  # nothing left to seal


# --------------------------------------------------------------------------- #
# a fresh namespace
# --------------------------------------------------------------------------- #


def test_a_fresh_namespace_never_offers_the_unsealed_state(up):
    assert up["fresh_verify"].chain.status == "intact" and up["fresh_verify"].ok
    assert up["fresh_anchor"].seq == 1  # an anchor from the first revision on, no seal() first
    assert not up["fresh_seal"].created and up["fresh_seal"].seal_seq is None
    assert [(r.seq, r.kind) for r in up["fresh_history"]] == [(1, "genesis"), (2, "changeset")]
    assert up["fresh_verify2"].ok and up["fresh_verify2"].chain.sealed_through is None
