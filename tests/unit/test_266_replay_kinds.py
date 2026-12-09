"""Spec 266 T055: replay, diff and export carry the kinds typed records hold (contracts/ledger-format.md).

Records are built here as the typed apply writes them (``pt=``/``nt=``/``rv=2`` after the other flags) and as 4.8.0
wrote them (no type flags). A replayed value is its text, with ``.kind`` the kind of the record that wrote it (None for
an untyped one); it equals its text, so every reader of text reads it as before. A diff sees a change of kind with the
same text; the state root, which hashes text (rule L2), does not. The export writes version 3 only when a value has a
recorded kind that is not a plain string (the fingerprint's rule), and is otherwise version 1's bytes.
"""

from __future__ import annotations

import json

import pytest

from iris_vector_graph.ledger import state_root
from iris_vector_graph.ledger.export import export_ndjson
from iris_vector_graph.ledger.replay import GraphState, MutationRecord, compute_diff, reconstruct

T = ["rv=2"]


def _rec(seq, ordinal, op, kind, eid, attr, prior, new, pt=None, nt=None, flags=()):
    fl = list(flags) + ([f"pt={pt}", f"nt={nt}", "rv=2"] if nt is not None else [])
    return MutationRecord(seq, ordinal, op, kind, eid, attr, prior, new, None, fl)


def _node(seq, n="n"):
    return _rec(seq, 1, "create_node", "node", n, "", None, "")


def _rel(seq, sid="1", s="a", p="R", o="b"):
    return _rec(seq, 1, "create_rel", "rel", sid, "", None,
                json.dumps({"graph": None, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":")))


HISTORY = [
    _node(1),
    _rec(1, 2, "set_prop", "node", "n", "age", None, "30", "null", "string"),
    _rec(2, 1, "set_prop", "node", "n", "age", "30", "30", "string", "integer"),
    _rec(2, 2, "set_prop", "node", "n", "old", None, "true"),  # a 4.8.0 record
    _rel(3),
    _rec(3, 2, "set_qual", "rel", "1", "w", None, "1", "null", "string"),
    _rec(4, 1, "set_qual", "rel", "1", "w", "1", "1", "string", "integer"),
]


def _state(records):
    return reconstruct(records, None)


def test_a_replayed_value_is_its_text_with_its_records_kind():
    st = _state(HISTORY)
    age, old = st.nodes["n"].props["age"], st.nodes["n"].props["old"]
    assert (age, age.kind) == ("30", "integer")
    assert (old, getattr(old, "kind", None)) == ("true", None)
    w = st.statements["1"].quals["w"]
    assert (w, w.kind) == ("1", "integer")
    assert isinstance(age, str) and age == "30" and hash(age) == hash("30")


def test_a_removal_recorded_from_a_null_set_takes_the_value():
    recs = HISTORY + [_rec(5, 1, "remove_prop", "node", "n", "age", "30", None, "integer", "null")]
    assert "age" not in _state(recs).nodes["n"].props


def test_a_diff_sees_a_kind_change_with_the_same_text():
    d = compute_diff(HISTORY[2:3] + HISTORY[6:7])
    by_attr = {e.attr: e for e in d.entries}
    e = by_attr["prop:age"]
    assert (e.before, e.before_kind, e.after, e.after_kind) == ("30", "string", "30", "integer")
    q = by_attr["qual:w"]
    assert (q.before_kind, q.after_kind) == ("string", "integer")
    inv = {x.attr: x for x in d.inverse().entries}["prop:age"]
    assert (inv.before_kind, inv.after_kind) == ("integer", "string")


def test_the_wire_carries_kinds_only_when_a_side_has_one():
    d = compute_diff(HISTORY)
    wires = {e["attr"]: e for e in d.to_list() if e["entity_kind"] == "node"}
    assert wires["prop:age"]["after_kind"] == "integer" and "before_kind" not in wires["prop:age"]
    assert "after_kind" not in wires["prop:old"] and "before_kind" not in wires["prop:old"]


def test_an_untyped_diff_is_4_8_0s():
    """No typed record, no kind and no new wire key: the entries are 4.8.0's."""
    d = compute_diff([_node(1), _rec(1, 2, "set_prop", "node", "n", "a", None, "1"),
                      _rec(2, 1, "set_prop", "node", "n", "a", "1", "2")])
    assert [e.to_wire() for e in d.entries] == [
        {"entity_kind": "node", "entity_id": "n", "attr": "", "before": None, "after": ""},
        {"entity_kind": "node", "entity_id": "n", "attr": "prop:a", "before": None, "after": "2"}]


def test_the_state_root_hashes_text_only():
    """Rule L2: a kind-only change leaves the root where it was."""
    a = state_root.state_root_of(_state(HISTORY[:2]))
    b = state_root.state_root_of(_state(HISTORY[:3]))
    assert a == b


def test_the_export_is_version_3_with_typed_values(tmp_path):
    path = tmp_path / "x.ndjson"
    export_ndjson(_state(HISTORY), str(path))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"format":"ivg-ledger-export","type":"header","version":3}'
    node = json.loads(lines[1])
    assert node["props"] == {"age": {"type": "integer", "value": "30"}, "old": "true"}
    rel = json.loads(lines[2])
    assert rel["quals"] == {"w": {"type": "integer", "value": "1"}}


@pytest.mark.parametrize("text, kind, store, plain", [
    ("x", "string", "node", True), ("true", "string", "node", False), ("1", "string", "node", True),
    ("1", "string", "rel", False), ("0.95", "string", "rel", False), ("x", "string", "rel", True),
])
def test_the_export_writes_a_plain_string_as_text(tmp_path, text, kind, store, plain):
    recs = [_node(1), _rel(1)]
    if store == "node":
        recs.append(_rec(2, 1, "set_prop", "node", "n", "k", None, text, "null", kind))
    else:
        recs.append(_rec(2, 1, "set_qual", "rel", "1", "k", None, text, "null", kind))
    path = tmp_path / "x.ndjson"
    export_ndjson(_state(recs), str(path))
    lines = path.read_text(encoding="utf-8").splitlines()
    got = json.loads(lines[1])["props"]["k"] if store == "node" else json.loads(lines[2])["quals"]["k"]
    assert got == (text if plain else {"type": kind, "value": text})
    assert json.loads(lines[0])["version"] == (1 if plain else 3)


def test_an_untyped_state_exports_version_1_bytes(tmp_path):
    recs = [_node(1), _rec(1, 2, "set_prop", "node", "n", "a", None, "1"), _rel(1),
            _rec(1, 3, "set_qual", "rel", "1", "w", None, "0.5")]
    path = tmp_path / "x.ndjson"
    export_ndjson(_state(recs), str(path))
    assert path.read_bytes() == (
        b'{"format":"ivg-ledger-export","type":"header","version":1}\n'
        b'{"id":"n","labels":[],"props":{"a":"1"},"type":"node"}\n'
        b'{"graph":null,"o":"b","p":"R","quals":{"w":"0.5"},"s":"a","type":"rel"}\n')


def test_a_graph_state_copies_keep_the_kind():
    import copy

    st = _state(HISTORY)
    v = copy.deepcopy(st).nodes["n"].props["age"]
    assert (v, v.kind) == ("30", "integer")
    assert isinstance(GraphState(), GraphState)


def test_a_version_3_file_has_the_root_of_its_state(tmp_path):
    """state_root_from_export reads a typed value as its text (rule L2), so the file's root is the state's."""
    path = tmp_path / "x.ndjson"
    st = _state(HISTORY)
    export_ndjson(st, str(path))
    assert state_root.state_root_from_export(str(path)) == state_root.state_root_of(st)


@pytest.mark.parametrize("bad", [{"type": "integer"}, {"type": "integer", "value": 30}, {"value": "30"},
                                 {"type": "integer", "value": "30", "x": 1}])
def test_a_typed_value_of_another_shape_is_refused(tmp_path, bad):
    path = tmp_path / "x.ndjson"
    path.write_text('{"format":"ivg-ledger-export","type":"header","version":3}\n'
                    + json.dumps({"type": "node", "id": "n", "labels": [], "props": {"k": bad}}) + "\n",
                    encoding="utf-8")
    with pytest.raises(ValueError):
        state_root.state_root_from_export(str(path))


def test_a_typed_value_in_a_version_1_file_is_refused(tmp_path):
    path = tmp_path / "x.ndjson"
    path.write_text('{"format":"ivg-ledger-export","type":"header","version":1}\n'
                    '{"id":"n","labels":[],"props":{"k":{"type":"integer","value":"30"}},"type":"node"}\n',
                    encoding="utf-8")
    with pytest.raises(ValueError):
        state_root.state_root_from_export(str(path))


# ------------------------------------------------------------------------------------------- as-of scratch rows


def _scratch(records):
    from iris_vector_graph.ledger import asof_scratch

    return asof_scratch.state_rows(_state(records))


@pytest.mark.parametrize("text, kind, stored", [
    ("30", "integer", 30), ("0.5", "float", "0.5"), ("1e+20", "float", "1e+20"), ("1e+300", "float", "1e+300"),
    ("-0.0", "float", "-0.0"), ("nan", "float", "nan"), ("-inf", "float", "-inf"),
    ("true", "boolean", "true"),
    ("[1,2]", "list", "[1, 2]"), ('{"a":1}', "map", '{"a": 1}'), ("", "string", "\x00"), ("x", "string", "x"),
    ("30", None, "30"), ("", None, ""),
])
def test_a_scratch_node_value_is_stored_as_a_typed_writer_stores_it(text, kind, stored):
    """An as-of read's rows hold a typed value as the 4.9.0 node writer binds it (typed_kinds.node_stored), so the
    readers type it as they type the live row, but a float: its FloatText with marker F, as a ledger commit stores it
    (a $DOUBLE reaches CY_TYPED_AT as IRIS's text, 301 digits for 1e300 and 0 for -0.0). An untyped (4.8.0) record's
    text is stored as 4.8.0 stored it."""
    recs = [_node(1), _rec(1, 2, "set_prop", "node", "n", "k", None, text, "null" if kind else None, kind)]
    ((g, s, k, val, val_key, _mark),) = _scratch(recs)["rdf_props"]
    assert (val, type(val)) == (stored, type(stored))
    assert val_key == (stored if isinstance(stored, str) else text)[:128]


@pytest.mark.parametrize("text, kind, leaf", [
    ("1", "integer", 1), ("1", "string", "1"), ("0.95", "string", "0.95"), ("true", "string", "true"),
    ("0.5", "float", 0.5), ("nan", "float", "NAN"), ("inf", "float", "INF"), ("-inf", "float", "-INF"),
    ("[1,2]", "list", [1, 2]), ("[1,2]", "string", "[1,2]"), ("true", "boolean", True),
    ("1", None, 1), ("true", None, True), ("x", None, "x"),
])
def test_a_scratch_qualifier_is_the_leaf_a_typed_writer_stores(text, kind, leaf):
    """A typed qualifier is the JSON leaf of typed_kinds.rel_stored: its kind, not a guess from its text (a string
    "1" stays a string); an untyped one is read from its text as 4.8.0 read it."""
    recs = [_node(1), _rel(1), _rec(2, 1, "set_qual", "rel", "1", "k", None, text, "null" if kind else None, kind)]
    ((_g, _s, _p, _o, quals, _ek, _marks),) = _scratch(recs)["rdf_edges"]
    got = json.loads(quals)["k"]
    assert (got, type(got)) == (leaf, type(leaf))


@pytest.mark.parametrize("text, kind, mark", [
    ("true", "string", "S"), ("[1,2]", "string", "S"), ("\x00", "string", "S"), ("x", "string", None),
    ("", "string", None), ("1", "string", None), ("30", "integer", None), ("true", "boolean", None),
    ("0.5", "float", "F"), ("nan", "float", "F"), ("-0.0", "float", "F"), ("1e+300", "float", "F"), ("true", None, None),
    ("[1,2]", None, None),
])
def test_a_scratch_node_value_carries_the_marker_the_typed_writer_sets(text, kind, mark):
    """Spec 266 T055: the marker of an as-of row is the one the live row of that revision had (typed_kinds.node_marker):
    a string 4.8.0's bytes would read as another kind is marked "S"; an untyped (4.8.0) record has none."""
    recs = [_node(1), _rec(1, 2, "set_prop", "node", "n", "k", None, text, "null" if kind else None, kind)]
    ((*_, got),) = _scratch(recs)["rdf_props"]
    assert got == mark


@pytest.mark.parametrize("text, kind, marks", [
    ("1", "string", {"k": "S"}), ("0.95", "string", {"k": "S"}), ("true", "string", {"k": "S"}),
    ("[1,2]", "string", {"k": "S"}), ("nan", "float", {"k": "F"}), ("-inf", "float", {"k": "F"}),
    ("x", "string", None), ("1", "integer", None), ("0.5", "float", None), ("1", None, None), ("true", None, None),
])
def test_a_scratch_relationship_carries_the_leaf_markers_the_typed_writer_sets(text, kind, marks):
    """The row's leaf markers as JSON ``{leaf: letter}`` (typed_kinds.rel_marker), None when no leaf has one."""
    recs = [_node(1), _rel(1), _rec(2, 1, "set_qual", "rel", "1", "k", None, text, "null" if kind else None, kind)]
    ((*_, got),) = _scratch(recs)["rdf_edges"]
    assert (json.loads(got) if got else None) == marks


def test_rows_have_marks_only_when_a_value_carries_one():
    from iris_vector_graph.ledger import asof_scratch

    plain = [_node(1), _rec(1, 2, "set_prop", "node", "n", "k", None, "true", None, None)]
    assert asof_scratch.rows_have_marks(_scratch(plain)) is False
    typed = [_node(1), _rec(1, 2, "set_prop", "node", "n", "k", None, "true", "null", "string")]
    assert asof_scratch.rows_have_marks(_scratch(typed)) is True
    rel = [_node(1), _rel(1), _rec(2, 1, "set_qual", "rel", "1", "k", None, "1", "null", "string")]
    assert asof_scratch.rows_have_marks(_scratch(rel)) is True


def test_the_oracle_reads_a_version_3_file_to_the_same_root(tmp_path):
    """tests/oracle/ledger_state_root.py, written from docs/ledger-state-root.md alone, reads a version 3 export (a
    typed value is its text) and agrees with this checkout's root of the state."""
    from tests.oracle import ledger_state_root as oracle

    path = tmp_path / "x.ndjson"
    st = _state(HISTORY)
    export_ndjson(st, str(path))
    text = path.read_text(encoding="utf-8")
    assert json.loads(text.splitlines()[0])["version"] == 3
    assert oracle.state_root_from_export_text(text) == state_root.state_root_of(st)


@pytest.mark.parametrize("bad", [{"type": "integer"}, {"type": "integer", "value": 30}, {"type": "date", "value": "x"},
                                 {"type": "integer", "value": "30", "x": 1}])
def test_the_oracle_refuses_a_typed_value_of_another_shape(bad):
    from tests.oracle import ledger_state_root as oracle

    text = ('{"format":"ivg-ledger-export","type":"header","version":3}\n'
            + json.dumps({"type": "node", "id": "n", "labels": [], "props": {"k": bad}}) + "\n")
    with pytest.raises(ValueError):
        oracle.state_root_from_export_text(text)


def test_the_oracle_refuses_a_typed_value_in_a_version_2_file():
    from tests.oracle import ledger_state_root as oracle

    text = ('{"format":"ivg-ledger-export","type":"header","version":2}\n'
            '{"id":"n","labels":[],"props":{"k":{"type":"integer","value":"30"}},"type":"node"}\n')
    with pytest.raises(ValueError):
        oracle.state_root_from_export_text(text)
