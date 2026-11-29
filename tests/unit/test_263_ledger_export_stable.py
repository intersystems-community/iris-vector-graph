"""Spec 263: the ledger's NDJSON export is byte-stable, and the importer reads its header (no IRIS required).

The expected bytes below are written by hand from the spec (FR-002 to FR-005), not copied from the exporter:
sorted keys, compact separators, raw non-ASCII, a header first, no ``stmt_id``, ``\\n`` line ends.
"""

from __future__ import annotations

import builtins
import json
import logging
import os
from unittest.mock import MagicMock

import jsonschema  # in the dev extra
import pytest

from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.export import export_ndjson

# FR-002 names the header's content; FR-005 puts its keys in sorted order like every other line.
HEADER = '{"format":"ivg-ledger-export","type":"header","version":1}'

# One graph, written by hand as the file it exports to. Node "a" holds a non-ASCII value, an empty string and a
# value with a newline (JSON writes that one as the two characters backslash, n). The relationships are in
# (s, p, o, graph, canonical quals) order: the default graph before "g1", and two statements that share a tuple
# ordered by their qualifiers.
EXPECTED_LINES = [
    HEADER,
    '{"id":"a","labels":["L1","L2"],"props":{"empty":"","name":"é","note":"line1\\nline2"},"type":"node"}',
    '{"id":"b","labels":[],"props":{},"type":"node"}',
    '{"id":"c","labels":[],"props":{},"type":"node"}',
    '{"graph":null,"o":"b","p":"P","quals":{},"s":"a","type":"rel"}',
    '{"graph":null,"o":"b","p":"R","quals":{"w":"1"},"s":"a","type":"rel"}',
    '{"graph":null,"o":"b","p":"R","quals":{"w":"2"},"s":"a","type":"rel"}',
    '{"graph":"g1","o":"b","p":"R","quals":{},"s":"a","type":"rel"}',
    '{"graph":null,"o":"c","p":"R","quals":{},"s":"a","type":"rel"}',
]
EXPECTED_BYTES = ("\n".join(EXPECTED_LINES) + "\n").encode("utf-8")

NOTE = "line1\nline2"

# (s, p, o, graph, quals): the statements of the graph above
RELS = [
    ("a", "R", "b", None, {"w": "2"}),
    ("a", "R", "b", None, {"w": "1"}),
    ("a", "R", "b", "g1", {}),
    ("a", "R", "c", None, {}),
    ("a", "P", "b", None, {}),
]


def _row(seq, ordinal, op, kind, eid, attr="", prior=None, new=None):
    return (
        seq,
        ordinal,
        op,
        kind,
        eid,
        attr,
        "" if prior is None else prior,
        1 if prior is None else 0,
        "" if new is None else new,
        1 if new is None else 0,
        "",
        "",
    )


def _tuple_json(s, p, o, g):
    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"))


def build(*, node_ops_first=True, rel_ids=None, reverse_rels=False, detours=False):
    """The graph above, reconstructed from ledger records written in the order and with the statement ids asked.

    ``rel_ids``: the statement id of each entry of RELS. ``detours``: values written then overwritten, a node
    and a statement created then deleted, so the counters and the history differ from the plain build."""
    rel_ids = rel_ids or [str(i + 1) for i in range(len(RELS))]
    ops = []  # (op, kind, eid, attr, prior, new)

    def node_ops():
        if detours:
            ops.append(("create_node", "node", "tmp", "", None, ""))
        ops.append(("create_node", "node", "a", "", None, ""))
        if detours:
            ops.append(("set_prop", "node", "a", "name", None, "first"))
        ops.append(("add_label", "node", "a", "L2", None, ""))
        ops.append(("add_label", "node", "a", "L1", None, ""))
        ops.append(("set_prop", "node", "a", "note", None, NOTE))
        ops.append(("set_prop", "node", "a", "empty", None, ""))
        ops.append(("set_prop", "node", "a", "name", "first" if detours else None, "é"))
        ops.append(("create_node", "node", "c", "", None, ""))
        ops.append(("create_node", "node", "b", "", None, ""))
        if detours:
            ops.append(("delete_node", "node", "tmp", "", "{}", None))

    def rel_ops():
        if detours:
            ops.append(("create_rel", "rel", "900", "", None, _tuple_json("x", "R", "y", None)))
            ops.append(("delete_rel", "rel", "900", "", "{}", None))
        entries = list(zip(rel_ids, RELS))
        if reverse_rels:
            entries.reverse()
        for sid, (s, p, o, g, quals) in entries:
            ops.append(("create_rel", "rel", sid, "", None, _tuple_json(s, p, o, g)))
            for k, v in sorted(quals.items(), reverse=reverse_rels):
                ops.append(("set_qual", "rel", sid, k, None, v))

    if node_ops_first:
        node_ops()
        rel_ops()
    else:
        rel_ops()
        node_ops()
    recs = [R.MutationRecord.from_row(_row(i + 1, 1, *op)) for i, op in enumerate(ops)]
    return R.reconstruct(recs, bound=None)


def export_bytes(state, tmp_path, name="out.ndjson"):
    path = tmp_path / name
    summary = export_ndjson(state, str(path))
    return path.read_bytes(), summary


class TestExportBytes:
    def test_the_graph_exports_to_the_file_written_by_hand(self, tmp_path):
        got, summary = export_bytes(build(), tmp_path)
        assert got == EXPECTED_BYTES
        assert (summary.nodes, summary.rels) == (3, 5)  # the header is not counted (FR-009)

    def test_header_is_the_first_line_and_holds_nothing_else(self, tmp_path):
        got, _ = export_bytes(build(), tmp_path)
        assert got.split(b"\n")[0] == HEADER.encode()

    def test_no_line_carries_stmt_id(self, tmp_path):
        got, _ = export_bytes(build(rel_ids=["7001", "7002", "7003", "7004", "7005"]), tmp_path)
        assert b"stmt_id" not in got
        assert b"7001" not in got

    def test_different_statement_ids_and_orders_write_the_same_bytes(self, tmp_path):
        builds = {
            "rels in order, small ids": build(),
            "rels reversed, large ids": build(
                reverse_rels=True, rel_ids=["50", "40", "30", "20", "10"], node_ops_first=False
            ),
            "detours, shuffled ids": build(detours=True, rel_ids=["5", "9", "2", "7", "3"]),
        }
        for name, state in builds.items():
            got, _ = export_bytes(state, tmp_path, name.replace(" ", "_").replace(",", "") + ".ndjson")
            assert got == EXPECTED_BYTES, name

    def test_same_tuple_statements_order_by_their_qualifiers_whatever_their_ids(self, tmp_path):
        # statement 1 has w=2 and statement 2 has w=1 in the first build; the ids swap in the second
        first = build(rel_ids=["1", "2", "3", "4", "5"])
        second = build(rel_ids=["2", "1", "3", "4", "5"])
        a, _ = export_bytes(first, tmp_path, "a.ndjson")
        b, _ = export_bytes(second, tmp_path, "b.ndjson")
        assert a == b
        quals = [json.loads(line)["quals"] for line in a.decode().splitlines()[1:] if '"type":"rel"' in line]
        assert [q for q in quals if q][:2] == [{"w": "1"}, {"w": "2"}]

    def test_default_graph_sorts_before_a_named_graph_for_one_tuple(self, tmp_path):
        state = R.GraphState()
        state.statements["9"] = R.StmtState("a", "R", "b", "g1", {})
        state.statements["1"] = R.StmtState("a", "R", "b", None, {})
        got, _ = export_bytes(state, tmp_path)
        assert got == (
            HEADER + "\n"
            '{"graph":null,"o":"b","p":"R","quals":{},"s":"a","type":"rel"}\n'
            '{"graph":"g1","o":"b","p":"R","quals":{},"s":"a","type":"rel"}\n'
        ).encode()

    def test_order_is_by_code_point_not_utf16_or_collation(self, tmp_path):
        # U+FF5E is below U+1F600 by code point, and above it in UTF-16 (the emoji is a surrogate pair, D83D)
        state = R.GraphState()
        for nid in ["\U0001f600", "～", "é", "b", "B", "a"]:
            state.nodes[nid] = R.NodeState()
        got, _ = export_bytes(state, tmp_path)
        ids = [json.loads(line)["id"] for line in got.decode().splitlines()[1:]]
        assert ids == ["B", "a", "b", "é", "～", "\U0001f600"]

    def test_empty_graph_is_the_header_only(self, tmp_path):
        got, summary = export_bytes(R.GraphState(), tmp_path)
        assert got == (HEADER + "\n").encode()
        assert (summary.nodes, summary.rels) == (0, 0)


class TestExportEncoding:
    def test_lines_end_in_lf_only_and_there_is_no_bom(self, tmp_path):
        got, _ = export_bytes(build(), tmp_path)
        assert b"\r" not in got
        assert not got.startswith(b"\xef\xbb\xbf")
        assert got.endswith(b"\n")
        assert got.count(b"\n") == len(EXPECTED_LINES)  # the newline inside a value is escaped, not written

    def test_non_ascii_is_written_as_utf8_not_escaped(self, tmp_path):
        got, _ = export_bytes(build(), tmp_path)
        assert "é".encode("utf-8") in got
        assert b"\\u00e9" not in got

    def test_file_is_opened_as_utf8_with_lf_newlines_whatever_the_platform(self, tmp_path, monkeypatch):
        # on Windows an open() without newline="\n" writes \r\n: pin the arguments, since this host cannot show it
        real_open, calls = builtins.open, []

        def spy(file, *args, **kwargs):
            calls.append((str(file), args, kwargs))
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", spy)
        target = tmp_path / "spy.ndjson"
        export_ndjson(build(), str(target))
        mine = [c for c in calls if c[0] == str(target)]
        assert len(mine) == 1
        _, args, kwargs = mine[0]
        mode = args[0] if args else kwargs.get("mode", "r")
        assert mode == "w"
        assert kwargs.get("encoding") == "utf-8"
        assert kwargs.get("newline") == "\n"

    def test_every_value_survives_a_json_read_back(self, tmp_path):
        got, _ = export_bytes(build(), tmp_path)
        node_a = json.loads(got.decode("utf-8").splitlines()[1])
        assert node_a["props"] == {"empty": "", "name": "é", "note": NOTE}


SCHEMA_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "specs", "213-graph-revision-ledger", "contracts", "changeset.schema.json"
)


class TestExportLineContract:
    """The ExportLine contract (specs/213-graph-revision-ledger/contracts/changeset.schema.json) says what the file holds."""

    @staticmethod
    def _validator():
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            schema = json.load(f)
        return jsonschema.Draft202012Validator({"$ref": "#/$defs/ExportLine", "$defs": schema["$defs"]})

    def test_every_line_of_an_export_is_a_valid_export_line(self):
        validator = self._validator()
        for line in EXPECTED_LINES:
            errors = [e.message for e in validator.iter_errors(json.loads(line))]
            assert errors == [], (line, errors)

    def test_a_relationship_line_needs_no_stmt_id(self):
        rel = {"type": "rel", "s": "a", "p": "R", "o": "b", "graph": None, "quals": {}}
        assert list(self._validator().iter_errors(rel)) == []

    @pytest.mark.parametrize(
        "header",
        [
            {"type": "header", "format": "ivg-ledger-export", "version": 3},
            {"type": "header", "format": "other", "version": 1},
            {"type": "header", "format": "ivg-ledger-export"},
            {"type": "header", "format": "ivg-ledger-export", "version": 1, "exported_at": "2026-11-26T00:00:00Z"},
        ],
        ids=["version 3", "other format", "no version", "a time"],
    )
    def test_a_header_that_is_not_version_1_of_this_format_or_holds_more_is_not_valid(self, header):
        assert list(self._validator().iter_errors(header)) != []


# --------------------------------------------------------------------------- #
# the importer
# --------------------------------------------------------------------------- #


def _engine():
    from iris_vector_graph.engine import IRISGraphEngine

    e = IRISGraphEngine.__new__(IRISGraphEngine)
    e.conn = MagicMock()
    e.create_node = MagicMock()
    e.create_edge = MagicMock(return_value=True)
    return e


def _write(tmp_path, lines, name="in.ndjson"):
    path = tmp_path / name
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return str(path)


class TestImporterHeader:
    def test_reads_the_header_without_a_warning_and_counts_it_nowhere(self, tmp_path, caplog):
        eng = _engine()
        with caplog.at_level(logging.WARNING):
            result = eng.import_graph_ndjson(_write(tmp_path, EXPECTED_LINES))
        assert result == {"nodes": 3, "edges": 5, "temporal_edges": 0, "skipped": 0}
        assert [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING] == []

    def test_an_exported_file_imports_the_nodes_and_statements_it_holds(self, tmp_path):
        eng = _engine()
        eng.import_graph_ndjson(_write(tmp_path, EXPECTED_LINES))
        created = {c.args[0]: c.kwargs for c in eng.create_node.call_args_list}
        assert created["a"] == {"labels": ["L1", "L2"], "properties": {"empty": "", "name": "é", "note": NOTE}, "graph": None}
        edges = [(c.args[:3], c.kwargs) for c in eng.create_edge.call_args_list]
        assert (("a", "R", "b"), {"qualifiers": None, "graph": "g1"}) in edges
        assert (("a", "R", "b"), {"qualifiers": {"w": "1"}, "graph": None}) in edges
        assert (("a", "R", "c"), {}) in edges

    @pytest.mark.parametrize(
        "version",
        [2, 0, 1.5, "1", None, True, [1]],
        ids=["2", "0", "1.5", "str 1", "null", "true", "list"],
    )
    def test_an_unknown_version_is_refused_before_anything_is_written(self, tmp_path, version):
        eng = _engine()
        header = json.dumps({"format": "ivg-ledger-export", "type": "header", "version": version})
        path = _write(tmp_path, [header] + EXPECTED_LINES[1:])
        with pytest.raises(ValueError) as ei:
            eng.import_graph_ndjson(path)
        assert repr(version) in str(ei.value)
        eng.create_node.assert_not_called()
        eng.create_edge.assert_not_called()

    def test_a_header_with_no_version_is_refused_and_says_so(self, tmp_path):
        eng = _engine()
        path = _write(tmp_path, ['{"format":"ivg-ledger-export","type":"header"}'] + EXPECTED_LINES[1:])
        with pytest.raises(ValueError, match="version"):
            eng.import_graph_ndjson(path)
        eng.create_node.assert_not_called()

    @pytest.mark.parametrize(
        "header",
        ['{"format":"other-export","type":"header","version":1}', '{"type":"header","version":1}'],
        ids=["another format", "no format"],
    )
    def test_a_header_of_another_format_is_refused_and_names_it(self, tmp_path, header):
        eng = _engine()
        path = _write(tmp_path, [header] + EXPECTED_LINES[1:])
        with pytest.raises(ValueError, match="ivg-ledger-export"):
            eng.import_graph_ndjson(path)
        eng.create_node.assert_not_called()
        eng.create_edge.assert_not_called()

    def test_a_file_from_4_7_1_with_no_header_and_stmt_id_still_imports(self, tmp_path):
        eng = _engine()
        old = [
            '{"id":"pump-7","labels":["Equipment"],"props":{"status":"ok"},"type":"node"}',
            '{"id":"tank-2","labels":[],"props":{},"type":"node"}',
            '{"graph":null,"o":"tank-2","p":"FEEDS","quals":{"weight":"1.0"},"s":"pump-7","stmt_id":"42","type":"rel"}',
            '{"graph":"g1","o":"tank-2","p":"FEEDS","quals":{},"s":"pump-7","stmt_id":"43","type":"rel"}',
        ]
        result = eng.import_graph_ndjson(_write(tmp_path, old))
        assert result == {"nodes": 2, "edges": 2, "temporal_edges": 0, "skipped": 0}
        edges = [(c.args[:3], c.kwargs) for c in eng.create_edge.call_args_list]
        assert edges == [
            (("pump-7", "FEEDS", "tank-2"), {"qualifiers": {"weight": "1.0"}, "graph": None}),
            (("pump-7", "FEEDS", "tank-2"), {"qualifiers": None, "graph": "g1"}),
        ]

    def test_a_file_with_the_legacy_kind_lines_and_no_header_still_imports(self, tmp_path):
        eng = _engine()
        lines = [
            '{"kind":"node","id":"x","labels":["L"],"properties":{"k":"v"}}',
            '{"kind":"edge","source":"x","predicate":"R","target":"x"}',
        ]
        assert eng.import_graph_ndjson(_write(tmp_path, lines))["edges"] == 1

    def test_a_header_after_the_first_line_is_not_a_header_and_is_skipped_with_a_warning(self, tmp_path, caplog):
        eng = _engine()
        with caplog.at_level(logging.WARNING):
            result = eng.import_graph_ndjson(_write(tmp_path, EXPECTED_LINES[1:3] + [HEADER]))
        assert result["nodes"] == 2 and result["skipped"] == 1
        assert any("line 3" in r.getMessage() for r in caplog.records)

    def test_the_file_is_read_as_utf8(self, tmp_path, monkeypatch):
        # a platform whose default encoding is not UTF-8 would misread the é the exporter writes raw
        real_open, calls = builtins.open, []

        def spy(file, *args, **kwargs):
            calls.append((str(file), kwargs))
            return real_open(file, *args, **kwargs)

        path = _write(tmp_path, EXPECTED_LINES)
        monkeypatch.setattr(builtins, "open", spy)
        _engine().import_graph_ndjson(path)
        mine = [kw for f, kw in calls if f == path]
        assert mine and mine[0].get("encoding") == "utf-8"
