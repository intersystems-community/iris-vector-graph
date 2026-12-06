"""4.9.0 item 11: ``GraphSchema.ensure_ekey_trigger`` declares the row trigger that refuses an ekey other than 0
outside multigraph mode, with or without the adjacency index (tests/e2e/test_490_ekey_trigger_e2e.py runs it).

These pin what the live test cannot see cheaply: the DDL's text (the DB-API driver mis-tokenizes an apostrophe, a
``?`` or ``:1`` in an ObjectScript body), and the cases where nothing is sent.
"""

from unittest.mock import MagicMock

from iris_vector_graph.schema import GraphSchema


def _cursor(compiled=1, ekey=1, present=0):
    cur = MagicMock()
    sent = []

    def execute(sql, *args):
        sent.append(sql)
        if "CompiledMethod" in sql:
            cur.fetchone.return_value = (compiled,)
        elif "INFORMATION_SCHEMA.COLUMNS" in sql:
            cur.fetchone.return_value = (ekey,)
        elif "CompiledTrigger" in sql:
            cur.fetchone.return_value = (present,)
        else:
            cur.fetchone.return_value = None

    cur.execute.side_effect = execute
    return cur, sent


def _ddl(sent):
    return [s for s in sent if s.upper().startswith("CREATE TRIGGER")]


def test_the_trigger_is_declared_when_missing():
    cur, sent = _cursor()
    assert GraphSchema.ensure_ekey_trigger(cur) == {"ekey_trigger": "created"}
    (ddl,) = _ddl(sent)
    assert "ekey_outside_multigraph" in ddl
    assert "BEFORE INSERT,UPDATE ON Graph_KG.rdf_edges" in ddl
    assert "##class(Graph.KG.Adjacency).RowRefused(" in ddl
    assert "{ekey*N}" in ddl and "{ekey*O}" in ddl and "{graph_id*O}" in ddl
    assert "Set %ok = 0" in ddl
    for bad in ("'", "?", ":1"):
        assert bad not in ddl, f"{bad!r} in the ObjectScript body breaks the driver's DDL: {ddl}"


def test_a_declared_trigger_is_left_alone():
    cur, sent = _cursor(present=1)
    assert GraphSchema.ensure_ekey_trigger(cur) == {"ekey_trigger": "present"}
    assert not _ddl(sent)


def test_nothing_is_declared_before_the_callback_is_compiled():
    """A trigger naming a method the namespace lacks would fail every write of an ekey other than 0 with
    <METHOD DOES NOT EXIST>, a multigraph's included."""
    cur, sent = _cursor(compiled=0)
    assert "skipped" in GraphSchema.ensure_ekey_trigger(cur)
    assert not _ddl(sent)


def test_nothing_is_declared_before_the_ekey_column_exists():
    cur, sent = _cursor(ekey=0)
    assert "skipped" in GraphSchema.ensure_ekey_trigger(cur)
    assert not _ddl(sent)


def test_ensure_indexes_reports_the_trigger(monkeypatch):
    monkeypatch.setattr(GraphSchema, "ensure_adjacency_index", staticmethod(lambda cursor: {"idx_edges_adj": "present"}))
    monkeypatch.setattr(GraphSchema, "ensure_ekey_trigger", staticmethod(lambda cursor: {"ekey_trigger": "present"}))
    cur = MagicMock()
    cur.fetchone.return_value = (1,)
    cur.fetchall.return_value = []
    status = GraphSchema.ensure_indexes(cur)
    assert status.get("ekey_trigger") == "present", status
