"""Spec 266 T014: the marker triggers' DDL, their idempotent install, and the engine's typed-classes check.

The live behaviour is in tests/e2e/test_266_triggers_e2e.py and tests/e2e/test_266_marker_hygiene_e2e.py. These pin
what the live tests cannot see cheaply: the DDL text (the DB-API driver mis-tokenizes an apostrophe, a ``?`` or
``:1`` in an ObjectScript body), the rewrite for another IVG Schema, and the cases where nothing is sent.
"""

from unittest.mock import MagicMock

import pytest

from iris_vector_graph.schema import GraphSchema
from iris_vector_graph.schema_name import (
    TYPED_NOT_DEPLOYED,
    IVGSchemaError,
    SchemaCursor,
    check_first_access,
    check_typed_classes,
)

NAMES = ["ivg_typed_props_upd", "ivg_typed_props_del", "ivg_typed_edges_upd", "ivg_typed_edges_del"]


def _cursor(compiled=1, ekey=1, present=()):
    cur = MagicMock()
    sent = []

    def execute(sql, *args):
        sent.append((sql, args))
        if "CompiledMethod" in sql:
            cur.fetchone.return_value = (compiled,)
        elif "INFORMATION_SCHEMA.COLUMNS" in sql:
            cur.fetchone.return_value = (ekey,)
        elif "CompiledTrigger" in sql:
            cur.fetchall.return_value = [(cls, name) for name, cls, _ in GraphSchema.TYPED_TRIGGERS if name in present]
        else:
            cur.fetchone.return_value = None

    cur.execute.side_effect = execute
    return cur, sent


def _ddl(sent):
    return [s for s, _ in sent if s.upper().startswith("CREATE TRIGGER")]


def test_the_four_triggers_are_declared_when_missing():
    cur, sent = _cursor()
    assert GraphSchema.ensure_typed_triggers(cur) == dict.fromkeys(NAMES, "created")
    ddl = _ddl(sent)
    assert [d.split()[2] for d in ddl] == NAMES
    props_upd, props_del, edges_upd, edges_del = ddl
    assert "AFTER UPDATE ON Graph_KG.rdf_props FOR EACH ROW_AND_OBJECT" in props_upd
    assert "AFTER DELETE ON Graph_KG.rdf_props FOR EACH ROW_AND_OBJECT" in props_del
    assert "AFTER UPDATE ON Graph_KG.rdf_edges FOR EACH ROW_AND_OBJECT" in edges_upd
    assert "AFTER DELETE ON Graph_KG.rdf_edges FOR EACH ROW_AND_OBJECT" in edges_del
    assert ("##class(Graph.KG.TypedStore).AfterUpdateProp({graph_id*O},{s*O},{key*O},{graph_id*N},{s*N},{key*N},"
            "{val*N})") in props_upd
    assert "##class(Graph.KG.TypedStore).AfterDeleteProp({graph_id*O},{s*O},{key*O})" in props_del
    assert ("AfterUpdateQual({graph_id*O},{s*O},{p*O},{o_id*O},{ekey*O},{graph_id*N},{s*N},{p*N},{o_id*N},{ekey*N},"
            "{qualifiers*N})") in edges_upd
    assert "AfterDeleteQual({graph_id*O},{s*O},{p*O},{o_id*O},{ekey*O})" in edges_del
    for d in ddl:
        for bad in ("'", "?", ":1"):
            assert bad not in d, f"{bad!r} in the ObjectScript body breaks the driver's DDL: {d}"
        assert "%NOTRIGGER" not in d


def test_presence_is_asked_of_the_class_dictionary_in_one_query():
    cur, sent = _cursor(present=("ivg_typed_props_upd", "ivg_typed_edges_del"))
    status = GraphSchema.ensure_typed_triggers(cur)
    assert status == {
        "ivg_typed_props_upd": "present",
        "ivg_typed_props_del": "created",
        "ivg_typed_edges_upd": "created",
        "ivg_typed_edges_del": "present",
    }
    probes = [s for s, _ in sent if "CompiledTrigger" in s]
    assert len(probes) == 1, probes
    assert "'Graph.KG.rdfprops'" in probes[0] and "'Graph.KG.rdfedges'" in probes[0]
    assert [d.split()[2] for d in _ddl(sent)] == ["ivg_typed_props_del", "ivg_typed_edges_upd"]


def test_a_trigger_of_that_name_on_the_other_table_is_not_ours():
    cur, sent = _cursor()
    cur.fetchall.return_value = []

    def execute(sql, *args):
        sent.append((sql, args))
        if "CompiledTrigger" in sql:
            cur.fetchall.return_value = [("Graph.KG.rdfedges", "ivg_typed_props_upd")]
        else:
            cur.fetchone.return_value = (1,)

    cur.execute.side_effect = execute
    assert GraphSchema.ensure_typed_triggers(cur)["ivg_typed_props_upd"] == "created"


def test_a_fresh_install_asks_three_questions_and_sends_four_ddl():
    cur, sent = _cursor()
    GraphSchema.ensure_typed_triggers(cur)
    assert len(sent) == 3 + 4, [s for s, _ in sent]


def test_declared_triggers_are_left_alone():
    cur, sent = _cursor(present=tuple(NAMES))
    assert GraphSchema.ensure_typed_triggers(cur) == dict.fromkeys(NAMES, "present")
    assert not _ddl(sent)


@pytest.mark.parametrize("compiled, ekey", [(0, 1), (1, 0)], ids=["no-typedstore", "no-ekey"])
def test_nothing_is_declared_before_typedstore_and_ekey_exist(compiled, ekey):
    """A trigger naming a method the namespace lacks would fail every UPDATE and DELETE of the table."""
    cur, sent = _cursor(compiled=compiled, ekey=ekey)
    assert "skipped" in GraphSchema.ensure_typed_triggers(cur)
    assert not _ddl(sent)


def test_another_ivg_schema_gets_its_own_tables_and_class_names():
    cur, sent = _cursor()
    GraphSchema.ensure_typed_triggers(SchemaCursor(cur, "RAG"))
    executed = [c.args[0] for c in cur.execute.call_args_list]
    ddl = [s for s in executed if s.startswith("CREATE TRIGGER")]
    assert all(" ON RAG.rdf_" in d for d in ddl), ddl
    assert all("##class(Graph.KG.TypedStore)" in d for d in ddl), ddl  # a code class stays where it is
    probes = [s for s in executed if "CompiledTrigger" in s]
    assert all("'RAG.rdf" in p for p in probes), probes


def test_declared_triggers_under_another_ivg_schema_are_found():
    """The dictionary answers the rewritten class names (RAG.rdfprops); presence is by table, so nothing is redeclared."""
    cur, sent = _cursor()

    def execute(sql, *args):
        sent.append((sql, args))
        if "CompiledTrigger" in sql:
            cur.fetchall.return_value = [("RAG." + cls.rsplit(".", 1)[-1], name)
                                         for name, cls, _ in GraphSchema.TYPED_TRIGGERS]
        else:
            cur.fetchone.return_value = (1,)

    cur.execute.side_effect = execute
    assert GraphSchema.ensure_typed_triggers(SchemaCursor(cur, "RAG")) == dict.fromkeys(NAMES, "present")
    assert not _ddl(sent)


def test_all_four_declared_is_what_turns_typed_storage_on():
    assert GraphSchema.typed_triggers_declared(dict.fromkeys(NAMES, "present"))
    assert GraphSchema.typed_triggers_declared({**dict.fromkeys(NAMES, "created"), "ivg_typed_props_upd": "present"})
    assert not GraphSchema.typed_triggers_declared({"skipped": "Graph.KG.TypedStore not compiled"})
    assert not GraphSchema.typed_triggers_declared({n: "created" for n in NAMES[:3]})


# --------------------------------------------------------------------------- the engine's check at connect


class _Native:
    def __init__(self, nodes):
        self.nodes = nodes
        self.gets = []

    def get(self, gname, *subs):
        self.gets.append((gname,) + subs)
        return self.nodes.get((gname,) + subs)

    def isDefined(self, gname, *subs):
        return 0

    def classMethodValue(self, cls, method, *args):
        return "IVGTEST"


def test_a_namespace_without_typed_storage_passes_with_one_read():
    nat = _Native({})
    check_typed_classes(nat)
    assert nat.gets == [("^IVG.Typed", "on")]


def test_typed_storage_with_its_own_classes_passes():
    nat = _Native({("^IVG.Typed", "on"): 1, ("^IVG.Typed", "fingerprint"): "abc", ("^IVG.Deploy", "fingerprint"): "abc"})
    check_typed_classes(nat)


def test_typed_storage_under_another_releases_classes_refuses_before_any_read():
    nat = _Native({("^IVG.Typed", "on"): 1, ("^IVG.Typed", "fingerprint"): "abc", ("^IVG.Deploy", "fingerprint"): "480"})
    with pytest.raises(IVGSchemaError) as ei:
        check_typed_classes(nat)
    text = str(ei.value)
    assert text.startswith(TYPED_NOT_DEPLOYED), text
    assert "IVGTEST" in text and "writes" in text


def test_the_first_access_check_asks_it_once_the_record_matches():
    nat = _Native({
        ("^IVG.Deploy", "schema"): "RAG",
        ("^IVG.Typed", "on"): "1", ("^IVG.Typed", "fingerprint"): "abc", ("^IVG.Deploy", "fingerprint"): "480",
    })
    with pytest.raises(IVGSchemaError, match="ivg_typed_classes_not_deployed"):
        check_first_access(nat, "RAG")
