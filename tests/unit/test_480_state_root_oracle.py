"""Ledger state root and chain head against answers computed independently of IVG's code.

Part 1 proves the independent implementation in ``tests/oracle/ledger_state_root.py`` against digests that were worked
out once, by hand, with a straight-line ``hashlib`` script written from ``docs/ledger-state-root.md`` (the bytes that
were hashed are shown beside each constant). A few of the rows are also rows of the note's own table of vectors.

Part 2 gives the same inputs to IVG's pure-Python replay and compares its roots with those constants.
"""

from __future__ import annotations

import pytest

from tests.oracle import ledger_state_root as oracle
from tests.oracle.ledger_state_root import UNREADABLE

# ---------------------------------------------------------------------------------------------------------------------
# Hand-computed digests. Notation: H = SHA-256; E = H(0x01) = 4bf5122f...459a; u32 = four bytes big-endian.
# A node is  H(01 || u32(1) "l" labels || u32(1) "p" props).  A bucket child is  u32(len name) name hash.
# A key's path is the first four hex digits of H(key); a bucket at depth 4 holds the key, depth 3..1 hold one digit.
# root = H(01 || u32(1) "n" KN || u32(1) "r" KR)
# ---------------------------------------------------------------------------------------------------------------------

# A. the empty graph.  root = H(01 | 00000001 "n" | E | 00000001 "r" | E)           (also the note's vector 1)
EMPTY = "97651bee772402dc59a6161209d172b045cd0395a0460fc2bd30da2155fba437"

# B. one node  a: [L] {k: "v"}.  H("a") = ca97..., so the path is c/a/9/7.
#    labels = H(01 | u32(1) "L" | H(00))          props = H(01 | u32(1) "k" | H(00 "v"))
#    node   = bcb8cda0...b4fd
#    B4 = H(01 | u32(1) "a" | node); B3 = H(01 | u32(1) "7" | B4); B2 = H(01 | u32(1) "9" | B3);
#    B1 = H(01 | u32(1) "a" | B2); KN = H(01 | u32(1) "c" | B1) = 90aae89e...3491; KR = E.   (also the note's vector 3)
ONE_NODE = "654756f003533ecc15e4632273e9ecb21d0fc215ff84f2ebdd4f5c00d1458ff4"

# C. two nodes in different buckets:  a: [] {}  (path ca97)  and  b: [L] {k: "v"}  (H("b") = 3e23..., path 3/e/2/3).
#    KN = H(01 | u32(1) "3" B1(b) | u32(1) "c" B1(a)): the depth-1 digits are sorted as bytes, "3" before "c".
TWO_NODES = "eaf7f8ebeb9624158492f1b22b6e33df8c72209877525fd09ecb914f0134b074"

# D. nodes a, b (both [] {}) and the tuple (a, KNOWS, b, default graph) held by two statements, {w: "1"} and {}.
#    key = "1:a" "5:KNOWS" "1:b" "-"  (bytes 313a61 353a4b4e4f5753 313a62 2d), path 46de.
#    rel1 = H(01 | u32(1) "q" | H(01 | u32(1) "w" | H(00 "1")))  = aa3ed325...2a9a
#    rel2 = H(01 | u32(1) "q" | E)                               = 90ced4f1...1446   (sorts first as bytes)
#    m = H(01 | u32(4) 00000000 rel2 | u32(4) 00000001 rel1); rel_all = H(01 | u32(1) "m" | m)
PARALLEL = "a5f841633bed9cbbf934a66d29a7d4ac88dce01f1212712f058bc96ff66bedbb"
#    D2: the same graph with only the statement {w: "1"}: the lone statement hashes as rel1 itself.
LONE_STATEMENT = "855fc822d61323e94c74dd31162d3e2c473194f4283a398a584dbe70a6728168"
#    D3: two statements with the same (empty) qualifiers are two entries: m = H(01 | u32(4) 0 rel2 | u32(4) 1 rel2).
IDENTICAL_PARALLEL = "eed40b179eca6e26932657c4032d1bcff3413b2535167daff74fac8aa19cd267"

# E. a node whose property changed: a: [] {k: "v1"} at revision 1, a: [] {k: "v2"} at revision 2.
#    props = H(01 | u32(1) "k" | H(00 "v1"))  or  H(00 "v2"); node = H(01 | u32(1) "l" E | u32(1) "p" props).
PROP_V1 = "3b8439b07143824514346c59528399af20afc8a43911c1d93b3985272a26dbcc"
PROP_V2 = "81b1b4a2cef555c68ffc1d932a716ff97182bf55cd384c8acb9ac74f7c05d19c"

# F. chain. Revision 1: prev = 64 zeros, seq 1, kind genesis, committed_ms 1000, actor alice, actor_type human,
#    conn_user svc, op_count 0, state_root = EMPTY, no records (records_digest = 64 zeros).
#    bytes hashed: "19:ivg-ledger-chain-v1" "64:" 64*"0" "1:1" "7:genesis" "4:1000" "5:alice" "5:human" "3:svc" "1:0"
#    "64:" EMPTY "64:" 64*"0"      (each as decimal-length ":" text, concatenated, no separators)
CHAIN_1 = "713a422ac66b9e02cf18a6d0d203ace05cf768b3fa65f0e8a2d7d468df12d003"
#    Revision 2: one record, canonical JSON
#    {"attr":"k","entity_id":"a","entity_kind":"node","flags":[],"graph":null,"new":"v","op":"set_prop","ordinal":1,
#     "prior":null,"seq":2}    (one line, no spaces; the note does not list the key set, see the e2e file's header)
#    d_1 = SHA-256 hex of those bytes; records_digest = SHA-256 hex of (64 zeros || d_1) as ASCII.
#    state_root = ROOT_A_V (a: [] {k: "v"}); seq 2, kind changeset, committed_ms 2000, op_count 1.
RECORD_1 = (
    '{"attr":"k","entity_id":"a","entity_kind":"node","flags":[],"graph":null,"new":"v","op":"set_prop",'
    '"ordinal":1,"prior":null,"seq":2}'
)
RECORD_1_DIGEST = "b04aa4ca64a6631f06eb403ba78c516a825f8173058f2cfb26167e015be2a73b"
RECORDS_DIGEST_1 = "e7e652082fa38a327beb389ac92367f22b1cca90d9bf0521aad96fc336b2e3b6"
ROOT_A_V = "36d26471862826f864f0fddb5d817bf2b1934eed597befeace1c63709d7044a6"  # a: [] {k: "v"}
CHAIN_2 = "c24086e36919994b5725ad7f2471aeafc50eb76abd2e0e5b419852270c54d13b"

# G. a node that could not be read and holds state (docs/ledger-state-root.md, "A node that could not be read and holds
#    state"; the note's vectors 12 and 13). The node is the readable node's two children and a third, "u", the unreadable
#    leaf U = H(02) = dbc1b4c9...d986 (it is not E, and not H(00)).
#    Vector 12, a: unreadable [L] {k: "v"}. H("a") = ca97..., path c/a/9/7, as in B.
#      labels = H(01 | u32(1) "L" | H(00))                 = 9e88c047...26c5
#      props  = H(01 | u32(1) "k" | H(00 "v"))             = 4331a06a...bb45
#      node   = H(01 | 00000001 "l" labels | 00000001 "p" props | 00000001 "u" U)
#      the bytes hashed, in hex:
#        01 00000001 6c 9e88c04704c5f040ca92c6cc393d4c0e9140b41fbb629b01b78c69e5e96b26c5
#           00000001 70 4331a06a76028b9f6fe5488e4e28d595e2b22403ce36f8ff7134840de194bb45
#           00000001 75 dbc1b4c900ffe48d575b5da5c638040125f65db0fe3e24494b76ea986457d986
#      node = 7e1c42fa...c582; then the bucket chain of B, KN, and root = H(01 | 00000001 "n" KN | 00000001 "r" E).
UNREADABLE_WITH_STATE = "39c431e40e3bf516dbc94e4aeb39473342a63a4b4d2a3409fd7906e17a510ee4"
#    Vector 13, a: unreadable [] {k: ""}: labels = E, props = H(01 | u32(1) "k" | H(00)) = 6b0a528b...cd15,
#      node = H(01 | 00000001 "l" E | 00000001 "p" props | 00000001 "u" U) = 7a0f0c42...4723.
UNREADABLE_WITH_EMPTY_VALUE = "3787c31d83ca3e4c9b10d2c1157393a2b79f3a415cac3fbda0fc3034bd484197"

# Rows of the note's own table of vectors that need no multi-statement rule (checked against the oracle only).
NOTE_VECTORS = {
    12: (UNREADABLE_WITH_STATE, {"a": (["L"], {"k": "v"}, UNREADABLE)}, []),
    13: (UNREADABLE_WITH_EMPTY_VALUE, {"a": ([], {"k": ""}, UNREADABLE)}, []),
    2: ("8881e9fd8b066e7c81a7f86c49bc3f6d81a24eed1f587a085edac43f8da0ec93", {"a": ([], {})}, []),
    4: ("84ab939cc9f6e92606f1ff23c1cf92e0c540f503759fa6872ee2194f991ee390", {"a": (["L"], {"k": ""})}, []),
    5: ("b3a9963c67f82526cc05fb60e1d6a919e065e7e4e9ca2910a6e9361d46123d61", {"a": (["L"], {"k": UNREADABLE})}, []),
    6: ("b2c40431bf1ecbad2a46c1ecb51944231d67ace234160d3ef1637cd835da1378", {"a": (["L"], {})}, []),
    7: ("a6f1b1108cdeaff8bee1c7c0735631f5f37f2824b22cbfe3f429ea67f25e276f", {"a": (UNREADABLE, {"k": "v"})}, []),
    8: ("17220dec0647c64bc1e1332dc802a3a7c3efb4549438dce5c0a6ad955bae62a7", {"a": UNREADABLE}, []),
    11: (
        "3356ca1a2a46a32f811271df05426c6e616026c0d21861ab4d081f669b8c3f03",
        {"a": ([], {}), "b": ([], {})},
        [
            ("a", "KNOWS", "b", None, {"w": "1.0"}),
            ("a", "KNOWS", "b", "g1", {}),
            ("b", "KNOWS", "a", None, {"w": UNREADABLE, "x": ""}),
            ("a", "LIKES", "b", None, UNREADABLE),
        ],
    ),
}


def _a_b():
    return {"a": ([], {}), "b": ([], {})}


def _knows(quals):
    return ("a", "KNOWS", "b", None, quals)


CASES = {
    "empty": (EMPTY, {}, []),
    "one_node": (ONE_NODE, {"a": (["L"], {"k": "v"})}, []),
    "two_nodes_two_buckets": (TWO_NODES, {"a": ([], {}), "b": (["L"], {"k": "v"})}, []),
    "parallel_statements": (PARALLEL, _a_b(), [_knows({"w": "1"}), _knows({})]),
    "parallel_statements_reversed": (PARALLEL, _a_b(), [_knows({}), _knows({"w": "1"})]),
    "lone_statement": (LONE_STATEMENT, _a_b(), [_knows({"w": "1"})]),
    "identical_parallel": (IDENTICAL_PARALLEL, _a_b(), [_knows({}), _knows({})]),
    "property_v1": (PROP_V1, {"a": ([], {"k": "v1"})}, []),
    "property_v2": (PROP_V2, {"a": ([], {"k": "v2"})}, []),
    "node_with_value": (ROOT_A_V, {"a": ([], {"k": "v"})}, []),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_oracle_reproduces_hand_computed_root(name):
    expected, nodes, statements = CASES[name]
    assert oracle.state_root(nodes, statements) == expected


@pytest.mark.parametrize("number", sorted(NOTE_VECTORS))
def test_oracle_reproduces_the_notes_own_vector(number):
    expected, nodes, statements = NOTE_VECTORS[number]
    assert oracle.state_root(nodes, statements) == expected


def test_the_cases_are_four_distinct_states_not_one_digest_repeated():
    digests = {EMPTY, ONE_NODE, TWO_NODES, PARALLEL, LONE_STATEMENT, IDENTICAL_PARALLEL, PROP_V1, PROP_V2, ROOT_A_V}
    assert len(digests) == 9


def test_oracle_property_change_is_history_free():
    """The root after v1 -> v2 is the root of a graph that only ever held v2 (FR-009: a function of the state)."""
    assert oracle.state_root({"a": ([], {"k": "v1"})}) == PROP_V1
    assert oracle.state_root({"a": ([], {"k": "v2"})}) == PROP_V2
    assert PROP_V1 != PROP_V2


def test_oracle_record_digest_and_chain():
    import json

    assert oracle.record_digest(json.loads(RECORD_1)) == RECORD_1_DIGEST
    assert oracle.records_digest([RECORD_1_DIGEST]) == RECORDS_DIGEST_1
    c1 = oracle.chain_hash(
        prev="0" * 64, seq=1, kind="genesis", committed_ms=1000, actor="alice", actor_type="human",
        conn_user="svc", op_count=0, state_root_hex=EMPTY, digests=[],
    )
    assert c1 == CHAIN_1
    c2 = oracle.chain_hash(
        prev=c1, seq=2, kind="changeset", committed_ms=2000, actor="alice", actor_type="human",
        conn_user="svc", op_count=1, state_root_hex=ROOT_A_V, digests=[RECORD_1_DIGEST],
    )
    assert c2 == CHAIN_2


# H. record digests, one per case the note's "The record digest" section has to cover. The text is typed out by hand from
#    the note (keys ascending, compact, only `"`, `\` and control characters escaped) and hashed as UTF-8 by a
#    straight-line hashlib script; nothing here came from IVG or from json.dumps.
#    Every field: a statement's qualifier changed from "1" to "2" in a named graph, by a statement id the commit assigned.
#      text  {"attr":"w","entity_id":"7","entity_kind":"rel","flags":["assigned_stmt"],"graph":"g1","new":"2",
#             "op":"set_qual","ordinal":3,"prior":"1","seq":12}
#      bytes 7b2261747472223a2277222c22656e746974795f6964223a2237222c22656e746974795f6b696e64223a2272656c222c22666c616773
#            223a5b2261737369676e65645f73746d74225d2c226772617068223a226731222c226e6577223a2232222c226f70223a227365745f
#            7175616c222c226f7264696e616c223a332c227072696f72223a2231222c22736571223a31327d
RECORD_EVERY_FIELD = {
    "attr": "w",
    "entity_id": "7",
    "entity_kind": "rel",
    "flags": ["assigned_stmt"],
    "graph": "g1",
    "new": "2",
    "op": "set_qual",
    "ordinal": 3,
    "prior": "1",
    "seq": 12,
}
RECORD_EVERY_FIELD_TEXT = (
    '{"attr":"w","entity_id":"7","entity_kind":"rel","flags":["assigned_stmt"],"graph":"g1","new":"2",'
    '"op":"set_qual","ordinal":3,"prior":"1","seq":12}'
)
RECORD_EVERY_FIELD_DIGEST = "7ba179bca64e5f75d66137ea5cb727915b40674493a361276c1c6364fa1f7a13"
#    A non-ASCII id: "Zo", U+00EB, U+65E5, then a quote, a backslash, a slash, a tab, U+001F and U+007F. The quote, the
#    backslash and the tab are escaped (\" \\ \t), U+001F is \u001f, the slash, U+007F and both non-ASCII characters are
#    written as themselves, and the bytes hashed are UTF-8 (U+00EB is c3ab, U+65E5 is e697a5). The id between its quotes:
#      5a6f c3ab e697a5 5c22 5c5c 2f 5c74 5c7530303166 7f
RECORD_NON_ASCII = {
    "attr": "",
    "entity_id": 'Zoë日"\\/\t\x1f\x7f',
    "entity_kind": "node",
    "flags": [],
    "graph": None,
    "new": "",
    "op": "create_node",
    "ordinal": 1,
    "prior": None,
    "seq": 2,
}
RECORD_NON_ASCII_TEXT = (
    '{"attr":"","entity_id":"Zoë日\\"\\\\/\\t\\u001f\x7f","entity_kind":"node","flags":[],"graph":null,'
    '"new":"","op":"create_node","ordinal":1,"prior":null,"seq":2}'
)
RECORD_NON_ASCII_DIGEST = "297d9af17d5d3333d9485a13d7327da9d5787c0c99f521b4520185e160c1a290"
#    A genesis record of a statement in the default graph: the genesis keeps the graph as the table does, a NUL character,
#    which the JSON writes as the six characters \u0000 (and not as null, which is what a commit writes). The graph
#    between its quotes:  5c 7530303030
RECORD_DEFAULT_GRAPH_GENESIS = {
    "attr": "w",
    "entity_id": "1",
    "entity_kind": "rel",
    "flags": ["genesis"],
    "graph": "\x00",
    "new": "1",
    "op": "set_qual",
    "ordinal": 5,
    "prior": None,
    "seq": 1,
}
RECORD_DEFAULT_GRAPH_GENESIS_TEXT = (
    '{"attr":"w","entity_id":"1","entity_kind":"rel","flags":["genesis"],"graph":"\\u0000","new":"1",'
    '"op":"set_qual","ordinal":5,"prior":null,"seq":1}'
)
RECORD_DEFAULT_GRAPH_GENESIS_DIGEST = "7dcdd3d7d0f17ac8d37910ff77d67d99e87db87ee47bec5facb46eb5beb1ce78"

RECORD_CASES = {
    "every_field": (RECORD_EVERY_FIELD, RECORD_EVERY_FIELD_TEXT, RECORD_EVERY_FIELD_DIGEST),
    "non_ascii_id": (RECORD_NON_ASCII, RECORD_NON_ASCII_TEXT, RECORD_NON_ASCII_DIGEST),
    "default_graph_genesis": (
        RECORD_DEFAULT_GRAPH_GENESIS,
        RECORD_DEFAULT_GRAPH_GENESIS_TEXT,
        RECORD_DEFAULT_GRAPH_GENESIS_DIGEST,
    ),
}


@pytest.mark.parametrize("name", sorted(RECORD_CASES))
def test_oracle_writes_the_record_text_the_note_describes_and_its_digest_is_the_hand_computed_one(name):
    record, text, digest = RECORD_CASES[name]
    assert oracle.canonical_json(record) == text
    assert oracle.record_digest(record) == digest


def test_the_record_cases_are_three_distinct_digests():
    assert len({d for _, _, d in RECORD_CASES.values()}) == 3


@pytest.mark.parametrize(
    "view, graph", [(None, None), ("", "\x00"), ("g1", "g1")], ids=["null", "empty string", "named"]
)
def test_a_sql_reader_recovers_the_stored_graph_from_the_view_null_is_null_and_empty_is_nul(view, graph):
    assert oracle.graph_of_view(view) == graph


def test_a_nul_in_the_graph_is_not_a_null_in_the_digest():
    assert oracle.record_digest(dict(RECORD_DEFAULT_GRAPH_GENESIS, graph=None)) != RECORD_DEFAULT_GRAPH_GENESIS_DIGEST


def test_oracle_reads_an_unreadable_node_line_that_holds_state_and_one_that_holds_nothing():
    head = '{"type":"header","format":"ivg-ledger-export","version":2}\n'
    held = head + '{"type":"node","id":"a","labels":["L"],"props":{"k":"v"},"unreadable":true}'
    assert oracle.state_root_from_export_text(held) == UNREADABLE_WITH_STATE
    nothing = head + '{"type":"node","id":"a","unreadable":true}'
    assert oracle.state_root_from_export_text(nothing) == NOTE_VECTORS[8][0]


def test_oracle_export_reader_matches_constructed_state():
    text = "\n".join(
        [
            '{"type":"header","format":"ivg-ledger-export","version":1}',
            '{"type":"node","id":"a","labels":[],"props":{}}',
            '{"type":"node","id":"b","labels":[],"props":{}}',
            '{"type":"rel","s":"a","p":"KNOWS","o":"b","graph":null,"quals":{"w":"1"},"stmt_id":"7"}',
            '{"type":"rel","s":"a","p":"KNOWS","o":"b","graph":null,"quals":{},"stmt_id":"9"}',
        ]
    )
    assert oracle.state_root_from_export_text(text) == PARALLEL


# ---------------------------------------------------------------------------------------------------------------------
# Part 2: the same states, built as ledger records and folded by IVG's pure-Python replay
# ---------------------------------------------------------------------------------------------------------------------

from iris_vector_graph.ledger.replay import MutationRecord  # noqa: E402
from iris_vector_graph.ledger.state_root import StateRootTracker, replay_with_roots  # noqa: E402

_REASON = '{"reason":"error"}'
_KNOWS = '{"graph":null,"o":"b","p":"KNOWS","s":"a"}'


class _Rows:
    """Builds records in (seq, ordinal) order."""

    def __init__(self):
        self.records = []
        self._ordinal = {}

    def add(self, seq, op, kind, eid, attr="", prior=None, new=None, graph=None):
        self._ordinal[seq] = self._ordinal.get(seq, 0) + 1
        self.records.append(
            MutationRecord(
                seq=seq, ordinal=self._ordinal[seq], op=op, entity_kind=kind, entity_id=eid,
                attr=attr, prior=prior, new=new, graph=graph,
            )
        )
        return self

    def node(self, seq, nid, labels=(), props=None):
        self.add(seq, "create_node", "node", nid)
        for label in labels:
            self.add(seq, "add_label", "node", nid, attr=label)
        for k, v in (props or {}).items():
            self.add(seq, "set_prop", "node", nid, attr=k, new=v)
        return self

    def rel(self, seq, sid, tuple_json, quals=None):
        self.add(seq, "create_rel", "rel", sid, new=tuple_json)
        for k, v in (quals or {}).items():
            self.add(seq, "set_qual", "rel", sid, attr=k, new=v)
        return self


def _root_after_all(rows):
    tracker = StateRootTracker()
    for r in rows.records:
        tracker.apply(r)
    return tracker.root_hex()


def _ab():
    return _Rows().node(1, "a").node(1, "b")


def _ivg_cases():
    return {
        "empty": (EMPTY, _Rows()),
        "one_node": (ONE_NODE, _Rows().node(1, "a", ["L"], {"k": "v"})),
        "two_nodes_two_buckets": (TWO_NODES, _Rows().node(1, "a").node(1, "b", ["L"], {"k": "v"})),
        "parallel_statements": (PARALLEL, _ab().rel(2, "7", _KNOWS, {"w": "1"}).rel(2, "9", _KNOWS)),
        "parallel_statements_reversed": (PARALLEL, _ab().rel(2, "9", _KNOWS).rel(2, "7", _KNOWS, {"w": "1"})),
        "lone_statement": (LONE_STATEMENT, _ab().rel(2, "7", _KNOWS, {"w": "1"})),
        "identical_parallel": (IDENTICAL_PARALLEL, _ab().rel(2, "7", _KNOWS).rel(2, "9", _KNOWS)),
        "node_with_value": (ROOT_A_V, _Rows().node(1, "a", props={"k": "v"})),
    }


@pytest.mark.parametrize("name", sorted(_ivg_cases()))
def test_ivg_replay_root_equals_the_hand_computed_root(name):
    expected, rows = _ivg_cases()[name]
    assert _root_after_all(rows) == expected


def test_ivg_replay_root_after_a_property_change_per_revision():
    rows = _Rows().node(1, "a", props={"k": "v1"})
    rows.add(2, "set_prop", "node", "a", attr="k", prior="v1", new="v2")
    _state, roots, _redacted = replay_with_roots(rows.records)
    assert roots == {1: PROP_V1, 2: PROP_V2}


def test_ivg_replay_root_for_the_notes_unreadable_rows():
    # vector 5: the property could not be read
    r5 = _Rows().node(1, "a", ["L"]).add(2, "mark_unreadable", "node", "a", attr="prop:k", new=_REASON)
    assert _root_after_all(r5) == NOTE_VECTORS[5][0]
    # vector 8: the node could not be read
    r8 = _Rows().add(1, "mark_unreadable", "node", "a", new=_REASON)
    assert _root_after_all(r8) == NOTE_VECTORS[8][0]
    # vector 7: the label set could not be read, the property has a value
    r7 = _Rows().node(1, "a", ["L"], {"k": "v"}).add(2, "mark_unreadable", "node", "a", attr="labels", new=_REASON)
    assert _root_after_all(r7) == NOTE_VECTORS[7][0]


def test_ivg_replay_root_for_the_notes_vectors_12_and_13():
    # the node could not be read; a label and a property were recorded after the mark
    r12 = (
        _Rows()
        .add(1, "mark_unreadable", "node", "a", new=_REASON)
        .add(2, "add_label", "node", "a", attr="L", new="")
        .add(2, "set_prop", "node", "a", attr="k", new="v")
    )
    assert _root_after_all(r12) == UNREADABLE_WITH_STATE == NOTE_VECTORS[12][0]
    r13 = _Rows().add(1, "mark_unreadable", "node", "a", new=_REASON).add(2, "set_prop", "node", "a", attr="k", new="")
    assert _root_after_all(r13) == UNREADABLE_WITH_EMPTY_VALUE == NOTE_VECTORS[13][0]


def test_ivg_chain_functions_equal_the_hand_computed_chain():
    from iris_vector_graph.ledger import chain as ivg_chain

    assert ivg_chain.records_digest([RECORD_1_DIGEST]) == RECORDS_DIGEST_1
    c1 = ivg_chain.chain_hash("0" * 64, 1, "genesis", 1000, "alice", "human", "svc", 0, EMPTY, "0" * 64)
    assert c1 == CHAIN_1
    c2 = ivg_chain.chain_hash(c1, 2, "changeset", 2000, "alice", "human", "svc", 1, ROOT_A_V, RECORDS_DIGEST_1)
    assert c2 == CHAIN_2


def test_ivg_replay_root_for_the_notes_vector_11():
    g1 = '{"graph":"g1","o":"b","p":"KNOWS","s":"a"}'
    ba = '{"graph":null,"o":"a","p":"KNOWS","s":"b"}'
    likes = '{"graph":null,"o":"b","p":"LIKES","s":"a"}'
    rows = (
        _ab()
        .rel(2, "1", _KNOWS, {"w": "1.0"})
        .rel(2, "2", g1)
        .rel(2, "3", ba, {"x": ""})
        .add(2, "mark_unreadable", "rel", "3", attr="qual:w", new=_REASON)
        .add(2, "mark_unreadable", "rel", likes, new=_REASON)
    )
    assert _root_after_all(rows) == NOTE_VECTORS[11][0]
