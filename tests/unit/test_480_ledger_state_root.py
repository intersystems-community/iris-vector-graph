"""Spec 265 story 1 (IVG 4.8.0): the published state-root construction (docs/ledger-state-root.md).

No IRIS. Three kinds of test:

* golden vectors: known graph states and the exact hex roots, computed by ``_ref_root`` below, a second
  implementation written from the document alone (plain ``hashlib``, no import from IVG). The two simplest vectors are
  also reproduced by hand with ``printf | sha256sum`` in the document, so a reader can check the first two steps;
* properties: insertion order does not matter, a changed leaf changes the root, a moved item changes the root,
  "has a value", "empty string", "unreadable" and "absent" are four different roots;
* the budget (SC-005): the number of SHA-256 operations a one-entity change costs does not grow with the graph.
"""

import hashlib
import json
import random

import pytest

from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.replay import GraphState, MutationRecord, NodeState, StmtState


# --------------------------------------------------------------------------- #
# the independent implementation, from the document alone
# --------------------------------------------------------------------------- #


def _sha(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def _ref_leaf(v: str) -> bytes:
    return _sha(b"\x00" + v.encode("utf-8"))


_REF_UNREADABLE = _sha(b"\x02")


def _ref_interior(children: dict) -> bytes:
    out = b"\x01"
    for name in sorted(children):  # bytes sort bytewise: UTF-8 order
        out += len(name).to_bytes(4, "big") + name + children[name]
    return _sha(out)


def _ref_enc(s: str) -> bytes:
    b = s.encode("utf-8")
    return str(len(b)).encode("ascii") + b":" + b


def _ref_item(v):
    return _REF_UNREADABLE if v is SR.UNREADABLE else _ref_leaf(v)


def _ref_node(labels, props, unreadable=None) -> bytes:
    """A node; a third element, ``UNREADABLE``, is a node that could not be read and still holds a label or property
    (docs/ledger-state-root.md, "A node that could not be read and holds state"): the readable node's two children and a
    third, ``u``, the unreadable leaf."""
    lab = _REF_UNREADABLE if labels is SR.UNREADABLE else _ref_interior({x.encode(): _ref_leaf("") for x in labels})
    children = {b"l": lab, b"p": _ref_interior({k.encode(): _ref_item(v) for k, v in props.items()})}
    if unreadable is SR.UNREADABLE:
        children[b"u"] = _REF_UNREADABLE
    return _ref_interior(children)


def _ref_rel(quals) -> bytes:
    return _ref_interior({b"q": _ref_interior({k.encode(): _ref_item(v) for k, v in quals.items()})})


def _ref_rel_entity(v) -> bytes:
    """A tuple's entity: unreadable, one statement's hash, or (a list of quals) the hashes of the statements that share
    the tuple, sorted, under the names u32be(0), u32be(1), ... of an interior node named "m"."""
    if v is SR.UNREADABLE:
        return _REF_UNREADABLE
    if not isinstance(v, list):
        return _ref_rel(v)
    if len(v) == 1:
        return _ref_rel(v[0])
    hashes = sorted(_ref_rel(q) for q in v)
    return _ref_interior({b"m": _ref_interior({i.to_bytes(4, "big"): h for i, h in enumerate(hashes)})})


def _ref_node_key(i: str) -> bytes:
    return i.encode("utf-8")


def _ref_rel_key(s, p, o, g) -> bytes:
    return _ref_enc(s) + _ref_enc(p) + _ref_enc(o) + (b"-" if g is None else b"+" + _ref_enc(g))


def _ref_kind_root(entities: dict) -> bytes:
    """entities: key bytes -> entity hash. Four levels of one hex digit, taken from SHA-256(key)."""
    leaves: dict = {}
    for key, h in entities.items():
        path = _sha(key).hex()[:4]
        leaves.setdefault(path, {})[key] = h
    level = {path: _ref_interior(ch) for path, ch in leaves.items()}
    for _ in range(4):
        up: dict = {}
        for path, h in level.items():
            up.setdefault(path[:-1], {})[path[-1].encode()] = h
        level = {path: _ref_interior(ch) for path, ch in up.items()}
    return level.get("", _ref_interior({}))


def _ref_root(nodes: dict, rels: dict) -> str:
    n = {_ref_node_key(i): (_REF_UNREADABLE if v is SR.UNREADABLE else _ref_node(*v)) for i, v in nodes.items()}
    r = {_ref_rel_key(*t): _ref_rel_entity(v) for t, v in rels.items()}
    return _ref_interior({b"n": _ref_kind_root(n), b"r": _ref_kind_root(r)}).hex()


# --------------------------------------------------------------------------- #
# golden vectors: (name, nodes, rels, exact root)
# --------------------------------------------------------------------------- #

U = SR.UNREADABLE

VECTORS = [
    ("empty graph", {}, {}),
    ("one bare node", {"a": ([], {})}, {}),
    ("node, label and a value", {"a": (["L"], {"k": "v"})}, {}),
    ("node, label and an empty value", {"a": (["L"], {"k": ""})}, {}),
    ("node, label and an unreadable value", {"a": (["L"], {"k": U})}, {}),
    ("node, label and the property absent", {"a": (["L"], {})}, {}),
    ("an unreadable label set", {"a": (U, {"k": "v"})}, {}),
    ("an unreadable node", {"a": U}, {}),
    ("an unreadable node that holds a label and a property", {"a": (["L"], {"k": "v"}, U)}, {}),
    ("an unreadable node that holds the empty string", {"a": ([], {"k": ""}, U)}, {}),
    ("non-ASCII, newline and an empty id", {"é": ([], {"a\nb": "x\ny", "ünï": "ç"}), "": ([], {})}, {}),
    (
        "names that sort differently in UTF-8 and UTF-16",
        {"n": ([], {"～": "1", "\U0001f600": "2", "a": "3", "B": "4", "aa": "5"})},
        {},
    ),
    (
        "relationships: default graph, named graph, an unreadable qualifier, an unreadable relationship",
        {"a": ([], {}), "b": ([], {})},
        {
            ("a", "KNOWS", "b", None): {"w": "1.0"},
            ("a", "KNOWS", "b", "g1"): {},
            ("b", "KNOWS", "a", None): {"w": U, "x": ""},
            ("a", "LIKES", "b", None): U,
        },
    ),
]

# Computed by _ref_root (the independent implementation). The first two are also reproduced by hand with openssl and
# xxd in the document ("Worked example"), which is how this table was checked.
GOLDEN = {
    "empty graph": "97651bee772402dc59a6161209d172b045cd0395a0460fc2bd30da2155fba437",
    "one bare node": "8881e9fd8b066e7c81a7f86c49bc3f6d81a24eed1f587a085edac43f8da0ec93",
    "node, label and a value": "654756f003533ecc15e4632273e9ecb21d0fc215ff84f2ebdd4f5c00d1458ff4",
    "node, label and an empty value": "84ab939cc9f6e92606f1ff23c1cf92e0c540f503759fa6872ee2194f991ee390",
    "node, label and an unreadable value": "b3a9963c67f82526cc05fb60e1d6a919e065e7e4e9ca2910a6e9361d46123d61",
    "node, label and the property absent": "b2c40431bf1ecbad2a46c1ecb51944231d67ace234160d3ef1637cd835da1378",
    "an unreadable label set": "a6f1b1108cdeaff8bee1c7c0735631f5f37f2824b22cbfe3f429ea67f25e276f",
    "an unreadable node": "17220dec0647c64bc1e1332dc802a3a7c3efb4549438dce5c0a6ad955bae62a7",
    "an unreadable node that holds a label and a property": "39c431e40e3bf516dbc94e4aeb39473342a63a4b4d2a3409fd7906e17a510ee4",
    "an unreadable node that holds the empty string": "3787c31d83ca3e4c9b10d2c1157393a2b79f3a415cac3fbda0fc3034bd484197",
    "non-ASCII, newline and an empty id": "44f140faf4e1cd81dc8a277e64ac1a15a53f3db1795758bd8784fd6b6b67b105",
    "names that sort differently in UTF-8 and UTF-16": "f67cc5d7de9481993bc896e1618079b01c068dbede56f47f15804c1c5ee6684c",
    "relationships: default graph, named graph, an unreadable qualifier, an unreadable relationship": "3356ca1a2a46a32f811271df05426c6e616026c0d21861ab4d081f669b8c3f03",
}


@pytest.mark.parametrize("name,nodes,rels", VECTORS, ids=[v[0] for v in VECTORS])
def test_the_module_reproduces_the_independent_implementation(name, nodes, rels):
    assert SR.state_root_hex(nodes, rels) == _ref_root(nodes, rels)


@pytest.mark.parametrize("name,nodes,rels", VECTORS, ids=[v[0] for v in VECTORS])
def test_golden_vector(name, nodes, rels):
    assert GOLDEN[name], "golden root not filled in"
    assert SR.state_root_hex(nodes, rels) == GOLDEN[name]


def test_the_golden_roots_are_all_different():
    assert len(set(GOLDEN.values())) == len(GOLDEN)


def test_empty_graph_by_hand():
    # the two steps the document shows with printf | sha256sum
    empty = hashlib.sha256(b"\x01").digest()
    top = hashlib.sha256(b"\x01" + b"\x00\x00\x00\x01n" + empty + b"\x00\x00\x00\x01r" + empty).hexdigest()
    assert empty.hex() == "4bf5122f344554c53bde2ebb8cd2b7e3d1600ad631c385a5d7cce23c7785459a"
    assert SR.state_root_hex({}, {}) == top


def test_leaf_and_unreadable_by_hand():
    assert SR.leaf_hash("").hex() == hashlib.sha256(b"\x00").hexdigest()
    assert SR.leaf_hash("v").hex() == hashlib.sha256(b"\x00v").hexdigest()
    assert SR.unreadable_hash().hex() == hashlib.sha256(b"\x02").hexdigest()
    assert SR.unreadable_hash() != SR.leaf_hash("")


# --------------------------------------------------------------------------- #
# properties
# --------------------------------------------------------------------------- #


def _random_graph(rng: random.Random, n_nodes: int, n_rels: int):
    nodes = {}
    for i in range(n_nodes):
        labels = rng.sample(["A", "B", "C", "D"], rng.randint(0, 3))
        props = {f"p{j}": rng.choice(["", "x", "y z", "é"]) for j in range(rng.randint(0, 3))}
        nodes[f"n{i}"] = (labels, props)
    rels = {}
    ids = list(nodes)
    for _ in range(n_rels):
        s, o = rng.choice(ids), rng.choice(ids)
        rels[(s, rng.choice(["R", "S"]), o, rng.choice([None, "g"]))] = {
            f"q{j}": str(rng.randint(0, 9)) for j in range(rng.randint(0, 2))
        }
    return nodes, rels


@pytest.mark.parametrize("seed", range(5))
def test_the_root_does_not_depend_on_insertion_order(seed):
    rng = random.Random(seed)
    nodes, rels = _random_graph(rng, 40, 60)
    want = SR.state_root_hex(nodes, rels)
    items_n, items_r = list(nodes.items()), list(rels.items())
    rng.shuffle(items_n)
    rng.shuffle(items_r)
    shuffled_n = {k: (list(reversed(v[0])), dict(reversed(list(v[1].items())))) for k, v in items_n}
    assert SR.state_root_hex(shuffled_n, dict(items_r)) == want
    assert want == _ref_root(nodes, rels)


def test_a_changed_leaf_changes_the_root():
    nodes = {"a": (["L"], {"k": "v"}), "b": ([], {})}
    base = SR.state_root_hex(nodes, {})
    assert SR.state_root_hex({**nodes, "a": (["L"], {"k": "w"})}, {}) != base
    assert SR.state_root_hex({**nodes, "a": (["M"], {"k": "v"})}, {}) != base
    assert SR.state_root_hex({**nodes, "c": ([], {})}, {}) != base
    rels = {("a", "R", "b", None): {"q": "1"}}
    with_rel = SR.state_root_hex(nodes, rels)
    assert with_rel != base
    assert SR.state_root_hex(nodes, {("a", "R", "b", None): {"q": "2"}}) != with_rel
    assert SR.state_root_hex(nodes, {("a", "R", "b", "g"): {"q": "1"}}) != with_rel


def test_a_moved_item_changes_the_root():
    # the same prop, label and relationship end held by another node
    a_has = {"a": ([], {"k": "v"}), "b": ([], {})}
    b_has = {"a": ([], {}), "b": ([], {"k": "v"})}
    assert SR.state_root_hex(a_has, {}) != SR.state_root_hex(b_has, {})
    a_lab = {"a": (["L"], {}), "b": ([], {})}
    b_lab = {"a": ([], {}), "b": (["L"], {})}
    assert SR.state_root_hex(a_lab, {}) != SR.state_root_hex(b_lab, {})
    nodes = {"a": ([], {}), "b": ([], {}), "c": ([], {})}
    assert SR.state_root_hex(nodes, {("a", "R", "b", None): {}}) != SR.state_root_hex(nodes, {("a", "R", "c", None): {}})
    # a property name and a value swapped
    assert SR.state_root_hex({"a": ([], {"k": "v"})}, {}) != SR.state_root_hex({"a": ([], {"v": "k"})}, {})
    # a label moved between the label set and the property names
    assert SR.state_root_hex({"a": (["x"], {})}, {}) != SR.state_root_hex({"a": ([], {"x": ""})}, {})


def test_a_node_and_a_relationship_with_the_same_key_text_do_not_collide():
    assert SR.state_root_hex({"a": ([], {})}, {}) != SR.state_root_hex({}, {("a", "R", "b", None): {}})


def test_value_empty_unreadable_and_absent_are_four_different_roots():
    roots = {
        SR.state_root_hex({"a": ([], {"k": "v"})}, {}),
        SR.state_root_hex({"a": ([], {"k": ""})}, {}),
        SR.state_root_hex({"a": ([], {"k": U})}, {}),
        SR.state_root_hex({"a": ([], {})}, {}),
    }
    assert len(roots) == 4


def test_unreadable_has_no_reason_in_the_root():
    # the construction takes no reason at all: the one sentinel is the whole input
    assert SR.state_root_hex({"a": ([], {"k": U})}, {}) == SR.state_root_hex({"a": ([], {"k": SR.UNREADABLE})}, {})


def test_an_unreadable_node_differs_from_an_absent_and_from_a_bare_node():
    assert len({
        SR.state_root_hex({"a": U}, {}),
        SR.state_root_hex({}, {}),
        SR.state_root_hex({"a": ([], {})}, {}),
    }) == 3


def test_sorted_by_utf8_bytes_not_utf16():
    # U+FF5E sorts before U+1F600 in UTF-8 and after it in UTF-16; the reference sorts bytes, the module must agree
    nodes = {"n": ([], {"～": "1", "\U0001f600": "2"})}
    assert SR.state_root_hex(nodes, {}) == _ref_root(nodes, {})


# --------------------------------------------------------------------------- #
# GraphState and export file
# --------------------------------------------------------------------------- #


def _state(nodes, rels) -> GraphState:
    st = GraphState()
    for i, (labels, props) in nodes.items():
        st.nodes[i] = NodeState(set(labels), dict(props))
    for n, ((s, p, o, g), quals) in enumerate(rels.items()):
        sid = str(1000 - n)  # ledger statement ids are not part of the root
        stm = StmtState(s, p, o, g, dict(quals))
        st.statements[sid] = stm
        st._stmt_by_tuple[stm.tuple] = sid
    return st


def test_state_root_of_a_graph_state_equals_the_plain_inputs():
    nodes, rels = _random_graph(random.Random(7), 30, 40)
    assert SR.state_root_of(_state(nodes, rels)) == _ref_root(nodes, rels)


def test_statement_ids_do_not_change_the_root():
    nodes, rels = _random_graph(random.Random(8), 10, 15)
    a = _state(nodes, rels)
    b = _state(nodes, rels)
    b.statements = {f"x{sid}": st for sid, st in b.statements.items()}
    assert SR.state_root_of(a) == SR.state_root_of(b)


def test_a_named_graph_node_is_the_blind_merge_the_export_lists():
    st = GraphState()
    st.nodes["a"] = NodeState({"L"}, {"k": "v"})
    st.graph_nodes[("g", "a")] = NodeState({"M"}, {"k": "other", "j": "w"})
    # the export's node line: labels merged, the default graph's value wins
    assert SR.state_root_of(st) == _ref_root({"a": (["L", "M"], {"k": "v", "j": "w"})}, {})


def test_the_root_of_an_export_file_equals_the_root_of_the_state(tmp_path):
    from iris_vector_graph.ledger.export import export_ndjson

    nodes, rels = _random_graph(random.Random(9), 50, 80)
    state = _state(nodes, rels)
    path = tmp_path / "g.ndjson"
    export_ndjson(state, str(path))
    assert SR.state_root_from_export(str(path)) == SR.state_root_of(state) == _ref_root(nodes, rels)


def test_an_export_file_with_a_header_and_without_stmt_id_reads_the_same(tmp_path):
    lines = [
        {"format": "ivg-ledger-export", "type": "header", "version": 1},
        {"type": "node", "id": "a", "labels": ["L"], "props": {"k": "v"}},
        {"type": "rel", "s": "a", "p": "R", "o": "a", "graph": None, "quals": {"w": "1"}},
    ]
    path = tmp_path / "g.ndjson"
    path.write_text("".join(json.dumps(x, sort_keys=True, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")
    want = _ref_root({"a": (["L"], {"k": "v"})}, {("a", "R", "a", None): {"w": "1"}})
    assert SR.state_root_from_export(str(path)) == want
    # the 4.7.x shape, with stmt_id and no header
    lines2 = [lines[1], {**lines[2], "stmt_id": "42"}]
    path2 = tmp_path / "g2.ndjson"
    path2.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in lines2), encoding="utf-8")
    assert SR.state_root_from_export(str(path2)) == want


def test_an_export_of_a_format_version_it_does_not_know_is_refused(tmp_path):
    path = tmp_path / "g.ndjson"
    # version 3 is spec 266's typed export; 4 is a version no release has written
    path.write_text(json.dumps({"format": "ivg-ledger-export", "type": "header", "version": 4}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="version"):
        SR.state_root_from_export(str(path))


# --------------------------------------------------------------------------- #
# the budget (SC-005): hash operations per commit, not seconds
# --------------------------------------------------------------------------- #


def _big_tree(n_entities: int):
    tree = SR.StateTree()
    for i in range(n_entities):
        if i % 5 < 3:
            tree.set_node(f"node-{i}", ["Thing"], {"name": f"v{i}"})
        else:
            tree.set_rel((f"node-{i}", "R", f"node-{i + 1}", None), {"w": "1"})
    tree.root()  # the build is not a commit: hash it before anything is measured
    return tree


def test_the_incremental_root_equals_a_rebuild_from_scratch():
    rng = random.Random(3)
    nodes, rels = _random_graph(rng, 60, 80)
    tree = SR.StateTree()
    for i, (labels, props) in nodes.items():
        tree.set_node(i, labels, props)
    for t, q in rels.items():
        tree.set_rel(t, q)
    assert tree.root_hex() == _ref_root(nodes, rels)
    for _ in range(40):  # random edits, removals and re-adds
        i = rng.choice(list(nodes))
        if rng.random() < 0.3:
            nodes.pop(i, None)
            tree.remove_node(i)
        else:
            nodes[i] = (["A"], {"k": str(rng.randint(0, 5))})
            tree.set_node(i, *nodes[i])
        assert tree.root_hex() == _ref_root(nodes, rels)


def test_one_entity_changed_in_a_100000_entity_graph_costs_a_handful_of_hashes():
    tree = _big_tree(100_000)
    with SR.METER.measure() as m:
        tree.set_node("node-0", ["Thing"], {"name": "changed"})
        tree.root()
    # key bucket, leaf, props, labels, entity, 4 bucket levels, the kind root, the top: about a dozen
    assert m.ops <= 16, m.ops
    # and each of them absorbs a bounded number of children: kilobytes, not the 6 MB a flat level costs
    assert m.bytes <= 8 * 1024, m.bytes


def test_the_cost_of_a_change_does_not_grow_with_the_graph():
    small, big = _big_tree(1_000), _big_tree(100_000)
    costs = []
    for tree in (small, big):
        with SR.METER.measure() as m:
            tree.set_node("node-0", ["Thing"], {"name": "again"})
            tree.root()
        costs.append(m.ops)
    assert costs[1] <= costs[0] + 2, costs


def test_a_hundred_entity_commit_costs_at_most_its_own_paths():
    tree = _big_tree(100_000)
    with SR.METER.measure() as m:
        with tree.batch():
            for i in range(0, 300, 3):  # 100 nodes
                tree.set_node(f"node-{i}", ["Thing"], {"name": "batch"})
        tree.root()
    assert m.ops <= 100 * 16, m.ops
    # the shared upper levels are hashed once per batch, not once per entity
    assert m.ops < 100 * 12, m.ops


def test_removing_the_last_entity_restores_the_empty_root():
    tree = SR.StateTree()
    tree.set_node("a", [], {})
    assert tree.root_hex() != SR.state_root_hex({}, {})
    tree.remove_node("a")
    assert tree.root_hex() == SR.state_root_hex({}, {})


def test_records_applied_one_by_one_give_the_root_of_the_final_state():
    rec = lambda n, op, kind, eid, attr="", prior=None, new=None, graph=None: MutationRecord(  # noqa: E731
        1, n, op, kind, eid, attr, prior, new, graph
    )
    t = json.dumps({"graph": None, "o": "b", "p": "R", "s": "a"}, sort_keys=True, separators=(",", ":"))
    records = [
        rec(1, "create_node", "node", "a"),
        rec(2, "create_node", "node", "b"),
        rec(3, "add_label", "node", "a", "L"),
        rec(4, "set_prop", "node", "a", "k", None, "v"),
        rec(5, "create_rel", "rel", "7", "", None, t),
        rec(6, "set_qual", "rel", "7", "w", None, "1"),
        rec(7, "set_prop", "node", "a", "k", "v", "v2"),
        rec(8, "remove_label", "node", "a", "L", "", None),
    ]
    tracker = SR.StateRootTracker()
    for r in records:
        tracker.apply(r)
    want = _ref_root({"a": ([], {"k": "v2"}), "b": ([], {})}, {("a", "R", "b", None): {"w": "1"}})
    assert tracker.root_hex() == want
    state = GraphState()
    for r in records:
        state.apply(r)
    assert SR.state_root_of(state) == want
