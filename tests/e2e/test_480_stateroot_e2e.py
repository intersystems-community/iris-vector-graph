"""4.8.0 (spec 265 FR-009): the state root recorded at commit, built at genesis and at a seal, checked by verify(). Live.

Needs a scratch namespace for IVG_NAMESPACE (an IVG470SR-style name made by scripts/dev/make_scratch_namespace.py) with
the classes of this checkout deployed first: the commit path, the genesis, the seal and the redaction are ObjectScript
(Graph.KG.LedgerState is new; Graph.KG.Ledger, LedgerChain and LedgerRedact call it). Reuses the world of
test_472_ledger_verify_graph_e2e (the ledger reset before and after each case, ids starting `v472`).

The answers are not the ledger's own: a root recorded at commit is compared with
 * the root of a state kept by hand in each case, computed by the independent implementation of the published
   construction (tests/unit/test_480_ledger_state_root.py), and
 * the root the Python replay computes from the records (the oracle the ObjectScript replay is held to), on random
   histories written straight into the ledger's globals, including records the server would refuse.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.bulk_loader import BulkLoader  # noqa: F401  (a genesis over bulk-loaded rows is a case below)
from iris_vector_graph.ledger import Changeset
from iris_vector_graph.ledger import chain as C
from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.state_root import UNREADABLE
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)
from tests.e2e.test_480_ledger_chain_e2e import _inspect
from tests.helpers.ledger_histories import flat, os_fields, random_history
from tests.unit.test_480_ledger_state_root import _ref_root

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"
STATE = "Graph.KG.LedgerState"
EMPTY_ROOT = "97651bee772402dc59a6161209d172b045cd0395a0460fc2bd30da2155fba437"


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _commit(w, build, actor="user:ada"):
    cs = Changeset(actor=actor, actor_type="human")
    build(cs)
    return w.engine.ledger.commit(cs).revision


def _recorded(w):
    """{seq: the state root the revision recorded}, as the chain stores it ('' for none)."""
    return {e["seq"]: (e["chain"] or {}).get("state_root", "") for e in _inspect(w)}


def _state_call(w, method, *args):
    out = w.native.classMethodValue(STATE, method, *args)
    if out is None:
        return ""
    return json.loads(out) if isinstance(out, str) and out[:1] in "{[" else out


# --------------------------------------------------------------------------- #
# the replay, against the Python oracle, on records no server would write
# --------------------------------------------------------------------------- #


def _write_records(w, history):
    import iris

    for rev in history:
        for r in rev:
            lst = iris.IRISList()
            for item in os_fields(r)["list"]:
                lst.add(item)
            w.native.set(lst.getBuffer(), "^IVG.Ledger", "rec", r.seq, r.ordinal)


@pytest.mark.parametrize("seed", range(25))
def test_1_the_replay_in_objectscript_gives_the_roots_of_the_python_replay(w, seed):
    history = random_history(seed, revisions=40)
    _write_records(w, history)
    want = SR.roots_by_revision(flat(history))
    assert len(set(want.values())) >= 15, "the history changes the state: a parity of empty roots would prove nothing"
    got = _state_call(w, "RootsJson", len(history))
    assert {int(k): v for k, v in got["roots"].items()} == want
    assert got["root"] == want[len(history)]


@pytest.mark.parametrize("seed", [3, 7])
def test_2_one_revision_applied_to_a_replay_of_the_ones_before_gives_the_next_root(w, seed):
    history = random_history(seed, revisions=30)
    _write_records(w, history)
    want = SR.roots_by_revision(flat(history))
    for k in (0, 1, 9, 17, 29):
        built = _state_call(w, "RootsJson", k)
        assert built["root"] == (want[k] if k else EMPTY_ROOT)
        assert _state_call(w, "Advance", k + 1) == want[k + 1], f"revision {k + 1} after a replay to {k}"


def test_3_a_revision_after_a_tree_that_is_not_the_one_before_it_records_nothing(w):
    history = random_history(2, revisions=10)
    _write_records(w, history)
    _state_call(w, "RootsJson", 4)
    assert _state_call(w, "Advance", 7) == "", "the tree reflects revision 4: revision 7 cannot be applied to it"
    assert _state_call(w, "Current")["at"] == 4, "and a refused revision leaves the tree where it was"
    assert _state_call(w, "Advance", 5) == SR.roots_by_revision(flat(history))[5]


def _revisions(*steps):
    """Records of the tests/unit/test_480_ledger_parallel_statements.py kind, one revision each, seq and ordinal set."""
    from dataclasses import replace

    return [[replace(r, seq=seq, ordinal=i + 1) for i, r in enumerate(rev)] for seq, rev in enumerate(steps, 1)]


def test_3b_statements_that_share_a_tuple_are_one_entity_of_the_hashes_of_all_of_them(w):
    from tests.unit.test_480_ledger_parallel_statements import T, create, delete, mark, qual, _tj

    other = ("a", "R", "c", None)
    history = _revisions(
        [create("1"), qual("1", "w", "2")],
        [create("2"), qual("2", "w", "1")],  # a second statement at the tuple: parallel edges
        [create("3"), qual("3", "w", "1")],  # a third, with the qualifiers of the second
        [delete("1")],  # one of three goes
        [create("2", other)],  # an id used again for another tuple takes its statement from the old one
        [create("9"), mark("9", prior=_tj(T), attr="")],  # the tuple could not be read: every statement of it goes
        [create("4"), qual("4", "w", "0")],  # and a statement resolves it
    )
    want = SR.roots_by_revision(flat(history))
    assert len(set(want.values())) == 7
    # the roots from the independent construction, by hand, for the states after the second and the fourth revision
    from tests.unit.test_480_ledger_state_root import _ref_root

    assert want[2] == _ref_root({}, {T: [{"w": "2"}, {"w": "1"}]})
    assert want[3] == _ref_root({}, {T: [{"w": "2"}, {"w": "1"}, {"w": "1"}]})
    assert want[4] == _ref_root({}, {T: [{"w": "1"}, {"w": "1"}]})
    assert want[5] == _ref_root({}, {T: {"w": "1"}, other: {}})
    assert want[6] == _ref_root({}, {T: SR.UNREADABLE, other: {}})
    assert want[7] == _ref_root({}, {T: {"w": "0"}, other: {}})
    _write_records(w, history)
    got = _state_call(w, "RootsJson", len(history))
    assert {int(k): v for k, v in got["roots"].items()} == want
    assert got["root"] == want[7]


# --------------------------------------------------------------------------- #
# the commit path: the root recorded with each revision is the root of the state built by hand
# --------------------------------------------------------------------------- #


def test_4_the_genesis_of_an_empty_graph_records_the_published_empty_root(w):
    w.engine.ledger.enable()
    assert _recorded(w) == {1: EMPTY_ROOT}


def test_5_every_commit_records_the_root_of_the_state_kept_by_hand(w):
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    nodes, rels = {}, {}
    want = {1: _ref_root({}, {})}

    _commit(w, lambda c: (c.create_node(a, ["L"], {"k": "1"}), c.create_node(b), c.create_relationship(a, "R", b, {"w": "2"})))
    nodes.update({a: (["L"], {"k": "1"}), b: ([], {})})
    rels[(a, "R", b, None)] = {"w": "2"}
    want[2] = _ref_root(nodes, rels)

    def step3(c):
        c.set_property(a, "k", "3")
        c.add_label(a, "M")
        c.set_qualifier((a, "R", b, None), "w", "")

    _commit(w, step3)
    nodes[a] = (["L", "M"], {"k": "3"})
    rels[(a, "R", b, None)] = {"w": ""}  # the empty string is a value
    want[3] = _ref_root(nodes, rels)

    _commit(w, lambda c: c.mark_property_unreadable(a, "k", "timeout"))
    nodes[a] = (["L", "M"], {"k": UNREADABLE})
    want[4] = _ref_root(nodes, rels)

    _commit(w, lambda c: c.set_property(a, "k", "4"))
    nodes[a] = (["L", "M"], {"k": "4"})
    want[5] = _ref_root(nodes, rels)

    _commit(w, lambda c: (c.delete_relationship((a, "R", b)), c.delete_node(b)))
    del nodes[b]
    del rels[(a, "R", b, None)]
    want[6] = _ref_root(nodes, rels)

    assert _recorded(w) == want
    assert len({*want.values()}) == 6, "six different states, six different roots"
    # the same root, computed the slow way from the whole history, and from an export of the head
    head = led.head()
    assert led.state_root(head.revision_id) == want[6]


def test_6_a_root_is_the_root_of_the_state_whatever_the_order_of_the_operations(w):
    led = w.engine.ledger
    led.enable()
    a, b, c_ = f"{P}a", f"{P}b", f"{P}c"
    _commit(w, lambda c: (c.create_node(a, ["L"], {"x": "1", "y": "2"}), c.create_node(b), c.create_node(c_)))
    r1 = _recorded(w)[2]
    led.state_root(led.head().revision_id)
    # the same three nodes with the properties set in the other order, in two commits
    w.reset()
    led.enable()
    _commit(w, lambda c: (c.create_node(c_), c.create_node(b), c.create_node(a, ["L"], {"y": "2"})))
    _commit(w, lambda c: c.set_property(a, "x", "1"))
    assert _recorded(w)[3] == r1


def test_7_a_commit_that_changes_nothing_the_state_holds_keeps_the_root(w):
    led = w.engine.ledger
    led.enable()
    a = f"{P}a"
    _commit(w, lambda c: c.create_node(a, ["L"], {"k": "1"}))
    _commit(w, lambda c: c.set_property(a, "k", "2"))
    _commit(w, lambda c: c.set_property(a, "k", "1"))
    roots = _recorded(w)
    assert roots[4] == roots[2] != roots[3]


# --------------------------------------------------------------------------- #
# the genesis over what the namespace already holds
# --------------------------------------------------------------------------- #

G = "g472"


def test_8_the_genesis_root_is_the_root_of_the_graph_the_tables_held(w):
    e = w.engine
    e.create_node(f"{P}a", labels=["L"], properties={"k": "v"})
    e.create_node(f"{P}b")
    e.create_node(f"{P}a", labels=["N"], properties={"k": "named", "j": "1"}, graph=G)
    e.create_edge(f"{P}a", "R", f"{P}b", qualifiers={"w": "1"})
    led = e.ledger
    led.enable()
    # one node per id, as the export lists it: the default graph's value wins, the named graph adds its label and key
    want = _ref_root(
        {f"{P}a": (["L", "N"], {"k": "v", "j": "1"}), f"{P}b": ([], {})},
        {(f"{P}a", "R", f"{P}b", None): {"w": "1"}},
    )
    assert _recorded(w)[1] == want
    assert led.verify().roots.status == "ok"


# --------------------------------------------------------------------------- #
# verify()
# --------------------------------------------------------------------------- #


def _history(w):
    led = w.engine.ledger
    led.enable()
    a, b = f"{P}a", f"{P}b"
    _commit(w, lambda c: (c.create_node(a, ["L"], {"k": "1"}), c.create_node(b)))
    _commit(w, lambda c: c.create_relationship(a, "R", b, {"w": "2"}))
    _commit(w, lambda c: c.set_property(a, "k", "3"))
    return led


def test_9_an_untouched_ledger_has_every_root_checked_and_ok(w):
    led = _history(w)
    report = led.verify()
    assert report.roots.status == "ok" and report.roots.checked == 4 and report.roots.not_recorded == 0
    assert report.ok and report.chain.intact and report.result == "equal"


def _rewrite_root(w, seq, new_root):
    """Change the root a revision recorded and recompute the chain from it on, so that the chain itself is intact:
    only the replay can tell."""
    import iris

    stored = {e["seq"]: e for e in _inspect(w, 1, 1000)}
    prev = stored[seq]["chain"]["prev"]
    for s in range(seq, len(stored) + 1):
        e = stored[s]
        root = new_root if s == seq else e["chain"]["state_root"]
        h = C.chain_hash(prev, s, e["kind"], e["committed_ms"], e["actor"], e["actor_type"], e["conn_user"], e["op_count"], root, e["chain"]["records_digest"])
        lst = iris.IRISList()
        for item in (prev, h, root, e["chain"]["records_digest"]):
            lst.add(item)
        w.native.set(lst.getBuffer(), "^IVG.Ledger", "chain", s)
        prev = h


def test_10_a_recorded_root_the_replay_does_not_reproduce_is_named_even_when_the_chain_is_intact(w):
    led = _history(w)
    _rewrite_root(w, 3, "ab" * 32)
    report = led.verify()
    assert report.chain.intact, "the chain was recomputed: it holds"
    assert report.roots.status == "mismatch" and not report.ok
    [f] = report.roots.failures
    assert (f.seq, f.expected) == (3, "ab" * 32)
    seq3 = {e["seq"]: e["revision_id"] for e in _inspect(w)}[3]
    assert f.found == led.state_root(seq3), "the root a replay gives for revision 3"
    assert report.result == "equal", "the store still equals the replay: separate findings"


def test_11_a_root_edited_without_recomputing_the_chain_breaks_the_chain_too(w):
    import iris

    led = _history(w)
    stored = {e["seq"]: e for e in _inspect(w)}
    ch = stored[2]["chain"]
    lst = iris.IRISList()
    for item in (ch["prev"], ch["hash"], "cd" * 32, ch["records_digest"]):
        lst.add(item)
    w.native.set(lst.getBuffer(), "^IVG.Ledger", "chain", 2)
    report = led.verify()
    assert [(f.kind, f.seq) for f in report.chain.failures] == [("revision_altered", 2)]
    assert [f.seq for f in report.roots.failures] == [2]


# --------------------------------------------------------------------------- #
# a ledger from before 4.8.0, and a tree that is not valid
# --------------------------------------------------------------------------- #


def _strip(w):
    """Make the ledger look as 4.7.x left it: no chain, no record digests, no replayed state, no tree."""
    for sub in ("chain", "rd", "sealed", "sh", "tr", "sr"):
        w.native.kill("^IVG.Ledger", sub)
    w.native.kill("^IVG.Ledger", "meta", "chained")


def test_12_a_ledger_from_before_the_root_is_sealed_with_one_revision_that_records_the_root_of_what_it_holds(w):
    led = _history(w)
    before = led.state_root(led.head().revision_id)
    _strip(w)
    assert led.verify().roots.status == "none", "nothing recorded, nothing to check: not a failure"
    res = led.seal()
    assert res.created and res.sealed_through == 4 and res.seal_seq == 5
    roots = _recorded(w)
    assert roots == {1: "", 2: "", 3: "", 4: "", 5: before}, "the seal records the root of the history it sealed"
    report = led.verify()
    assert report.roots.status == "ok" and report.roots.checked == 1 and report.roots.not_recorded == 4
    assert report.ok and report.chain.sealed_through == 4
    # and the revision after the seal is chained and records its root, from the tree the seal built
    _commit(w, lambda c: c.set_property(f"{P}a", "k", "9"))
    assert _recorded(w)[6] == led.state_root(led.head().revision_id) != before
    assert led.verify().roots.checked == 2


def test_13_the_first_commit_on_a_ledger_from_before_the_root_seals_it_in_the_same_transaction(w):
    led = _history(w)
    before = led.state_root(led.head().revision_id)
    _strip(w)
    rev = _commit(w, lambda c: c.set_property(f"{P}a", "k", "9"))
    assert rev.seq == 6, "the seal took 5"
    roots = _recorded(w)
    assert roots[5] == before, "the seal records the root of the history it sealed"
    assert roots[6] == led.state_root(rev.revision_id) != before
    assert led.verify().ok


def test_14_a_commit_on_a_tree_that_does_not_reflect_the_head_records_no_root_and_never_a_wrong_one(w):
    led = _history(w)
    w.native.set(1, "^IVG.Ledger", "sr", "at")  # the tree says it reflects revision 1: it does not reflect the head
    rev = _commit(w, lambda c: c.set_property(f"{P}a", "k", "9"))
    assert _recorded(w)[rev.seq] == ""
    assert w.native.get("^IVG.Ledger", "sr", "at") == 1, "and the tree was left alone"
    report = led.verify()
    assert report.roots.status == "ok" and report.roots.not_recorded == 1 and report.ok


def test_15_a_seal_rebuilds_a_tree_that_was_not_valid_and_the_commits_after_it_record_roots_again(w):
    led = _history(w)
    w.native.kill("^IVG.Ledger", "sr")
    _commit(w, lambda c: c.set_property(f"{P}a", "k", "9"))
    assert _recorded(w)[5] == ""
    res = led.seal()
    assert res.created
    head = led.head()
    assert _recorded(w)[head.seq] == led.state_root(head.revision_id)
    _commit(w, lambda c: c.set_property(f"{P}a", "k", "10"))
    assert _recorded(w)[head.seq + 1] == led.state_root(led.head().revision_id)


# --------------------------------------------------------------------------- #
# redaction
# --------------------------------------------------------------------------- #


def _two_tenants(w):
    led = w.engine.ledger
    led.enable()
    for t in ("ta", "tb"):
        _commit(w, lambda c, t=t: (c.create_node(f"{P}{t}|1", ["T"], {"name": f"{t} one"}), c.create_node(f"{P}{t}|2")))
    _commit(w, lambda c: c.create_relationship(f"{P}ta|1", "R", f"{P}ta|2", {"w": "1"}))
    _commit(w, lambda c: (c.set_property(f"{P}tb|1", "name", "tb uno"), c.set_property(f"{P}ta|2", "seen", "y")))
    return led


def test_16_redaction_changes_no_chain_hash_and_names_the_roots_it_made_unrecomputable(w):
    led = _two_tenants(w)
    chain_before = {e["seq"]: e["chain"]["hash"] for e in _inspect(w)}
    roots_before = _recorded(w)
    assert led.verify().ok
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    led.redact(None, prefix=f"{P}tb")

    chain_after = {e["seq"]: e["chain"]["hash"] for e in _inspect(w)}
    assert {s: chain_after[s] for s in chain_before} == chain_before, "no chain hash changed"
    roots_after = _recorded(w)
    assert {s: roots_after[s] for s in roots_before} == roots_before, "no recorded root was rewritten"

    redaction = led.head()
    assert redaction.kind == "redaction"
    report = led.verify()
    assert report.chain.intact and report.result == "equal" and report.ok, report
    # tenant B's records are gone from the replay: the roots whose state held them cannot be recomputed
    assert report.roots.status == "ok" and report.roots.failures == []
    assert report.roots.redacted == [3, 4, 5], "the state after revisions 3, 4 and 5 held tenant B's nodes; revision 2 held only A's"
    # the redaction revision's own root is the root of what remains, and a revision after it records its root
    want_nodes = {f"{P}ta|1": (["T"], {"name": "ta one"}), f"{P}ta|2": ([], {"seen": "y"})}
    assert roots_after[redaction.seq] == _ref_root(want_nodes, {(f"{P}ta|1", "R", f"{P}ta|2", None): {"w": "1"}})
    _commit(w, lambda c: c.set_property(f"{P}ta|1", "name", "ta uno"))
    want_nodes[f"{P}ta|1"] = (["T"], {"name": "ta uno"})
    assert _recorded(w)[redaction.seq + 1] == _ref_root(want_nodes, {(f"{P}ta|1", "R", f"{P}ta|2", None): {"w": "1"}})
    assert led.verify().roots.redacted == [3, 4, 5]


def test_17_the_redaction_revision_holds_the_note_of_the_revisions_it_made_unrecomputable(w):
    led = _two_tenants(w)
    w.engine.delete_nodes_by_prefix(f"{P}tb|")
    led.redact(None, prefix=f"{P}tb")
    seq = led.head().seq
    rows = w.sql(f"SELECT op, entity_kind, entity_id, attr, new FROM {w.schema}.ledger_records({seq}, {seq}, 1, 1000)")
    notes = [(r[2], r[4]) for r in rows if r[0] == "redact" and r[3] == "state_root"]
    assert notes == [("3", "5")], "one run of consecutive revisions"


# --------------------------------------------------------------------------- #
# cost
# --------------------------------------------------------------------------- #


def _grow(w, n):
    cs_size = 200
    for lo in range(0, n, cs_size):
        _commit(w, lambda c, lo=lo: [c.create_node(f"{P}n{i}", ["L"], {"k": str(i)}) for i in range(lo, min(n, lo + cs_size))])


@pytest.mark.parametrize("size", [50, 1000])
def test_18_changing_one_node_costs_a_handful_of_hashes_whatever_the_graph_holds(w, size):
    led = w.engine.ledger
    led.enable()
    _grow(w, size)
    _commit(w, lambda c: c.set_property(f"{P}n7", "k", "changed"))
    cost = _state_call(w, "LastCost")
    assert cost["entities"] == 1
    # the entity, its key's path, four buckets, the kind root and the top: 8 hashes, 2 more for the node's own
    # labels and properties; the same for 50 nodes and for 1000
    assert cost["ops"] <= 14, cost
    assert cost["bytes"] < 4000, cost
    assert led.verify().roots.status == "ok"


# --------------------------------------------------------------------------- #
# SC-003: the root a tool outside IVG computes from the export file
# --------------------------------------------------------------------------- #


def _ref_root_of_export_file(path):
    """The root of an export file computed by the second implementation (tests/unit/test_480_ledger_state_root), from the
    file's lines alone: it imports nothing of IVG's tree."""
    nodes, rels = {}, {}

    def text(values):
        # spec 266: a qualifier string that spells a number is recorded typed, so the file is version 3 and holds it
        # as {"type", "value"}; the root hashes its text (contracts/ledger-format.md; repinned by Tom 2026-12-09)
        return {k: v["value"] if isinstance(v, dict) and set(v) == {"type", "value"} else v for k, v in values.items()}

    with open(path, encoding="utf-8") as f:
        for line in f:
            obj = json.loads(line)
            if obj["type"] == "node":
                nodes[obj["id"]] = (list(obj["labels"]), text(obj["props"]))
            elif obj["type"] == "rel":
                rels[(obj["s"], obj["p"], obj["o"], obj["graph"])] = text(obj["quals"])
    return _ref_root(nodes, rels)


def test_19_a_graph_of_1000_nodes_and_5000_relationships_has_the_root_its_export_file_computes(w, tmp_path):
    import random

    led = w.engine.ledger
    led.enable()
    rng = random.Random(19)
    n_nodes, n_rels, batch = 1000, 5000, 250
    for lo in range(0, n_nodes, batch):
        _commit(
            w,
            lambda c, lo=lo: [
                c.create_node(f"{P}n{i}", ["N", f"K{i % 7}"], {"k": str(i), "txt": f"line {i}\nü"})
                for i in range(lo, lo + batch)
            ],
        )
    pairs = set()
    while len(pairs) < n_rels:
        pairs.add((rng.randrange(n_nodes), rng.choice(["R", "S", "T"]), rng.randrange(n_nodes)))
    pairs = sorted(pairs)
    for lo in range(0, n_rels, batch):
        _commit(
            w,
            lambda c, lo=lo: [
                c.create_relationship(f"{P}n{a}", p, f"{P}n{b}", {"w": str((a + b) % 10)}) for a, p, b in pairs[lo : lo + batch]
            ],
        )
    head = led.head()
    recorded = _recorded(w)[head.seq]
    path = tmp_path / "head.ndjson"
    led.export_reconstruction(head.revision_id, str(path))
    assert recorded == _ref_root_of_export_file(path), "the independent implementation, from the file's lines"
    assert recorded == SR.state_root_from_export(str(path))
    report = led.verify()
    assert report.roots.status == "ok" and report.roots.checked == head.seq and report.ok
