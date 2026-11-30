"""Spec 265 story 2 (IVG 4.8.0), slice (d): the ledger export carries unreadable items as format version 2.

No IRIS. The bytes are written by hand here, never taken from the exporter's own output:

* a state without unreadable items writes the same bytes as before (version 1, spec 263 FR-001 to FR-004);
* a state with any unreadable item writes `"version":2` and marks each unreadable item where its value would be:
  a node `"unreadable":true`, a label set `"labels":{"unreadable":true}`, a property or qualifier value
  `{"unreadable":true}`, a relationship `"unreadable":true`. The reason is not written (it is not state);
* a reader that knows only version 1 refuses the file before it writes anything (scenario 8).
"""

import json
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import state_root as SR
from iris_vector_graph.ledger.export import EXPORT_VERSION, export_ndjson
from iris_vector_graph.ledger.replay import GraphState, StmtState
from tests.unit.test_480_ledger_state_root import _ref_root
from tests.unit.test_480_unreadable_replay import mark, rec, tuple_json

U = SR.UNREADABLE

V1 = '{"format":"ivg-ledger-export","type":"header","version":1}'
V2 = '{"format":"ivg-ledger-export","type":"header","version":2}'


def _state():
    st = GraphState()
    for r in (
        rec(1, "create_node", "node", "a", "", None, ""),
        rec(1, "add_label", "node", "a", "L", None, "L"),
        rec(1, "set_prop", "node", "a", "k", None, "v"),
        mark(2, "node", "a", "prop:u", "timeout", "no answer"),
        rec(2, "set_prop", "node", "a", "e", None, ""),
        rec(2, "create_node", "node", "b", "", None, ""),
        mark(2, "node", "b", "labels", "error"),
        mark(2, "node", "c", "", "refused"),
        rec(3, "create_node", "node", "d", "", None, ""),
        rec(3, "create_node", "node", "e", "", None, ""),
        rec(3, "create_rel", "rel", "101", "", None, tuple_json("d", "R", "e")),
        rec(3, "set_qual", "rel", "101", "w", None, "1"),
        mark(3, "rel", "101", "qual:x", "error"),
        mark(3, "rel", tuple_json("e", "R", "d"), "", "unavailable"),
    ):
        st.apply(r)
    return st


EXPECTED_V2 = [
    V2,
    '{"id":"a","labels":["L"],"props":{"e":"","k":"v","u":{"unreadable":true}},"type":"node"}',
    '{"id":"b","labels":{"unreadable":true},"props":{},"type":"node"}',
    '{"id":"c","type":"node","unreadable":true}',
    '{"id":"d","labels":[],"props":{},"type":"node"}',
    '{"id":"e","labels":[],"props":{},"type":"node"}',
    '{"graph":null,"o":"e","p":"R","quals":{"w":"1","x":{"unreadable":true}},"s":"d","type":"rel"}',
    '{"graph":null,"o":"d","p":"R","s":"e","type":"rel","unreadable":true}',
]


def _read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8")


def test_a_state_with_unreadable_items_exports_as_version_2_with_a_marker_where_each_value_would_be(tmp_path):
    path = tmp_path / "x.ndjson"
    summary = export_ndjson(_state(), str(path))
    assert _read(path) == "\n".join(EXPECTED_V2) + "\n"
    assert (summary.nodes, summary.rels) == (5, 2)


def test_a_state_without_unreadable_items_still_exports_version_1_and_the_same_bytes(tmp_path):
    st = GraphState()
    for r in (
        rec(1, "create_node", "node", "a", "", None, ""),
        rec(1, "add_label", "node", "a", "L", None, "L"),
        rec(1, "set_prop", "node", "a", "k", None, "v"),
        rec(1, "create_node", "node", "b", "", None, ""),
        rec(1, "create_rel", "rel", "7", "", None, tuple_json("a", "R", "b")),
        rec(1, "set_qual", "rel", "7", "w", None, "1"),
    ):
        st.apply(r)
    path = tmp_path / "x.ndjson"
    export_ndjson(st, str(path))
    assert _read(path) == "\n".join(
        [
            V1,
            '{"id":"a","labels":["L"],"props":{"k":"v"},"type":"node"}',
            '{"id":"b","labels":[],"props":{},"type":"node"}',
            '{"graph":null,"o":"b","p":"R","quals":{"w":"1"},"s":"a","type":"rel"}',
        ]
    ) + "\n"
    assert EXPORT_VERSION == 1


def test_a_streamed_export_that_meets_an_unreadable_item_is_version_2_and_the_header_is_rewritten_in_place(tmp_path):
    rel = StmtState("a", "R", "b", None, unreadable=True)
    from iris_vector_graph.ledger.replay import NodeState

    stream = [
        ("node", "a", NodeState(labels={"L"}, props={"k": "v"})),
        ("node", "b", NodeState(unreadable=True)),
        ("rel", tuple_json("a", "R", "b"), rel),
    ]
    path = tmp_path / "s.ndjson"
    export_ndjson(iter(stream), str(path))
    assert _read(path) == "\n".join(
        [
            V2,
            '{"id":"a","labels":["L"],"props":{"k":"v"},"type":"node"}',
            '{"id":"b","type":"node","unreadable":true}',
            '{"graph":null,"o":"b","p":"R","s":"a","type":"rel","unreadable":true}',
        ]
    ) + "\n"


def test_a_streamed_export_with_nothing_unreadable_stays_version_1(tmp_path):
    from iris_vector_graph.ledger.replay import NodeState

    path = tmp_path / "s.ndjson"
    export_ndjson(iter([("node", "a", NodeState())]), str(path))
    assert _read(path) == V1 + '\n{"id":"a","labels":[],"props":{},"type":"node"}\n'


def test_the_root_read_from_a_version_2_file_is_the_root_of_the_state_and_of_the_independent_implementation(tmp_path):
    path = tmp_path / "x.ndjson"
    export_ndjson(_state(), str(path))
    want = _ref_root(
        {
            "a": (["L"], {"k": "v", "e": "", "u": U}),
            "b": (U, {}),
            "c": U,
            "d": ([], {}),
            "e": ([], {}),
        },
        {("d", "R", "e", None): {"w": "1", "x": U}, ("e", "R", "d", None): U},
    )
    assert SR.state_root_from_export(str(path)) == want == SR.state_root_of(_state())


def test_the_root_read_from_a_hand_written_version_2_file(tmp_path):
    path = tmp_path / "h.ndjson"
    path.write_text("\n".join(EXPECTED_V2) + "\n", encoding="utf-8")
    assert SR.state_root_from_export(str(path)) == SR.state_root_of(_state())


def test_a_marker_is_not_a_string_and_the_empty_string_is_not_a_marker(tmp_path):
    def root(value):
        path = tmp_path / "r.ndjson"
        path.write_text(
            "\n".join([V2, json.dumps({"type": "node", "id": "a", "labels": [], "props": {"k": value}})]) + "\n",
            encoding="utf-8",
        )
        return SR.state_root_from_export(str(path))

    assert root({"unreadable": True}) == _ref_root({"a": ([], {"k": U})}, {})
    assert root("") == _ref_root({"a": ([], {"k": ""})}, {})
    assert root({"unreadable": True}) != root("")
    with pytest.raises(ValueError):
        root({"unreadable": False})
    with pytest.raises(ValueError):
        root({"unreadable": True, "extra": 1})


@pytest.mark.parametrize(
    "line",
    [
        {"type": "node", "id": "a", "labels": {"unreadable": False}, "props": {}},
        {"type": "node", "id": "a", "labels": {"unreadable": True, "x": 1}, "props": {}},
        {"type": "node", "id": "a", "labels": {}, "props": {}},
        {"type": "node", "id": "a", "labels": [], "props": {"k": {"unreadable": 1}}},
        # an unreadable node line may hold what was recorded after the mark, but not an unreadable label set or value
        {"type": "node", "id": "a", "unreadable": True, "labels": {"unreadable": True}, "props": {}},
        {"type": "node", "id": "a", "unreadable": True, "labels": [], "props": {"k": {"unreadable": True}}},
        {"type": "rel", "s": "a", "p": "R", "o": "b", "graph": None, "unreadable": True, "quals": {"w": "1"}},
        {"type": "rel", "s": "a", "p": "R", "o": "b", "graph": None, "unreadable": "yes"},
    ],
    ids=[
        "false",
        "extra key",
        "empty dict",
        "int",
        "node with an unreadable label set",
        "node with an unreadable value",
        "rel with quals",
        "not true",
    ],
)
def test_a_marker_that_is_not_exactly_the_marker_is_refused_not_read_as_something_else(tmp_path, line):
    path = tmp_path / "bad.ndjson"
    path.write_text("\n".join([V2, json.dumps(line)]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        SR.state_root_from_export(str(path))


@pytest.mark.parametrize("version", [2.0, True, 1.0, "2"], ids=["2.0", "true", "1.0", "str"])
def test_the_reader_takes_a_version_as_the_importer_does_an_integer_1_or_2(tmp_path, version):
    path = tmp_path / "v.ndjson"
    header = json.dumps({"format": "ivg-ledger-export", "type": "header", "version": version})
    path.write_text(header + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        SR.state_root_from_export(str(path))


def test_a_version_1_file_does_not_know_markers(tmp_path):
    path = tmp_path / "v1.ndjson"
    path.write_text(
        "\n".join([V1, '{"id":"c","type":"node","unreadable":true}']) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unreadable"):
        SR.state_root_from_export(str(path))


# --------------------------------------------------------------------------- #
# the importer that reads version 1 only (scenario 8)
# --------------------------------------------------------------------------- #


def _engine():
    from iris_vector_graph.engine import IRISGraphEngine

    e = IRISGraphEngine.__new__(IRISGraphEngine)
    e.conn = MagicMock()
    e.create_node = MagicMock()
    e.create_edge = MagicMock(return_value=True)
    return e


def test_every_line_of_a_version_2_export_is_a_valid_export_line_and_a_bad_marker_is_not():
    jsonschema = pytest.importorskip("jsonschema")
    from tests.unit.test_263_ledger_export_stable import SCHEMA_PATH

    with open(SCHEMA_PATH, encoding="utf-8") as f:
        schema = json.load(f)
    validator = jsonschema.Draft202012Validator({"$ref": "#/$defs/ExportLine", "$defs": schema["$defs"]})
    for line in EXPECTED_V2:
        assert [e.message for e in validator.iter_errors(json.loads(line))] == [], line
    for bad in (
        {"type": "node", "id": "a", "unreadable": False},
        {"type": "node", "id": "a", "labels": {"unreadable": False}},
        {"type": "node", "id": "a", "labels": {"unreadable": True, "reason": "error"}},
        {"type": "header", "format": "ivg-ledger-export", "version": 3},
        {"type": "node", "id": "a", "props": {"k": {"unreadable": False}}},
        {"type": "node", "id": "a", "props": {"k": {"unreadable": True, "reason": "error"}}},
        {"type": "rel", "s": "a", "p": "R", "o": "b", "quals": {"w": {"unreadable": False}}},
    ):
        assert list(validator.iter_errors(bad)) != [], bad


def test_a_version_1_importer_refuses_a_version_2_file_before_it_writes_anything_and_says_why(tmp_path):
    path = tmp_path / "x.ndjson"
    export_ndjson(_state(), str(path))
    eng = _engine()
    with pytest.raises(ValueError) as ei:
        eng.import_graph_ndjson(str(path))
    msg = str(ei.value)
    assert "2" in msg and "unreadable" in msg and "Nothing was written" in msg
    eng.create_node.assert_not_called()
    eng.create_edge.assert_not_called()
