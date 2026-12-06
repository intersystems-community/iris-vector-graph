"""4.9.0 item 5: the iFind index on property values (``idx_props_val_ifind``) is built only when setup is asked for it.

No IVG query reads the index; only a caller's own ``%FIND search_index(idx_props_val_ifind, ...)`` does. It files every
``rdf_props`` row, about 60 of the 75 us the endpoint ``id`` row adds an edge to ``BulkIngestEdgesSQL`` (4.8.0 measured
6,200-7,700 e/s with it and 10,300 without). So:

- ``initialize_schema(property_text_index=True)`` builds it; without the option setup sends no DDL that names it, the
  base script and ``get_indexes_sql`` included, so a new namespace has none and a namespace that dropped it keeps it
  dropped;
- a namespace that has it keeps it: setup never drops it;
- ``status()`` says which (``indexes.property_text_index``: True, False, or None when the catalog could not be read).

The live behaviour (a new namespace, the option and a ``%FIND`` answer, an upgraded namespace, DROP then two setups) is
tests/e2e/test_490_property_text_index_e2e.py.
"""

from __future__ import annotations

import inspect
from unittest.mock import patch

import pytest

from iris_vector_graph.schema import GraphSchema
from iris_vector_graph.status import EngineStatus, IndexInventory
from tests.unit import test_472_skipped_indexes as _t472
from tests.unit.test_472_skipped_indexes import _Cursor, _run_setup, _Setup

migrations = _t472.migrations  # the fixture: the migrations ensure_indexes runs after its loop, answered

PROPS = "idx_props_val_ifind"


def _names_it(sql: str) -> bool:
    return PROPS in sql.lower()


# ---------------------------------------------------------------------------
# ensure_indexes
# ---------------------------------------------------------------------------


def test_ensure_indexes_sends_nothing_naming_the_index_by_default(migrations):
    cursor = _Cursor()
    status = GraphSchema.ensure_indexes(cursor)
    assert [sql for sql in cursor.sql if _names_it(sql)] == []
    assert PROPS not in status


def test_ensure_indexes_records_no_skip_for_an_index_it_was_not_asked_for(migrations):
    skipped: list = []
    GraphSchema.ensure_indexes(_Cursor(refuse=[PROPS]), skipped=skipped)
    assert skipped == []


def test_asked_for_it_ensure_indexes_creates_it_as_an_ifind_index(migrations):
    cursor = _Cursor()
    status = GraphSchema.ensure_indexes(cursor, property_text_index=True)
    sent = [sql for sql in cursor.sql if _names_it(sql)]
    assert sent == [GraphSchema.PROPERTY_TEXT_INDEX_DDL]
    assert sent[0] == "CREATE INDEX idx_props_val_ifind ON TABLE Graph_KG.rdf_props (val) AS %iFind.Index.Basic"
    assert status[PROPS] is True


def test_asked_for_it_an_existing_index_is_kept_and_reported_present(migrations):
    status = GraphSchema.ensure_indexes(
        _Cursor(refuse=[PROPS], error="[SQLCODE: <-324>:<Index already exists>]"), property_text_index=True
    )
    assert status[PROPS] is True


def test_asked_for_it_a_refusal_is_reported_as_before(migrations):
    skipped: list = []
    status = GraphSchema.ensure_indexes(
        _Cursor(refuse=[PROPS], error="<SQL ERROR>\n[%msg: <%iFind.Index.Basic not available>]"),
        skipped=skipped,
        property_text_index=True,
    )
    assert status[PROPS] is False
    assert [s["index"] for s in skipped] == [PROPS]
    assert skipped[0]["table"] == "Graph_KG.rdf_props"


def test_no_setup_path_drops_the_index(migrations):
    for asked in (False, True):
        cursor = _Cursor()
        GraphSchema.ensure_indexes(cursor, property_text_index=asked)
        assert not [s for s in cursor.sql if s.upper().startswith("DROP INDEX") and _names_it(s)]


# ---------------------------------------------------------------------------
# the scripts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("script", ["get_base_schema_sql", "get_indexes_sql"])
def test_no_script_creates_the_index(script):
    sql = getattr(GraphSchema, script)()
    assert not [ln for ln in sql.splitlines() if _names_it(ln) and not ln.lstrip().startswith("--")]


def test_the_other_ifind_index_stays_in_the_base_script():
    assert "idx_docs_text_ifind" in GraphSchema.get_base_schema_sql()


# ---------------------------------------------------------------------------
# initialize_schema
# ---------------------------------------------------------------------------


def test_initialize_schema_takes_the_option_keyword_only_and_off():
    from iris_vector_graph.engine import IRISGraphEngine

    p = inspect.signature(IRISGraphEngine.initialize_schema).parameters["property_text_index"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is False


def test_setup_without_the_option_sends_nothing_naming_the_index():
    conn = _Setup()
    _, status = _run_setup(conn)
    assert [sql for sql in conn.sql if _names_it(sql)] == []
    assert PROPS not in [s["index"] for s in status["skipped_indexes"]]


def test_setup_with_the_option_creates_it_once():
    conn = _Setup()
    _run_setup(conn, property_text_index=True)
    assert [sql for sql in conn.sql if _names_it(sql)] == [GraphSchema.PROPERTY_TEXT_INDEX_DDL]


def test_the_option_reaches_ensure_indexes_through_the_public_call():
    """initialize_schema -> _record_and_initialize -> _initialize_schema -> ensure_indexes carries the option."""
    from iris_vector_graph.engine import IRISGraphEngine

    seen = []
    eng = IRISGraphEngine(_Setup(), embedding_dimension=4)

    def fake(self, auto_deploy_objectscript, rewidth=False, kept_width=None, **kwargs):
        seen.append(kwargs.get("property_text_index"))
        return {"warnings": []}

    with patch.object(IRISGraphEngine, "_initialize_schema", fake), \
         patch.object(IRISGraphEngine, "_refuse_width_change", lambda *a, **k: None):
        eng.initialize_schema(auto_deploy_objectscript=False, property_text_index=True)
        eng.initialize_schema(auto_deploy_objectscript=False)
    assert seen == [True, False]


# ---------------------------------------------------------------------------
# status()
# ---------------------------------------------------------------------------

NEEDLE = "INFORMATION_SCHEMA.INDEXES WHERE TABLE_SCHEMA = ? AND INDEX_NAME IN"


def _engine_status(index_names=None, fail=None):
    from tests.unit.test_460_status_probes import _Registry, _status

    registry = (_Registry(fail_on={NEEDLE: fail}) if fail
                else _Registry(answer={NEEDLE: [(n,) for n in (index_names or [])]}))
    status, _ = _status(registry)
    return status, registry


def test_status_says_the_index_is_there():
    status, registry = _engine_status(index_names=[PROPS])
    assert status.indexes.property_text_index is True
    assert len([s for s, _ in registry.statements if "INDEX_NAME IN" in s]) == 1  # the one catalog read


def test_status_says_the_index_is_not_there():
    status, _ = _engine_status(index_names=["idx_docs_text_ifind"])
    assert status.indexes.property_text_index is False


def test_status_claims_nothing_when_the_catalog_read_fails():
    status, _ = _engine_status(fail=RuntimeError("[SQLCODE: <-400>:<Fatal error occurred>] boom"))
    assert status.indexes.property_text_index is None


def test_the_report_says_off_and_how_to_turn_it_on():
    report = EngineStatus(indexes=IndexInventory(property_text_index=False, optional_not_built=[PROPS])).report()
    lines = [ln for ln in report.splitlines() if PROPS in ln]
    assert len(lines) == 1, lines
    assert "off" in lines[0] and "property_text_index=True" in lines[0]
    assert "optional, not built" not in lines[0]


def test_the_report_says_on():
    lines = [ln for ln in EngineStatus(indexes=IndexInventory(property_text_index=True)).report().splitlines()
             if PROPS in ln]
    assert len(lines) == 1 and " on" in lines[0], lines


def test_the_report_says_nothing_when_it_could_not_tell():
    assert PROPS not in EngineStatus(indexes=IndexInventory(property_text_index=None)).report()

