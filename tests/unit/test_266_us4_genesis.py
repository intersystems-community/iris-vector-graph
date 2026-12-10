"""Spec 266 T055b: a typed genesis, a typed adoption and the import of ledger export version 3 (no IRIS required).

``ledger.enable()`` on a namespace with typed storage on goes to ``Graph.KG.TypedLedger.Enable``, whose genesis
(``Graph.KG.TypedLedgerGenesis.Capture``) records each value with its kind; ``Graph.KG.Ledger.Enable`` and
``Graph.KG.LedgerGenesis`` keep their 4.8.0 bodies (FR-026) for an untyped namespace. An adoption there goes to
``Graph.KG.TypedLedger.CommitAdoption``, whose ``TypedLedgerGenesis.Adopt`` reads each adopted value's kind from the
store; each item names the kind the ledger held before (``prior_type``). verify() compares a typed float record with
the stored float by value, as both drivers spell a ``$DOUBLE`` differently. ``import_graph_ndjson`` reads version 3:
each ``{"type", "value"}`` is written as the value of its kind. The live cases are
tests/e2e/test_266_us4_genesis_e2e.py.
"""

from __future__ import annotations

import json
import math
import re
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.ledger import replay as R
from iris_vector_graph.ledger.client import LEDGER_CLASS, TYPED_LEDGER_CLASS, GraphLedger
from iris_vector_graph.ledger.record_types import TypedText

OK = json.dumps({"ok": True, "revision": {"seq": 1, "revision_id": "r1"}, "replayed": False, "stmt_ids": {},
                 "adoption_needed": False})


class _Native:
    def __init__(self, typed_on: str):
        self.typed_on = typed_on
        self.calls = []

    def get(self, name, *subs):
        assert (name, subs) == ("^IVG.Typed", ("on",)), (name, subs)
        return self.typed_on

    def classMethodValue(self, cls, method, *args):
        self.calls.append((cls, method, args))
        return OK


def _ledger(typed_on: str):
    eng = MagicMock()
    eng._schema_prefix = "Graph_KG"
    eng.conn = MagicMock()
    native = _Native(typed_on)
    eng._iris_obj.return_value = native
    return GraphLedger(eng), native


@pytest.mark.parametrize("typed_on, cls", [("1", TYPED_LEDGER_CLASS), ("", LEDGER_CLASS), ("0", LEDGER_CLASS)])
def test_enable_goes_to_the_typed_ledger_on_a_typed_namespace(monkeypatch, typed_on, cls):
    from iris_vector_graph import _write_txn

    monkeypatch.setattr(_write_txn, "caller_transaction_level", lambda conn: 0)
    gl, native = _ledger(typed_on)
    gl.enable()
    ((got_cls, method, args),) = native.calls
    assert (got_cls, method, args) == (cls, "Enable", (0, 50_000, 250_000, "Graph_KG"))


# ------------------------------------------------------------------------------------------------------- adoption


def test_adoption_items_name_the_kind_the_ledger_held_before():
    entries = [
        R.DiffEntry("node", "n1", "prop:k", TypedText("2", "string"), "3"),
        R.DiffEntry("node", "n1", "prop:j", "2", "3"),
        R.DiffEntry("node", "n1", "prop:new", None, "x"),
        R.DiffEntry("node", "n1", "prop:gone", TypedText("1.5", "float"), None),
    ]
    items = {i["attr"]: i for i in R._adoption_items(entries, R.GraphState())}
    assert items["k"]["prior_type"] == "string"
    assert items["gone"]["prior_type"] == "float"
    # an untyped (version 1) prior and an absent one carry no kind: the item is 4.8.0's
    assert "prior_type" not in items["j"] and "prior_type" not in items["new"]
    assert all(type(i["prior"]) in (str, type(None)) for i in items.values()), "the payload holds plain text"


# ------------------------------------------------------------------------------------------- verify's comparison


def _state(props):
    st = R.GraphState()
    st.nodes["n"] = R.NodeState()
    st.nodes["n"].props.update(props)
    return st


@pytest.mark.parametrize("ledger_text, table_text", [
    ("0.5", "0.5"), ("0.5", ".5"), ("0.95", ".94999999999999995559"), ("-0.5", "-.5"), ("1e+300", "1E300"),
    ("nan", "NAN"), ("inf", "INF"), ("-inf", "-INF"), ("100.0", "100"),
])
def test_a_typed_float_record_equals_the_stored_float_by_value(ledger_text, table_text):
    entries, _ = R.compare(_state({"k": TypedText(ledger_text, "float")}), _state({"k": table_text}))
    assert entries == []


def test_a_typed_nul_string_equals_what_sql_answers_for_it():
    """IRIS stores the string NUL as $Char(0), its own '', which SQL answers as the empty string."""
    entries, _ = R.compare(_state({"k": TypedText("\x00", "string")}), _state({"k": ""}))
    assert entries == []


@pytest.mark.parametrize("ledger, table_text", [
    (TypedText("\x00", "string"), "x"),
    ("\x00", ""),
    (TypedText("0.5", "float"), "0.6"),
    (TypedText("0.5", "float"), "half"),
    (TypedText("-0.0", "float"), "0"),
    (TypedText("0.5", "string"), ".5"),
    ("0.5", ".5"),
], ids=["a typed nul and other text", "an untyped nul", "another float", "not a number", "negative zero", "a typed string", "untyped (4.8.0's text comparison)"])
def test_anything_else_still_differs(ledger, table_text):
    entries, _ = R.compare(_state({"k": ledger}), _state({"k": table_text}))
    assert [(e.attr, str(e.before), e.after) for e in entries] == [("prop:k", str(ledger), table_text)]


# ----------------------------------------------------------------------------------------- the ObjectScript side


def _sources():
    from iris_vector_graph._engine.class_deploy import packaged_class_dir, read_class_sources

    return read_class_sources(packaged_class_dir())


def _method(src: str, name: str) -> str:
    m = re.search(rf"^ClassMethod {name}\(.*?\n\{{\n(.*?)\n\}}\n", src, re.M | re.S)
    assert m, name
    return m.group(1)


def test_the_typed_genesis_is_a_new_class_beside_4_8_0s():
    src = _sources()["Graph.KG.TypedLedgerGenesis"]
    assert "Class Graph.KG.TypedLedgerGenesis Extends Graph.KG.LedgerGenesis" in src
    assert "Language = python" not in src and "[ Language" not in src
    capture, adopt = _method(src, "Capture"), _method(src, "Adopt")
    assert "TypedLedgerApply).NodeValue(" in capture and "TypedLedgerApply).LeafValue(" in capture
    assert "TypedLedgerApply).TypeFlags(" in capture and "TypedLedgerApply).TypeFlags(" in adopt
    # the adopted value is read from the store with its marker, the prior's kind is the item's or 4.8.0's reading
    assert all(f"..{m}(" in adopt for m in ("LiveProp", "LiveLeaf", "Reading")) and '"prior_type"' in adopt
    assert "TypedLedgerApply).NodeValue(" in _method(src, "LiveProp")
    assert "TypedLedgerApply).LeafValue(" in _method(src, "LiveLeaf")


def test_typed_ledger_enable_writes_the_typed_genesis_and_its_adoption_the_typed_adopt():
    src = _sources()["Graph.KG.TypedLedger"]
    enable, commit = _method(src, "Enable"), _method(src, "CommitInTxn")
    assert "##class(Graph.KG.TypedLedgerGenesis).Capture(" in enable
    assert "LedgerGenesis).Capture(" not in enable.replace("TypedLedgerGenesis).Capture(", "")
    assert "##class(Graph.KG.TypedLedgerGenesis).Adopt(" in commit
    assert "##class(Graph.KG.LedgerGenesis)" not in commit


def _object_script_sql(literal_args: str) -> str:
    parts = []
    for piece in re.split(r"\s_\s", literal_args.strip()):
        piece = piece.strip()
        parts.append("{schema}" if piece == "pSchema" else piece[1:-1].replace('""', '"'))
    return "".join(parts)


def test_the_typed_genesis_reads_the_rows_verify_reads_and_each_relationship_rows_ekey():
    """No ORDER BY (4.7.3: an index read misses a %NOINDEX row); the select verify sends, and an edge row's ekey, which
    keys its marker (Graph.KG.TypedStore.GetQual)."""
    capture = _method(_sources()["Graph.KG.TypedLedgerGenesis"], "Capture")
    selects = {}
    for arg in re.findall(r"\.\.Scan\((.*?),\s*\$ListBuild\(", capture):
        sql = _object_script_sql(arg).format(schema="Graph_KG")
        selects[re.search(r"FROM Graph_KG\.(\w+)", sql).group(1)] = sql
    verify = R.canonical_selects("Graph_KG")
    assert sorted(selects) == sorted(verify)
    for table, sql in selects.items():
        assert "ORDER BY" not in sql.upper()
        want = verify[table].replace(" FROM", ", ekey FROM") if table == "rdf_edges" else verify[table]
        assert sql == want, table


# ------------------------------------------------------------------------------------- import of export version 3


def _engine():
    from iris_vector_graph.engine import IRISGraphEngine

    e = IRISGraphEngine.__new__(IRISGraphEngine)
    e.conn = MagicMock()
    e.create_node = MagicMock()
    e.create_edge = MagicMock(return_value=True)
    e._create_edge = e.create_edge  # the import's write of a NaN the export wrote (R9: create_edge refuses one)
    return e


HEADER3 = '{"format":"ivg-ledger-export","type":"header","version":3}'


def _write(tmp_path, lines):
    path = tmp_path / "in.ndjson"
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return str(path)


def _t(kind, text):
    return {"type": kind, "value": text}


TYPED = {
    "s2": (_t("string", "2"), "2"),
    "st": (_t("string", "true"), "true"),
    "i": (_t("integer", "30"), 30),
    "f": (_t("float", "0.5"), 0.5),
    "nz": (_t("float", "-0.0"), -0.0),
    "big": (_t("float", "1e+300"), 1e300),
    "inf": (_t("float", "inf"), math.inf),
    "b": (_t("boolean", "false"), False),
    "l": (_t("list", '[1,"a"]'), [1, "a"]),
    "m": (_t("map", '{"a":1}'), {"a": 1}),
    "plain": ("Ada", "Ada"),
}


def _same(got, want):
    if isinstance(want, float):
        return type(got) is float and got == want and math.copysign(1, got) == math.copysign(1, want)
    return type(got) is type(want) and got == want


def test_version_3_is_read():
    from iris_vector_graph._engine.snapshot import LEDGER_EXPORT_VERSIONS

    assert LEDGER_EXPORT_VERSIONS == (1, 3)


def test_a_version_3_file_writes_each_typed_value_as_its_kind(tmp_path):
    props = {k: wire for k, (wire, _) in TYPED.items()}
    lines = [HEADER3,
             json.dumps({"id": "a", "labels": ["L"], "props": props, "type": "node"}),
             json.dumps({"id": "b", "labels": [], "props": {}, "type": "node"}),
             json.dumps({"graph": None, "o": "b", "p": "R", "quals": props, "s": "a", "type": "rel"})]
    eng = _engine()
    assert eng.import_graph_ndjson(_write(tmp_path, lines)) == {"nodes": 2, "edges": 1, "temporal_edges": 0,
                                                                "skipped": 0}
    got_props = eng.create_node.call_args_list[0].kwargs["properties"]
    got_quals = eng.create_edge.call_args_list[0].kwargs["qualifiers"]
    for k, (_, want) in TYPED.items():
        assert _same(got_props[k], want), (k, got_props[k])
        assert _same(got_quals[k], want), (k, got_quals[k])


def test_a_version_3_nan_is_a_float_nan(tmp_path):
    lines = [HEADER3, json.dumps({"id": "a", "labels": [], "props": {"n": _t("float", "nan")}, "type": "node"})]
    eng = _engine()
    eng.import_graph_ndjson(_write(tmp_path, lines))
    got = eng.create_node.call_args.kwargs["properties"]["n"]
    assert type(got) is float and math.isnan(got)


@pytest.mark.parametrize("line", [
    {"id": "a", "labels": [], "props": {"k": {"unreadable": True}}, "type": "node"},
    {"id": "a", "labels": {"unreadable": True}, "props": {}, "type": "node"},
    {"id": "a", "type": "node", "unreadable": True},
    {"graph": None, "o": "b", "p": "R", "quals": {"x": {"unreadable": True}}, "s": "a", "type": "rel"},
    {"graph": None, "o": "b", "p": "R", "s": "a", "type": "rel", "unreadable": True},
], ids=["prop", "labels", "node", "qual", "rel"])
def test_a_version_3_file_that_marks_an_unreadable_item_is_refused_before_anything_is_written(tmp_path, line):
    lines = [HEADER3, json.dumps({"id": "z", "labels": [], "props": {}, "type": "node"}), json.dumps(line)]
    eng = _engine()
    with pytest.raises(ValueError, match="line 3.*unreadable"):
        eng.import_graph_ndjson(_write(tmp_path, lines))
    eng.create_node.assert_not_called()
    eng.create_edge.assert_not_called()


@pytest.mark.parametrize("value", [
    _t("integer", "x"), _t("color", "red"), _t("float", "half"), _t("boolean", "yes"), _t("list", "{}"),
    {"type": "string"}, {"type": "string", "value": 2}, {"value": "2"}, 7, None,
], ids=["bad integer", "no such kind", "bad float", "bad boolean", "map as list", "no value", "value not text",
        "no type", "a number", "null"])
def test_a_version_3_value_that_is_no_typed_value_is_refused_before_anything_is_written(tmp_path, value):
    lines = [HEADER3, json.dumps({"id": "z", "labels": [], "props": {}, "type": "node"}),
             json.dumps({"id": "a", "labels": [], "props": {"k": value}, "type": "node"})]
    eng = _engine()
    with pytest.raises(ValueError, match="line 3"):
        eng.import_graph_ndjson(_write(tmp_path, lines))
    eng.create_node.assert_not_called()


def test_a_version_1_file_keeps_its_values_as_they_are(tmp_path):
    """Version 1 writes text only: a value is passed on as it is, whatever it looks like (4.8.0's importer)."""
    lines = ['{"format":"ivg-ledger-export","type":"header","version":1}',
             json.dumps({"id": "a", "labels": [], "props": {"k": "2", "m": {"type": "integer", "value": "3"}},
                         "type": "node"})]
    eng = _engine()
    eng.import_graph_ndjson(_write(tmp_path, lines))
    assert eng.create_node.call_args.kwargs["properties"] == {"k": "2", "m": {"type": "integer", "value": "3"}}
