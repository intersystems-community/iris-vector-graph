"""4.7.2: an optional index setup cannot create is said at INFO, a required one at WARNING; status still lists it.

IRIS 2026.3 refuses the optional ``idx_edges_confidence`` (an expression index) in SQL DDL, so the WARNING that 4.7.2
added for every skipped index fired on every ``initialize_schema()``, and a clean setup logged three of them. IVG's own
queries do not read that index (nor the two iFind ones), so there is nothing for the operator to act on. The three
optional indexes (``GraphSchema.OPTIONAL_INDEXES``) are logged at INFO, once each, naming the index and IRIS's message;
every other index IVG's queries rely on is still a WARNING. The reply's ``skipped_indexes`` is unchanged for both, and
``status()`` lists an optional index the namespace does not hold as "optional, not built".
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from iris_vector_graph.schema import GraphSchema
from iris_vector_graph.status import EngineStatus, IndexInventory
from tests.unit.test_472_skipped_indexes import CONFIDENCE, KEYS_EXPECTED, _run_setup

OPTIONAL = ("idx_props_val_ifind", "idx_docs_text_ifind", "idx_edges_confidence")
REQUIRED = "idx_labels_s"
REQUIRED_ERROR = "<SQL ERROR>; Details: [SQLCODE: <-400>:<Fatal error occurred>] boom on rdf_labels"
IFIND_ERROR = "<SQL ERROR>; Details: [SQLCODE: <-1>:<Invalid SQL statement>] [%msg: < %iFind.Index.Basic not available>]"


class _Refusing:
    """A connection that refuses `CREATE INDEX <name> ...` with `error` for every name in `refuse`."""

    def __init__(self, refuse):
        self.refuse = dict(refuse)
        self.cursor_ = MagicMock()
        self.cursor_.fetchone.return_value = (0,)
        self.cursor_.fetchall.return_value = []

        def execute(sql, params=None):
            if sql.lstrip().startswith("CREATE INDEX"):
                for name, error in self.refuse.items():
                    if f" {name} " in sql:
                        raise RuntimeError(error)

        self.cursor_.execute.side_effect = execute

    def cursor(self):
        return self.cursor_

    def commit(self):
        pass


def _records(caplog, name):
    """The setup's "index <name> ... was not created" lines for `name`."""
    return [r for r in caplog.records if name in r.getMessage() and "was not created" in r.getMessage()]


def test_the_optional_indexes_are_the_three_the_queries_do_not_read():
    assert set(GraphSchema.OPTIONAL_INDEXES) == set(OPTIONAL)
    assert REQUIRED not in GraphSchema.OPTIONAL_INDEXES


def test_an_optional_index_that_cannot_be_created_logs_info_not_warning(caplog):
    with caplog.at_level(logging.DEBUG, logger="iris_vector_graph"):
        _, status = _run_setup()
    mine = _records(caplog, CONFIDENCE)
    assert [r.levelname for r in mine if r.levelno >= logging.WARNING] == []
    info = [r for r in mine if r.levelno == logging.INFO]
    assert len(info) == 1, [r.getMessage() for r in mine]
    text = info[0].getMessage()
    assert CONFIDENCE in text and "Graph_KG.rdf_edges" in text
    assert text.count("KEYS expected") == 1  # IRIS's message, once
    # the reply still names it
    assert [s["index"] for s in status["skipped_indexes"]] == [CONFIDENCE]


@pytest.mark.parametrize("name", ["idx_props_val_ifind", "idx_docs_text_ifind"])
def test_the_ifind_indexes_are_optional_too(caplog, name):
    with caplog.at_level(logging.INFO, logger="iris_vector_graph"):
        # 4.9.0: idx_props_val_ifind is built only when asked
        _, status = _run_setup(_Refusing({name: IFIND_ERROR}), property_text_index=True)
    mine = _records(caplog, name)
    assert [r.levelname for r in mine] == ["INFO"]
    assert "iFind.Index.Basic not available" in mine[0].getMessage()
    assert [s["index"] for s in status["skipped_indexes"]] == [name]


def test_a_required_index_that_cannot_be_created_still_warns(caplog):
    with caplog.at_level(logging.INFO, logger="iris_vector_graph"):
        _, status = _run_setup(_Refusing({REQUIRED: REQUIRED_ERROR}))
    mine = _records(caplog, REQUIRED)
    assert [r.levelname for r in mine] == ["WARNING"], [r.getMessage() for r in mine]
    assert "boom on rdf_labels" in mine[0].getMessage()
    assert [s["index"] for s in status["skipped_indexes"]] == [REQUIRED]


def test_one_of_each_logs_each_at_its_own_level(caplog):
    with caplog.at_level(logging.INFO, logger="iris_vector_graph"):
        _run_setup(_Refusing({CONFIDENCE: KEYS_EXPECTED, REQUIRED: REQUIRED_ERROR}))
    levels = {name: [r.levelname for r in _records(caplog, name)] for name in (CONFIDENCE, REQUIRED)}
    assert levels == {CONFIDENCE: ["INFO"], REQUIRED: ["WARNING"]}


# ---------------------------------------------------------------------------
# status() still shows what is not built
# ---------------------------------------------------------------------------


def test_the_report_lists_an_optional_index_that_is_not_built():
    status = EngineStatus(indexes=IndexInventory(optional_not_built=[CONFIDENCE]))
    line = [ln for ln in status.report().splitlines() if CONFIDENCE in ln]
    assert len(line) == 1 and "optional, not built" in line[0]


def test_the_report_has_no_such_line_when_every_optional_index_is_built():
    assert "optional, not built" not in EngineStatus().report()


NEEDLE = "INFORMATION_SCHEMA.INDEXES WHERE TABLE_SCHEMA = ? AND INDEX_NAME IN"


def _engine_status(index_names=None, fail=None):
    """status() of an engine whose INFORMATION_SCHEMA.INDEXES holds `index_names` (the optional ones asked about)."""
    from tests.unit.test_460_status_probes import _Registry, _status

    registry = (_Registry(fail_on={NEEDLE: fail}) if fail
                else _Registry(answer={NEEDLE: [(n,) for n in (index_names or [])]}))
    status, _ = _status(registry)
    return status, registry


def test_status_names_the_optional_indexes_the_namespace_does_not_hold():
    status, registry = _engine_status(index_names=["idx_props_val_ifind", "idx_docs_text_ifind"])
    assert status.indexes.optional_not_built == [CONFIDENCE]
    assert "optional, not built" in status.report()
    asked = [(sql, p) for sql, p in registry.statements if "INDEX_NAME IN" in sql]
    assert len(asked) == 1 and asked[0][1][0] == "Graph_KG" and sorted(asked[0][1][1:]) == sorted(OPTIONAL)


def test_status_names_all_three_on_a_namespace_with_none():
    status, _ = _engine_status(index_names=[])
    assert sorted(status.indexes.optional_not_built) == sorted(OPTIONAL)


def test_status_lists_nothing_when_all_three_are_built():
    status, _ = _engine_status(index_names=list(OPTIONAL))
    assert status.indexes.optional_not_built == []
    assert "optional, not built" not in status.report()


def test_a_role_refused_the_catalog_gets_no_claim_and_no_error():
    status, _ = _engine_status(fail=RuntimeError("[SQLCODE: <-99>:<Privilege violation>]"))
    assert status.indexes.optional_not_built == []
    assert not [e for e in status.errors if "optional index" in e]


def test_a_failed_probe_is_an_error_not_a_claim_that_nothing_is_built():
    status, _ = _engine_status(fail=RuntimeError("[SQLCODE: <-400>:<Fatal error occurred>] boom"))
    assert status.indexes.optional_not_built == []
    assert any("optional index" in e and "boom" in e for e in status.errors)
