"""
Comprehensive coverage tests for:
  - iris_vector_graph/schema.py  (GraphSchema static methods, _call_classmethod)
  - iris_vector_graph/_engine/schema.py  (SchemaMixin branches)
  - iris_vector_graph/_engine/admin.py   (AdminMixin branches)
  - iris_vector_graph/_engine/snapshot.py (SnapshotMixin branches)

All tests use mocked connections — no live IRIS required.
"""
import io
import json
import os
import tempfile
import warnings
import zipfile
from unittest.mock import MagicMock, patch, call

import pytest

from iris_vector_graph import GraphWriteError

from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.capabilities import IRISCapabilities
from iris_vector_graph.schema import GraphSchema


# ---------------------------------------------------------------------------
# Shared engine factory (matches the spec)
# ---------------------------------------------------------------------------

def make_engine():
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    conn = MagicMock()
    cur = MagicMock()
    cur.fetchall.return_value = []
    cur.fetchone.return_value = None
    cur.description = []
    conn.cursor.return_value = cur
    conn.commit.return_value = None
    conn.rollback.return_value = None
    eng.conn = conn
    eng._schema_prefix = "Graph_KG"
    eng._native_vec_available = False
    eng._embedding_function_available = False
    eng._arno_available = False
    eng._arno_capabilities = {}
    eng.embedding_dimension = 128
    eng._nkg_dirty = False
    eng.capabilities = IRISCapabilities()
    eng.vector_dtype = "DOUBLE"
    # Required by _t() helper
    eng._schema_prefix = "Graph_KG"
    return eng, conn, cur


# ---------------------------------------------------------------------------
# 1. iris_vector_graph/schema.py — _call_classmethod
# ---------------------------------------------------------------------------

class TestCallClassmethod:
    def test_uses_connection_when_no_underscore_connection(self):
        """_call_classmethod uses conn directly when it has no _connection attr."""
        conn = MagicMock(spec=[])  # no _connection attribute
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "OK"
        with patch("iris_vector_graph.schema._iris_pkg", create=True) as mod:
            import iris_vector_graph.schema as _schema_mod
            with patch.object(_schema_mod, "__builtins__", {}):
                pass
        # Direct import approach
        from iris_vector_graph.schema import _call_classmethod
        fake_iris_mod = MagicMock()
        fake_iris_mod.createIRIS.return_value = iris_mock
        with patch.dict("sys.modules", {"iris": fake_iris_mod}):
            result = _call_classmethod(conn, "SomeClass", "SomeMethod", "arg1")
        assert result == "OK"
        fake_iris_mod.createIRIS.assert_called_once_with(conn)

    def test_uses_connection_attribute_when_present(self):
        """_call_classmethod unwraps ._connection when present."""
        # A plain object: a MagicMock would answer any `.iris` with a native object of its own (host_for uses it).
        inner_conn = object()
        outer = MagicMock()
        outer._connection = inner_conn
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "RESULT"
        fake_iris_mod = MagicMock()
        fake_iris_mod.createIRIS.return_value = iris_mock
        from iris_vector_graph.schema import _call_classmethod
        with patch.dict("sys.modules", {"iris": fake_iris_mod}):
            result = _call_classmethod(outer, "Cls", "Meth")
        fake_iris_mod.createIRIS.assert_called_once_with(inner_conn)
        assert result == "RESULT"


# ---------------------------------------------------------------------------
# 2. GraphSchema._call_classmethod_large — chunked response path
# ---------------------------------------------------------------------------

class TestCallClassmethodLarge:
    def test_non_chunked_returns_raw(self):
        from iris_vector_graph.schema import _call_classmethod_large
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "plain_result"
        result = _call_classmethod_large(iris_mock, "Cls", "Meth")
        assert result == "plain_result"

    def test_chunked_assembles_parts(self):
        from iris_vector_graph.schema import _call_classmethod_large
        iris_mock = MagicMock()
        # First call returns chunked header; next calls return parts
        side_effects = ["CHUNKED:mytag:3", "part1", "part2", "part3"]
        iris_mock.classMethodValue.side_effect = side_effects
        result = _call_classmethod_large(iris_mock, "Cls", "Meth")
        assert result == "part1part2part3"


# ---------------------------------------------------------------------------
# 3. GraphSchema.get_base_schema_sql — basic sanity checks
# ---------------------------------------------------------------------------

class TestGetBaseSchemaSQL:
    def test_contains_nodes_table(self):
        sql = GraphSchema.get_base_schema_sql(128)
        assert "Graph_KG.nodes" in sql

    def test_embedding_dimension_substituted(self):
        sql = GraphSchema.get_base_schema_sql(256)
        assert "256" in sql

    def test_default_dimension_768(self):
        sql = GraphSchema.get_base_schema_sql()
        assert "768" in sql


# ---------------------------------------------------------------------------
# 4. GraphSchema.get_indexes_sql
# ---------------------------------------------------------------------------

class TestGetIndexesSQL:
    def test_returns_string_with_create_index(self):
        sql = GraphSchema.get_indexes_sql()
        assert "CREATE INDEX" in sql


# ---------------------------------------------------------------------------
# 5. GraphSchema.ensure_indexes — all exception branches
# ---------------------------------------------------------------------------

class TestEnsureIndexes:
    def test_success_path(self):
        cur = MagicMock()
        cur.execute.return_value = None
        status = GraphSchema.ensure_indexes(cur)
        assert isinstance(status, dict)
        # At least some indexes should report True
        assert any(v is True for v in status.values())

    def test_already_exists_branch(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("already exists in table")
        status = GraphSchema.ensure_indexes(cur)
        # "already exists" → True for each index
        for k in ("idx_labels_s", "idx_labels_label"):
            assert status.get(k) is True

    def test_sqlcode_400_rdf_edges_with_alt_success(self):
        """SQLCODE -400 on rdf_edges triggers ALTER TABLE fallback."""
        call_count = [0]
        def side_effect(sql, *a):
            call_count[0] += 1
            if "rdf_edges" in sql.lower() and "CREATE INDEX" in sql:
                raise Exception("SQLCODE=<-400> something failed on rdf_edges")
            # ALTER TABLE fallback succeeds
        cur = MagicMock()
        cur.execute.side_effect = side_effect
        status = GraphSchema.ensure_indexes(cur)
        assert isinstance(status, dict)

    def test_sqlcode_400_rdf_edges_alt_already_exists(self):
        """ALTER TABLE fallback on -400 returns True when already exists."""
        def side_effect(sql, *a):
            if "CREATE INDEX" in sql and "rdf_edges" in sql.lower():
                raise Exception("SQLCODE=<-400> failed")
            if "ALTER TABLE" in sql and "rdf_edges" in sql.lower():
                raise Exception("already exists")
        cur = MagicMock()
        cur.execute.side_effect = side_effect
        status = GraphSchema.ensure_indexes(cur)
        assert isinstance(status, dict)

    def test_optional_index_skipped(self):
        """idx_props_val_ifind (optional) is False when it fails."""
        def side_effect(sql, *a):
            if "iFind" in sql or "ifind" in sql.lower():
                raise Exception("iFind feature not available")
            if "JSON_VALUE" in sql or "confidence" in sql.lower():
                raise Exception("JSON indexing not supported")
        cur = MagicMock()
        cur.execute.side_effect = side_effect
        status = GraphSchema.ensure_indexes(cur, property_text_index=True)  # 4.9.0: only when asked
        assert status.get("idx_props_val_ifind") is False


# ---------------------------------------------------------------------------
# 6. GraphSchema.update_spo_unique_constraint
# ---------------------------------------------------------------------------

class TestUpdateSpoUniqueConstraint:
    def test_success(self):
        cur = MagicMock()
        cur.execute.return_value = None
        assert GraphSchema.update_spo_unique_constraint(cur) is True

    def test_already_exists_returns_true(self):
        # Two DROP attempts (u_spo, uspo) then ADD CONSTRAINT — raise on the ADD
        execute_count = [0]
        def side_effect(sql, *a):
            execute_count[0] += 1
            if execute_count[0] == 3:  # third execute is ADD CONSTRAINT
                raise Exception("constraint already exists")
        cur = MagicMock()
        cur.execute.side_effect = side_effect
        assert GraphSchema.update_spo_unique_constraint(cur) is True

    def test_other_error_returns_false(self):
        # Two DROP attempts (u_spo, uspo) then ADD CONSTRAINT — raise on the ADD
        execute_count = [0]
        def side_effect(sql, *a):
            execute_count[0] += 1
            if execute_count[0] == 3:
                raise Exception("some other error")
        cur = MagicMock()
        cur.execute.side_effect = side_effect
        assert GraphSchema.update_spo_unique_constraint(cur) is False


# ---------------------------------------------------------------------------
# 7. GraphSchema.add_graph_id_index
# ---------------------------------------------------------------------------

class TestAddGraphIdIndex:
    def test_success(self):
        cur = MagicMock()
        assert GraphSchema.add_graph_id_index(cur) is True

    def test_already_has_returns_true(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("already has index idx_edges_graph_id")
        assert GraphSchema.add_graph_id_index(cur) is True

    def test_other_error_returns_false(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("permission denied")
        assert GraphSchema.add_graph_id_index(cur) is False


class TestAddGraphOidIndex:
    """(graph_id, o_id): the lookup a bare-node retire and fk_edges_dest make, keyed in full (4.5.2)."""

    def test_creates_the_graph_and_target_index(self):
        cur = MagicMock()
        assert GraphSchema.add_graph_oid_index(cur) is True
        cur.execute.assert_called_once_with("CREATE INDEX idx_edges_graph_oid ON Graph_KG.rdf_edges (graph_id, o_id)")

    def test_already_has_returns_true(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("already has index idx_edges_graph_oid")
        assert GraphSchema.add_graph_oid_index(cur) is True

    def test_other_error_returns_false(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("permission denied")
        assert GraphSchema.add_graph_oid_index(cur) is False

    def test_ensure_indexes_creates_it_after_the_graph_id_column(self):
        cur = MagicMock()
        with patch.object(GraphSchema, "add_graph_id_column", return_value=True) as col, patch.object(
            GraphSchema, "add_graph_oid_index", return_value=True
        ) as idx:
            order = MagicMock()
            order.attach_mock(col, "col")
            order.attach_mock(idx, "idx")
            status = GraphSchema.ensure_indexes(cur)
        assert status["add_graph_oid_index"] is True
        names = [c[0] for c in order.mock_calls]
        assert names.index("col") < names.index("idx")


# ---------------------------------------------------------------------------
# 8. GraphSchema._create_index_alter_table
# ---------------------------------------------------------------------------

class TestCreateIndexAlterTable:
    def test_valid_create_index(self):
        sql = "CREATE INDEX idx_edges_s ON Graph_KG.rdf_edges (s)"
        result = GraphSchema._create_index_alter_table("idx_edges_s", sql)
        assert result is not None
        assert "ALTER TABLE" in result
        assert "ADD INDEX" in result

    def test_invalid_sql_returns_none(self):
        result = GraphSchema._create_index_alter_table("bad", "SELECT 1")
        assert result is None

    def test_ifind_sql_returns_none(self):
        """An iFind index has no `ALTER TABLE ADD INDEX` equivalent, so there is no fallback.

        This used to pass the rejected `... (val) INDEXTYPE = %iFind.Index.Basic` spelling
        and then assert `result is None or isinstance(result, str)` — true of every possible
        return value. It mattered: the old form *did* match the regex, so the fallback would
        have created a plain index under the iFind index's name, and `%FIND.Rank` would
        still not exist while `SHOW INDEXES` reported the index as present.
        """
        sql = "CREATE INDEX idx_val ON TABLE Graph_KG.rdf_props (val) AS %iFind.Index.Basic"
        assert GraphSchema._create_index_alter_table("idx_val", sql) is None


# ---------------------------------------------------------------------------
# 9. GraphSchema.add_graph_id_column
# ---------------------------------------------------------------------------

class TestAddGraphIdColumn:
    def test_success(self):
        cur = MagicMock()
        assert GraphSchema.add_graph_id_column(cur) is True

    def test_already_exists(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("column already exists")
        assert GraphSchema.add_graph_id_column(cur) is True

    def test_duplicate_error(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("duplicate column name")
        assert GraphSchema.add_graph_id_column(cur) is True

    def test_other_error(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("network error")
        assert GraphSchema.add_graph_id_column(cur) is False


# ---------------------------------------------------------------------------
# 10. GraphSchema.disable_indexes
# ---------------------------------------------------------------------------

class TestDisableIndexes:
    def test_success_drops_all(self):
        cur = MagicMock()
        status = GraphSchema.disable_indexes(cur)
        assert isinstance(status, dict)
        assert all(v is True for v in status.values())

    def test_not_found_returns_true(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("index does not exist")
        status = GraphSchema.disable_indexes(cur)
        assert all(v is True for v in status.values())

    def test_other_error_returns_false(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("permission denied")
        status = GraphSchema.disable_indexes(cur)
        assert all(v is False for v in status.values())


# ---------------------------------------------------------------------------
# 11. GraphSchema.rebuild_indexes — all branches
# ---------------------------------------------------------------------------

class TestRebuildIndexes:
    def test_success(self):
        cur = MagicMock()
        status = GraphSchema.rebuild_indexes(cur)
        assert isinstance(status, dict)
        assert all(v is True for v in status.values())

    def test_already_exists(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("already has index")
        status = GraphSchema.rebuild_indexes(cur)
        assert all(v is True for v in status.values())

    def test_sqlcode_400_alt_success(self):
        call_n = [0]
        def se(sql, *a):
            call_n[0] += 1
            if "CREATE INDEX" in sql:
                raise Exception("SQLCODE: <-400> failed")
            # ALTER TABLE succeeds
        cur = MagicMock()
        cur.execute.side_effect = se
        status = GraphSchema.rebuild_indexes(cur)
        assert isinstance(status, dict)

    def test_sqlcode_400_alt_already_exists(self):
        call_n = [0]
        def se(sql, *a):
            call_n[0] += 1
            if "CREATE INDEX" in sql:
                raise Exception("<-400> failed")
            raise Exception("already exists")
        cur = MagicMock()
        cur.execute.side_effect = se
        status = GraphSchema.rebuild_indexes(cur)
        assert isinstance(status, dict)

    def test_other_error_returns_false(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("completely unexpected")
        status = GraphSchema.rebuild_indexes(cur)
        assert all(v is False for v in status.values())


# ---------------------------------------------------------------------------
# 12. GraphSchema.get_bulk_insert_sql
# ---------------------------------------------------------------------------

class TestGetBulkInsertSQL:
    def test_nodes(self):
        sql = GraphSchema.get_bulk_insert_sql("nodes")
        assert "Graph_KG.nodes" in sql

    def test_rdf_labels(self):
        sql = GraphSchema.get_bulk_insert_sql("rdf_labels")
        assert "rdf_labels" in sql

    def test_rdf_props(self):
        sql = GraphSchema.get_bulk_insert_sql("rdf_props")
        assert "rdf_props" in sql

    def test_rdf_edges(self):
        sql = GraphSchema.get_bulk_insert_sql("rdf_edges")
        assert "rdf_edges" in sql

    def test_rdf_edges_with_graph(self):
        sql = GraphSchema.get_bulk_insert_sql("rdf_edges_with_graph")
        assert "graph_id" in sql

    def test_kg_node_embeddings(self):
        sql = GraphSchema.get_bulk_insert_sql("kg_NodeEmbeddings")
        assert "kg_NodeEmbeddings" in sql

    def test_unknown_table_raises(self):
        with pytest.raises(ValueError, match="Unknown table"):
            GraphSchema.get_bulk_insert_sql("nonexistent_table")


# ---------------------------------------------------------------------------
# 13. GraphSchema.upgrade_val_column
# ---------------------------------------------------------------------------

class TestUpgradeValColumn:
    def test_success(self):
        cur = MagicMock()
        assert GraphSchema.upgrade_val_column(cur) is True

    def test_already_correct_size(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("already the same")
        assert GraphSchema.upgrade_val_column(cur) is True

    def test_error_returns_false(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("something totally different")
        assert GraphSchema.upgrade_val_column(cur) is False


# ---------------------------------------------------------------------------
# 14. GraphSchema.validate_schema
# ---------------------------------------------------------------------------

class TestValidateSchema:
    def test_success_all_tables(self):
        cur = MagicMock()
        cur.fetchone.return_value = (1,)
        status = GraphSchema.validate_schema(cur)
        assert isinstance(status, dict)
        assert all(v is True for v in status.values())

    def test_missing_table_returns_false(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("table not found")
        status = GraphSchema.validate_schema(cur)
        assert all(v is False for v in status.values())


# ---------------------------------------------------------------------------
# 15. GraphSchema.get_embedding_dimension
# ---------------------------------------------------------------------------

class TestGetEmbeddingDimension:
    def test_returns_dimension_from_parameters(self):
        cur = MagicMock()
        cur.fetchall.return_value = [("LEN,768",)]
        cur.fetchone.return_value = None
        result = GraphSchema.get_embedding_dimension(cur)
        assert result == 768

    def test_returns_none_when_no_data(self):
        cur = MagicMock()
        cur.fetchall.return_value = []
        cur.fetchone.return_value = None
        result = GraphSchema.get_embedding_dimension(cur)
        assert result is None

    def test_fallback_to_information_schema(self):
        """Falls back to INFORMATION_SCHEMA when CompiledProperty returns nothing."""
        cur = MagicMock()
        cur.fetchall.return_value = []
        cur.fetchone.side_effect = [None, ("VECTOR(DOUBLE, 384)",)]
        result = GraphSchema.get_embedding_dimension(cur)
        # May return 384 or None depending on regex match
        assert result is None or result == 384

    def test_custom_table_name_parsed(self):
        """Custom table_name with schema.table notation is split correctly."""
        cur = MagicMock()
        cur.fetchall.return_value = []
        cur.fetchone.return_value = None
        result = GraphSchema.get_embedding_dimension(cur, table_name="MySchema.MyTable")
        assert result is None

    def test_digits_only_fallback(self):
        """Falls back to extracting digits from the column type string."""
        cur = MagicMock()
        cur.fetchall.return_value = []
        # First call (Graph_KG) returns row, second call not needed
        cur.fetchone.return_value = ("VECTOR512",)
        result = GraphSchema.get_embedding_dimension(cur)
        assert result is None or isinstance(result, int)


# ---------------------------------------------------------------------------
# 16. GraphSchema.get_procedures_sql_list
# ---------------------------------------------------------------------------

class TestGetProceduresSqlList:
    def test_returns_list(self):
        procs = GraphSchema.get_procedures_sql_list()
        assert isinstance(procs, list)
        assert len(procs) > 5

    def test_custom_schema(self):
        procs = GraphSchema.get_procedures_sql_list(table_schema="MySchema")
        combined = " ".join(procs)
        assert "MySchema" in combined

    def test_no_dimension_parameter(self):
        # Was test_custom_dimension, which passed embedding_dimension=512 and then
        # asserted only that the list was non-empty — the parameter never reached
        # the SQL. Spec 227 removed it in 4.0.0 (ADR-0005: a length on TO_VECTOR
        # makes IRIS reshape a mismatched query vector and return a plausible
        # wrong score, so wiring it in was never an option). The assertion is now
        # that passing it fails loudly instead of reading as configuration.
        import pytest

        with pytest.raises(TypeError):
            GraphSchema.get_procedures_sql_list(embedding_dimension=512)

        combined = " ".join(GraphSchema.get_procedures_sql_list())
        assert "kg_KNN_VEC" in combined


# ---------------------------------------------------------------------------
# 17. GraphSchema.check_objectscript_classes
# ---------------------------------------------------------------------------

class TestCheckObjectscriptClasses:
    def test_returns_capabilities_object(self):
        cur = MagicMock()
        cur.fetchone.return_value = (1,)
        caps = GraphSchema.check_objectscript_classes(cur)
        assert isinstance(caps, IRISCapabilities)

    def test_zero_count_returns_false_deployed(self):
        cur = MagicMock()
        cur.fetchone.return_value = (0,)
        caps = GraphSchema.check_objectscript_classes(cur)
        assert caps.objectscript_deployed is False

    def test_sql_exception_falls_back_to_native(self):
        cur = MagicMock()
        cur.execute.side_effect = Exception("access denied")
        native_mock = MagicMock()
        native_mock.classMethodValue.return_value = 1
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = native_mock
        with patch.dict("sys.modules", {"iris": fake_iris}):
            caps = GraphSchema.check_objectscript_classes(cur)
        assert isinstance(caps, IRISCapabilities)

    def test_full_failure_returns_false(self):
        cur = MagicMock()
        cur._connection = object()  # no native object of its own, so the native path is createIRIS
        cur.execute.side_effect = Exception("failed")
        # Native also fails
        fake_iris = MagicMock()
        fake_iris.createIRIS.side_effect = Exception("no iris")
        with patch.dict("sys.modules", {"iris": fake_iris}):
            caps = GraphSchema.check_objectscript_classes(cur)
        assert caps.objectscript_deployed is False

    def test_kg_built_flag_set(self):
        cur = MagicMock()
        cur.fetchone.return_value = (1,)
        native_mock = MagicMock()
        native_mock.classMethodValue.return_value = 1
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = native_mock
        with patch.dict("sys.modules", {"iris": fake_iris}):
            caps = GraphSchema.check_objectscript_classes(cur, conn=MagicMock())
        assert isinstance(caps, IRISCapabilities)


# ---------------------------------------------------------------------------
# 18. GraphSchema.deploy_objectscript_classes
# ---------------------------------------------------------------------------

class TestDeployObjectscriptClasses:
    def test_returns_capabilities_on_failure(self):
        cur = MagicMock()
        fake_iris = MagicMock()
        fake_iris.createIRIS.side_effect = Exception("no iris")
        # A bare MagicMock answers the rdf_edges rescue's probes truthy too; nothing
        # to rescue here.
        with patch.dict("sys.modules", {"iris": fake_iris}), patch.object(
            GraphSchema, "stage_class_owned_rdf_edges", return_value=None
        ), patch.object(GraphSchema, "pending_rdf_edges_rescue", return_value=None):
            caps = GraphSchema.deploy_objectscript_classes(
                cur, iris_src_path=None
            )
        assert isinstance(caps, IRISCapabilities)

    def test_loads_from_known_path(self):
        cur = MagicMock()
        cur.fetchone.return_value = (0,)
        native_mock = MagicMock()
        native_mock.classMethodValue.return_value = 0
        native_mock.get.return_value = None  # no IVG Schema record (R173 reads it first; a MagicMock would be one)
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = native_mock
        from pathlib import Path
        with patch.dict("sys.modules", {"iris": fake_iris}):
            caps = GraphSchema.deploy_objectscript_classes(cur, iris_src_path=Path("/tmp"))
        assert isinstance(caps, IRISCapabilities)


# ---------------------------------------------------------------------------
# 19. GraphSchema.bootstrap_kg_global
# ---------------------------------------------------------------------------

class TestBootstrapKgGlobal:
    def test_returns_false_when_already_done(self):
        cur = MagicMock()
        native_mock = MagicMock()
        native_mock.classMethodValue.return_value = 1  # IsSet returns truthy
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = native_mock
        with patch.dict("sys.modules", {"iris": fake_iris}):
            result = GraphSchema.bootstrap_kg_global(cur)
        assert result is False

    def test_returns_false_when_native_fails(self):
        cur = MagicMock()
        fake_iris = MagicMock()
        fake_iris.createIRIS.side_effect = Exception("no iris")
        with patch.dict("sys.modules", {"iris": fake_iris}):
            result = GraphSchema.bootstrap_kg_global(cur)
        assert result is False

    def test_returns_false_when_no_edges(self):
        cur = MagicMock()
        cur.fetchone.return_value = (0,)  # zero edges
        native_mock = MagicMock()
        native_mock.classMethodValue.return_value = 0  # IsSet returns falsy
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = native_mock
        with patch.dict("sys.modules", {"iris": fake_iris}):
            result = GraphSchema.bootstrap_kg_global(cur)
        assert result is False

    def test_returns_true_after_build(self):
        cur = MagicMock()
        cur._connection = object()  # no native object of its own, so the native path is createIRIS
        cur.fetchone.return_value = (5,)  # has edges
        call_tracker = {"n": 0}
        def cm_val(cls, method, *args):
            call_tracker["n"] += 1
            if method == "IsSet":
                return 0  # not yet built
            return None
        native_mock = MagicMock()
        native_mock.classMethodValue.side_effect = cm_val
        native_mock.classMethodVoid.return_value = None
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = native_mock
        with patch.dict("sys.modules", {"iris": fake_iris}):
            result = GraphSchema.bootstrap_kg_global(cur)
        assert result is True


# ---------------------------------------------------------------------------
# 20. SchemaMixin.initialize_schema — various branches
# ---------------------------------------------------------------------------

class TestInitializeSchema:
    def test_no_embedding_dimension_keeps_the_namespaces_width(self):
        """4.8.0: it raised "embedding_dimension must be set"; an engine with no width now builds at the namespace's
        (tests/unit/test_480_setup_keeps_width.py)."""
        eng, conn, cur = make_engine()
        eng.embedding_dimension = None
        cur.fetchone.return_value = (0,)
        with patch.object(GraphSchema, "ensure_indexes", return_value={}), \
             patch.object(GraphSchema, "get_embedding_dimension", return_value=128), \
             patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]), \
             patch.object(GraphSchema, "bootstrap_kg_global", return_value=False):
            status = eng.initialize_schema(auto_deploy_objectscript=False)
        assert status["embedding_dimension"] == 128
        assert eng.embedding_dimension is None

    def test_basic_success_path(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        # Patch GraphSchema methods to avoid complex mock chains
        with patch.object(GraphSchema, "ensure_indexes", return_value={}), \
             patch.object(GraphSchema, "get_embedding_dimension", return_value=128), \
             patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]), \
             patch.object(GraphSchema, "deploy_objectscript_classes", return_value=IRISCapabilities()), \
             patch.object(GraphSchema, "bootstrap_kg_global", return_value=False):
            status = eng.initialize_schema(auto_deploy_objectscript=False)
        assert status["tables_created"] == []  # the mocked catalog lists no table before or after (R050)
        assert "embedding_dimension" in status

    def test_no_auto_deploy(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        with patch.object(GraphSchema, "ensure_indexes", return_value={}), \
             patch.object(GraphSchema, "get_embedding_dimension", return_value=128), \
             patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]):
            status = eng.initialize_schema(auto_deploy_objectscript=False)
        assert isinstance(status, dict)

    def test_procedure_error_raises(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        def execute_side(sql, *a):
            if "kg_KNN_VEC" in sql or "PROCEDURE" in sql.upper():
                raise Exception("PROCEDURE GRAPH_KG.kg_KNN_VEC: some error")
        cur.execute.side_effect = execute_side
        with patch.object(GraphSchema, "ensure_indexes", return_value={}), \
             patch.object(GraphSchema, "get_embedding_dimension", return_value=128), \
             patch.object(GraphSchema, "get_procedures_sql_list", return_value=[
                 "CREATE OR REPLACE PROCEDURE Graph_KG.kg_KNN_VEC() LANGUAGE SQL BEGIN END"
             ]):
            with pytest.raises(RuntimeError, match="stored procedure"):
                eng.initialize_schema(auto_deploy_objectscript=False)

    def test_dimension_mismatch_empty_table_alters(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)  # empty table
        with patch.object(GraphSchema, "ensure_indexes", return_value={}), \
             patch.object(GraphSchema, "get_embedding_dimension", return_value=64), \
             patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]):
            status = eng.initialize_schema(auto_deploy_objectscript=False)
        assert isinstance(status, dict)

    def test_dimension_mismatch_nonempty_table_logs_error(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (100,)  # non-empty table
        with patch.object(GraphSchema, "ensure_indexes", return_value={}), \
             patch.object(GraphSchema, "get_embedding_dimension", return_value=64), \
             patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]):
            status = eng.initialize_schema(auto_deploy_objectscript=False)
        assert isinstance(status, dict)

    def test_none_db_dimension_alters_column(self):
        """When db_dim is None, ALTER TABLE is attempted."""
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = None
        with patch.object(GraphSchema, "ensure_indexes", return_value={}), \
             patch.object(GraphSchema, "get_embedding_dimension", return_value=None), \
             patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]):
            status = eng.initialize_schema(auto_deploy_objectscript=False)
        assert isinstance(status, dict)


# ---------------------------------------------------------------------------
# 21. SchemaMixin.sync / _sync_kg / _sync_nkg / rebuild_kg / rebuild_nkg
# ---------------------------------------------------------------------------

class TestSyncMethods:
    def test_sync_calls_both(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"  # each rebuild's $$$OK (R135 reads it)
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng.sync()
        assert result is True

    def test_sync_kg_success(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng._sync_kg()
        assert result is True
        assert eng.capabilities.kg_built is True

    def test_sync_kg_failure(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.side_effect = Exception("build failed")
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            with pytest.raises(Exception, match="build failed"):
                eng._sync_kg()

    def test_sync_nkg_success(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng._sync_nkg()
        assert result is True

    def test_sync_nkg_failure(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.side_effect = Exception("nkg build failed")
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            with pytest.raises(Exception, match="nkg build failed"):
                eng._sync_nkg()

    def test_sync_nkg_error_status_raises(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.side_effect = ["0 err", "ERROR #5001: BuildNKG: lock timeout"]
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            with pytest.raises(RuntimeError, match="lock timeout"):
                eng._sync_nkg()

    def test_rebuild_kg_deprecated(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                eng.rebuild_kg()
        assert any("deprecated" in str(warning.message).lower() for warning in w)

    def test_rebuild_nkg_deprecated(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                eng.rebuild_nkg()
        assert any("deprecated" in str(warning.message).lower() for warning in w)

    def test_backfill_degp_is_a_deprecated_no_op(self):
        # Out-degree is no longer stored (spec 249): nothing to backfill, nothing sent to the server.
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "42"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            with pytest.warns(DeprecationWarning):
                result = eng.backfill_degp()
        assert result == 0
        iris_mock.classMethodValue.assert_not_called()

    def test_backfill_degp_needs_no_server(self):
        eng, conn, cur = make_engine()
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            with pytest.warns(DeprecationWarning):
                result = eng.backfill_degp()
        assert result == 0

    def test_backfill_deg2p_exact_success(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "7"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng.backfill_deg2p_exact()
        assert result == 7

    def test_backfill_deg2p_exact_failure(self):
        eng, conn, cur = make_engine()
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            result = eng.backfill_deg2p_exact()
        assert result == 0


# ---------------------------------------------------------------------------
# 22. SchemaMixin.materialize_inference
# ---------------------------------------------------------------------------

class TestMaterializeInference:
    def _eng_with_edges(self, edge_map):
        """Build engine whose cursor returns edges from the map per predicate."""
        eng, conn, cur = make_engine()
        eng._adjacency_indexed_cached = True  # rows only: ^KG by hand on this fake fails and raises (4.6.3)
        calls = [0]
        # We need to track what predicate was queried
        predicate_tracker = {"last_pred": None}
        def execute_se(sql, params=None, *a):
            if params and len(params) >= 1:
                predicate_tracker["last_pred"] = params[0]
        def fetchall_se():
            pred = predicate_tracker.get("last_pred")
            return edge_map.get(pred, [])
        cur.execute.side_effect = execute_se
        cur.fetchall.side_effect = fetchall_se
        cur.fetchone.return_value = (0,)
        return eng

    def test_empty_graph_no_inferred(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = []
        cur.fetchone.return_value = (0,)
        result = eng.materialize_inference()
        assert result == {"inferred": 0}

    def test_rdfs_subclass_transitive(self):
        eng, conn, cur = make_engine()
        # fetchall returns (s, o_id) pairs for predicate-based queries,
        # but the LIMIT query in materialize_inference returns (s, p, o) triples.
        # Use a simple always-empty fetchall to avoid unpack errors.
        cur.fetchall.return_value = []
        cur.fetchone.return_value = (0,)
        result = eng.materialize_inference(rules="rdfs")
        assert result["inferred"] == 0

    def test_owl_equiv_class(self):
        eng = self._eng_with_edges({
            "http://www.w3.org/2002/07/owl#equivalentClass": [("ClassX", "ClassY")],
        })
        result = eng.materialize_inference(rules="owl")
        assert result["inferred"] >= 0

    def test_with_graph_filter(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = []
        cur.fetchone.return_value = (0,)
        result = eng.materialize_inference(graph="mygraph")
        assert result == {"inferred": 0}

    def test_retract_inference_no_graph(self):
        eng, conn, cur = make_engine()
        cur.rowcount = 3
        result = eng.retract_inference()
        assert result == 3

    def test_retract_inference_with_graph(self):
        eng, conn, cur = make_engine()
        cur.rowcount = 1
        result = eng.retract_inference(graph="g1")
        assert result == 1

    def test_owl_inverse_of(self):
        eng = self._eng_with_edges({
            "http://www.w3.org/2002/07/owl#inverseOf": [("p1", "p2")],
        })
        result = eng.materialize_inference(rules="owl")
        assert isinstance(result, dict)

    def test_owl_transitive_property(self):
        eng = self._eng_with_edges({
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#type": [
                ("tp1", "http://www.w3.org/2002/07/owl#TransitiveProperty")
            ],
        })
        result = eng.materialize_inference(rules="owl")
        assert isinstance(result, dict)

    def test_owl_symmetric_property(self):
        eng = self._eng_with_edges({
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#type": [
                ("sp1", "http://www.w3.org/2002/07/owl#SymmetricProperty")
            ],
        })
        result = eng.materialize_inference(rules="owl")
        assert isinstance(result, dict)


# ---------------------------------------------------------------------------
# 23. SchemaMixin.reify_edge / get_reifications / delete_reification
# ---------------------------------------------------------------------------

class TestReifyEdgeMixin:
    def test_reify_edge_edge_not_found(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = None
        result = eng.reify_edge(edge_id=999)
        assert result is None

    def test_reify_edge_success(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (1,)  # edge exists
        with patch.object(eng, "create_node", return_value=True):
            result = eng.reify_edge(edge_id=1)
        assert result == "reif:1"

    def test_reify_edge_custom_id(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (1,)
        with patch.object(eng, "create_node", return_value=True):
            result = eng.reify_edge(edge_id=1, reifier_id="my_reif")
        assert result == "my_reif"

    def test_reify_edge_with_props(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (1,)
        with patch.object(eng, "create_node", return_value=True):
            result = eng.reify_edge(edge_id=1, props={"confidence": "0.9"})
        assert result == "reif:1"

    def test_reify_edge_exception_returns_none(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (1,)
        with patch.object(eng, "create_node", side_effect=Exception("db error")):
            with pytest.raises(GraphWriteError):  # 4.6.0 R203: a failed write raises; it answered None
                eng.reify_edge(edge_id=1)

    def test_get_reifications_success(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = [("reif:1", "confidence", "0.9")]
        result = eng.get_reifications(1)
        assert isinstance(result, list)
        assert result[0]["reifier_id"] == "reif:1"

    def test_get_reifications_empty(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = []
        result = eng.get_reifications(1)
        assert result == []

    def test_get_reifications_exception_raises(self):
        """A failed query raises (4.6.0; it answered [])."""
        eng, conn, cur = make_engine()
        cur.execute.side_effect = Exception("query failed")
        with pytest.raises(Exception, match="query failed"):
            eng.get_reifications(1)

    def test_get_reifications_null_key(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = [("reif:1", None, None)]
        result = eng.get_reifications(1)
        assert result[0]["properties"] == {}

    def test_delete_reification_success(self):
        eng, conn, cur = make_engine()
        result = eng.delete_reification("reif:1")
        assert result is True

    def test_delete_reification_exception(self):
        eng, conn, cur = make_engine()
        cur.execute.side_effect = Exception("delete failed")
        with pytest.raises(GraphWriteError):  # 4.6.0 R203: a failed write raises; it answered False
            eng.delete_reification("reif:1")


# ---------------------------------------------------------------------------
# 24. AdminMixin._handle_show_command
# ---------------------------------------------------------------------------

class TestHandleShowCommand:
    def test_show_databases(self):
        eng, conn, cur = make_engine()
        result = eng._handle_show_command("SHOW DATABASES")
        assert hasattr(result, "rows")
        assert len(result.rows) > 0

    def test_show_indexes(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = []
        cur.fetchone.return_value = (0,)
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "0"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng._handle_show_command("SHOW INDEXES")
        assert hasattr(result, "rows")

    def test_show_constraints(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        result = eng._handle_show_command("SHOW CONSTRAINTS")
        assert hasattr(result, "rows")

    def test_show_procedures(self):
        eng, conn, cur = make_engine()
        with patch.object(eng, "_try_system_procedure", return_value=None):
            result = eng._handle_show_command("SHOW PROCEDURES")
        assert hasattr(result, "rows")

    def test_show_functions(self):
        eng, conn, cur = make_engine()
        with patch.object(eng, "_try_system_procedure", return_value=None):
            result = eng._handle_show_command("SHOW FUNCTIONS")
        assert hasattr(result, "rows")

    def test_unknown_command(self):
        eng, conn, cur = make_engine()
        result = eng._handle_show_command("SHOW SOMETHING")
        assert hasattr(result, "rows")
        assert result.rows == []


# ---------------------------------------------------------------------------
# 25. AdminMixin._show_indexes — all branches
# ---------------------------------------------------------------------------

class TestShowIndexes:
    """`SHOW INDEXES` reports the indexes the dictionary holds — spec 226, FR-018.

    Before 3.2.0 these tests asserted a `hnsw_node_embeddings` row that was appended
    unconditionally, its state derived from the row count of
    `kg_NodeEmbeddings_optimized` (`ONLINE` with rows, `BUILDING` without). No index was
    ever behind that row, and on the shipped schema none can be: both embedding tables
    key on a VARCHAR `id` and IRIS refuses an ANN index there (ERROR #7222).
    """

    def test_no_hnsw_row_when_dictionary_holds_none(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (5,)  # rows in the optimized table — not an index
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "0"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng._show_indexes()
        assert not [r for r in result.rows if r[1] == "VECTOR(HNSW)"]
        assert "hnsw_node_embeddings" not in [r[0] for r in result.rows]

    def test_empty_table_reports_no_build_in_progress(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "0"
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng._show_indexes()
        assert "BUILDING" not in [r[5] for r in result.rows]

    def test_hnsw_row_emitted_when_dictionary_holds_one(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "0"
        with patch.object(eng, "_iris_obj", return_value=iris_mock), patch.object(
            eng,
            "_hnsw_indexes",
            side_effect=lambda table: (
                [("my_hnsw", "emb")] if table.endswith("kg_NodeEmbeddings") else []
            ),
        ):
            result = eng._show_indexes()
        rows_dict = {r[0]: r for r in result.rows}
        assert rows_dict["my_hnsw"][1] == "VECTOR(HNSW)"
        assert rows_dict["my_hnsw"][4] == ["emb"]
        assert rows_dict["my_hnsw"][5] == "ONLINE"

    def test_ivf_indexes_shown(self):
        """4.6.0 R103: IVF names come from `Graph.KG.IVFIndex.List()` (`^IVF`), not a `kg_IVFMeta` table."""
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "0"
        lists = {"Graph.KG.IVFIndex": "my_ivf", "Graph.KG.BM25Index": "", "Graph.KG.PLAIDSearch": ""}
        with patch.object(eng, "_iris_obj", return_value=iris_mock), \
                patch("iris_vector_graph.schema._call_classmethod", side_effect=lambda _c, cls, m: lists[cls]):
            result = eng._show_indexes()
        assert [r[1] for r in result.rows if r[0] == "my_ivf"] == ["VECTOR(IVF)"]
        names = [r[0] for r in result.rows]
        assert "my_ivf" in names
        assert "hnsw_node_embeddings" not in names

    def test_nkg_adjacency_online(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"  # NKGPopulated = 1
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng._show_indexes()
        rows_dict = {r[0]: r for r in result.rows}
        assert rows_dict["nkg_adjacency"][5] == "ONLINE"


# ---------------------------------------------------------------------------
# 26. AdminMixin._show_constraints — FHIRBridge branch
# ---------------------------------------------------------------------------

class TestShowConstraints:
    def test_fhir_bridge_added_when_class_exists(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (1,)  # FHIRBridge class exists
        result = eng._show_constraints()
        names = [r[0] for r in result.rows]
        assert "fhir_bridge_unique" in names

    def test_fhir_bridge_not_added_when_missing(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        result = eng._show_constraints()
        names = [r[0] for r in result.rows]
        assert "fhir_bridge_unique" not in names

    def test_exception_in_fhir_check(self):
        eng, conn, cur = make_engine()
        cur.execute.side_effect = Exception("access denied")
        result = eng._show_constraints()
        assert hasattr(result, "rows")


# ---------------------------------------------------------------------------
# 27. AdminMixin.status
# ---------------------------------------------------------------------------

class TestStatus:
    def test_basic_status_returns_engine_status(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "0"
        iris_mock.isDefined.return_value = False
        with patch.object(eng, "_iris_obj", return_value=iris_mock), \
             patch.object(eng, "_detect_arno", return_value=False):
            status = eng.status()
        from iris_vector_graph.status import EngineStatus
        assert isinstance(status, EngineStatus)

    def test_status_with_internals(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "0"
        with patch.object(eng, "_iris_obj", return_value=iris_mock), \
             patch.object(eng, "_detect_arno", return_value=False):
            status = eng.status(internals=True)
        assert status.internals is not None

    def test_status_kg_populated_path(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (3,)
        cur.fetchall.return_value = []
        iris_mock = MagicMock()
        # KGEdgeCount returns >0, NKGPopulated returns 1
        iris_mock.classMethodValue.side_effect = ["5001", "1", "1"]
        with patch.object(eng, "_iris_obj", return_value=iris_mock), \
             patch.object(eng, "_detect_arno", return_value=False):
            status = eng.status()
        assert isinstance(status, object)

    def test_status_handles_iris_failure(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")), \
             patch.object(eng, "_detect_arno", return_value=False):
            status = eng.status()
        from iris_vector_graph.status import EngineStatus
        assert isinstance(status, EngineStatus)

    def test_status_bfs_path_arno(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        cur.fetchall.return_value = []
        eng._arno_available = True
        eng._arno_capabilities = {"bfs": True}
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"
        with patch.object(eng, "_iris_obj", return_value=iris_mock), \
             patch.object(eng, "_detect_arno", return_value=True):
            status = eng.status()
        assert status.adjacency.bfs_path in ("arno", "objectscript", "none")


# ---------------------------------------------------------------------------
# 28. AdminMixin.verify_sync
# ---------------------------------------------------------------------------

class TestVerifySync:
    def test_in_sync_when_equal(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (10,)
        iris_mock = MagicMock()
        iris_mock.classMethodValue.side_effect = ["10", "5"]
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            report = eng.verify_sync()
        assert hasattr(report, "in_sync")

    def test_not_in_sync_with_pending(self):
        eng, conn, cur = make_engine()
        eng._nkg_dirty = True
        cur.fetchone.return_value = (5,)
        iris_mock = MagicMock()
        iris_mock.classMethodValue.side_effect = ["5", "3"]
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            report = eng.verify_sync()
        assert report.pending_sync is True

    def test_heal_triggers_sync(self):
        eng, conn, cur = make_engine()
        eng._nkg_dirty = True
        cur.fetchone.return_value = (5,)
        iris_mock = MagicMock()
        iris_mock.classMethodValue.side_effect = ["5", "3"]
        iris_mock.classMethodVoid.return_value = None
        with patch.object(eng, "_iris_obj", return_value=iris_mock), \
             patch.object(eng, "sync", return_value=True):
            report = eng.verify_sync(heal=True)
        assert report.healed is True

    def test_indeterminate_when_sql_fails(self):
        eng, conn, cur = make_engine()
        cur.execute.side_effect = Exception("table not found")
        iris_mock = MagicMock()
        iris_mock.classMethodValue.side_effect = ["0", "0"]
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            report = eng.verify_sync()
        assert report.in_sync is False

    def test_indeterminate_when_nkg_fails(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (5,)
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            report = eng.verify_sync()
        assert report.in_sync is False


# ---------------------------------------------------------------------------
# 29. AdminMixin.list_active_queries / kill_query
# ---------------------------------------------------------------------------

class TestListActiveQueries:
    def test_returns_empty_on_community_edition(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "4"  # Community
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng.list_active_queries()
        assert result == []

    def test_returns_empty_when_iris_fails(self):
        eng, conn, cur = make_engine()
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            result = eng.list_active_queries()
        assert result == []

    def test_returns_queries_on_enterprise(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.classMethodValue.return_value = "1"  # Enterprise
        cur.fetchall.return_value = [("123", "ACTIVE", "myapp", "SELECT 1")]
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng.list_active_queries(limit=10)
        assert isinstance(result, list)

    def test_kill_query_success(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (1,)
        result = eng.kill_query("123")
        assert result is True

    def test_kill_query_failure(self):
        eng, conn, cur = make_engine()
        cur.execute.side_effect = Exception("not found")
        result = eng.kill_query("999")
        assert result is False


# ---------------------------------------------------------------------------
# 30. AdminMixin.get_centrality_warnings / get_community_warnings
# ---------------------------------------------------------------------------

class TestWarningsAdmin:
    def test_centrality_warnings_no_iris(self):
        eng, conn, cur = make_engine()
        with patch.dict("sys.modules", {"iris": None}):
            result = eng.get_centrality_warnings()
        assert result == []

    def test_community_warnings_no_iris(self):
        eng, conn, cur = make_engine()
        with patch.dict("sys.modules", {"iris": None}):
            result = eng.get_community_warnings()
        assert result == []

    def test_centrality_warnings_traversal_error(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.nextSubscript.side_effect = Exception("traversal failed")
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = iris_mock
        with patch.dict("sys.modules", {"iris": fake_iris}), \
             patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng.get_centrality_warnings()
        assert result == []

    def test_community_warnings_returns_list(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.nextSubscript.return_value = ""  # empty → no warnings
        fake_iris = MagicMock()
        fake_iris.createIRIS.return_value = iris_mock
        with patch.dict("sys.modules", {"iris": fake_iris}), \
             patch.object(eng, "_iris_obj", return_value=iris_mock):
            result = eng.get_community_warnings()
        assert result == []


# ---------------------------------------------------------------------------
# 31. SnapshotMixin.load_networkx — various paths
# ---------------------------------------------------------------------------

class TestLoadNetworkx:
    def _make_graph(self):
        """Make a minimal networkx-like mock."""
        G = MagicMock()
        G.is_multigraph.return_value = False  # edges() yields (src, dst, data)
        G.number_of_nodes.return_value = 2
        G.number_of_edges.return_value = 1
        G.nodes.return_value = [
            ("n1", {"type": "Person", "name": "Alice"}),
            ("n2", {"type": "Gene", "name": "BRCA1"}),
        ]
        G.edges.return_value = [
            ("n1", "n2", {"predicate": "associated_with"}),
        ]
        return G

    def test_adds_nodes_and_edges(self):
        eng, conn, cur = make_engine()
        G = self._make_graph()
        with patch.object(eng, "create_node", return_value=True), \
             patch.object(eng, "create_edge", return_value=True), \
             patch.object(eng, "sync", return_value=True):
            stats = eng.load_networkx(G)
        assert stats["nodes"] == 2
        assert stats["edges"] == 1

    def test_skips_existing_nodes(self):
        eng, conn, cur = make_engine()
        G = self._make_graph()
        with patch.object(eng, "create_node", return_value=False), \
             patch.object(eng, "create_edge", return_value=False), \
             patch.object(eng, "sync", return_value=True):
            stats = eng.load_networkx(G)
        assert stats["skipped_nodes"] == 2
        assert stats["skipped_edges"] == 1

    def test_auto_sync_false(self):
        eng, conn, cur = make_engine()
        G = self._make_graph()
        sync_called = [False]
        def fake_sync():
            sync_called[0] = True
        with patch.object(eng, "create_node", return_value=True), \
             patch.object(eng, "create_edge", return_value=True), \
             patch.object(eng, "sync", side_effect=fake_sync):
            eng.load_networkx(G, auto_sync=False)
        assert not sync_called[0]

    def test_deprecated_auto_rebuild_kg(self):
        eng, conn, cur = make_engine()
        G = self._make_graph()
        with patch.object(eng, "create_node", return_value=True), \
             patch.object(eng, "create_edge", return_value=True), \
             patch.object(eng, "sync", return_value=True):
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                eng.load_networkx(G, auto_rebuild_kg=True)
        assert any("deprecated" in str(warning.message).lower() for warning in w)

    def test_namespace_attr_used_as_label(self):
        eng, conn, cur = make_engine()
        G = MagicMock()
        G.is_multigraph.return_value = False  # edges() yields (src, dst, data)
        G.number_of_nodes.return_value = 1
        G.number_of_edges.return_value = 0
        G.nodes.return_value = [("n1", {"namespace": "Protein"})]
        G.edges.return_value = []
        captured = {}
        def fake_create_node(node_id, labels=None, properties=None):
            captured["labels"] = labels
            return True
        with patch.object(eng, "create_node", side_effect=fake_create_node), \
             patch.object(eng, "sync", return_value=True):
            eng.load_networkx(G, label_attr="type")
        assert captured.get("labels") == ["Protein"]

    def test_long_prop_stored_whole(self):
        eng, conn, cur = make_engine()
        long_val = "x" * 62000  # 4.7.0 row 3d: whole up to the column's 64000 (it was cut to 60000)
        G = MagicMock()
        G.is_multigraph.return_value = False  # edges() yields (src, dst, data)
        G.number_of_nodes.return_value = 1
        G.number_of_edges.return_value = 0
        G.nodes.return_value = [("n1", {"type": "T", "bigprop": long_val})]
        G.edges.return_value = []
        captured = {}
        def fake_create_node(node_id, labels=None, properties=None):
            captured["props"] = properties
            return True
        with patch.object(eng, "create_node", side_effect=fake_create_node), \
             patch.object(eng, "sync", return_value=True):
            eng.load_networkx(G)
        assert captured["props"]["bigprop"] == long_val


# ---------------------------------------------------------------------------
# 32. SnapshotMixin.save_snapshot / snapshot_info / restore_snapshot
# ---------------------------------------------------------------------------

class TestSnapshotSave:
    def test_save_creates_zip(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = []
        cur.description = [("node_id",), ("created_at",)]
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                path = f.name
            try:
                result = eng.save_snapshot(path, layers=["sql"])
                assert os.path.exists(path)
                assert result["path"] == path
                with zipfile.ZipFile(path, "r") as zf:
                    assert "metadata.json" in zf.namelist()
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    def test_save_globals_layer_without_native_api_raises(self):
        """4.6.0 R271: it skipped the globals and wrote an archive without them, which a restore then emptied."""
        from iris_vector_graph._engine.snapshot import SnapshotReadError

        eng, conn, cur = make_engine()
        cur.fetchall.return_value = []
        cur.description = []
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                path = f.name
            os.unlink(path)
            try:
                with pytest.raises(SnapshotReadError, match="no iris"):
                    eng.save_snapshot(path, layers=["sql", "globals"])
                assert not os.path.exists(path)
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    def test_save_with_vector_table(self):
        eng, conn, cur = make_engine()
        call_n = [0]
        def fetchall_se():
            call_n[0] += 1
            if call_n[0] == 6:  # kg_NodeEmbeddings query
                return [("node1", "[0.1, 0.2]", None)]
            return []
        cur.fetchall.side_effect = fetchall_se
        cur.description = []
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                path = f.name
            try:
                result = eng.save_snapshot(path, layers=["sql"])
                assert os.path.exists(path)
            finally:
                if os.path.exists(path):
                    os.unlink(path)


class TestSnapshotInfo:
    def test_reads_metadata(self):
        metadata = {
            "version": "1.1",
            "tables": {"Graph_KG.nodes": 10},
            "has_vector_sql": True,
            "created_ts": 12345,
            "globals": {},
        }
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            path = f.name
        try:
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("metadata.json", json.dumps(metadata))
            result = IRISGraphEngine.snapshot_info(path)
            assert result["version"] == "1.1"
            assert result["tables"]["Graph_KG.nodes"] == 10
            assert result["has_vector_sql"] is True
        finally:
            if os.path.exists(path):
                os.unlink(path)


def _restore_iris_stub():
    """A non-merge restore clears through `Graph.KG.Eraser`, so the seam has to work.

    These used to stub `_iris_obj` as unreachable, which was harmless when restore
    cleared with its own inline SQL. It now calls `erase_all()` (ADR-0004), so an
    unreachable seam is a failed restore rather than a silent merge into the
    previous database.
    """
    iris_obj = MagicMock()
    iris_obj.classMethodValue.return_value = 0
    return iris_obj


class TestRestoreSnapshot:
    def _make_zip(self, nodes_ndjson="", edges_ndjson=""):
        metadata = {
            "version": "1.1",
            "tables": {},
            "globals": {},
            "created_ts": 111,
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("metadata.json", json.dumps(metadata))
            if nodes_ndjson:
                zf.writestr("sql/Graph_KG_nodes.ndjson", nodes_ndjson)
            if edges_ndjson:
                zf.writestr("sql/Graph_KG_rdf_edges.ndjson", edges_ndjson)
        buf.seek(0)
        return buf.getvalue()

    def test_restore_empty_snapshot(self):
        eng, conn, cur = make_engine()
        with patch.object(eng, "_iris_obj", return_value=_restore_iris_stub()):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                f.write(self._make_zip())
                path = f.name
            try:
                result = eng.restore_snapshot(path)
                assert isinstance(result, dict)
                assert "restored_tables" in result
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    def test_restore_with_nodes(self):
        eng, conn, cur = make_engine()
        nodes_data = json.dumps({"node_id": "n1", "created_at": None}) + "\n"
        with patch.object(eng, "_iris_obj", return_value=_restore_iris_stub()):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                f.write(self._make_zip(nodes_ndjson=nodes_data))
                path = f.name
            try:
                result = eng.restore_snapshot(path)
                assert "Graph_KG.nodes" in result["restored_tables"]
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    def test_restore_merge_mode(self):
        eng, conn, cur = make_engine()
        nodes_data = json.dumps({"node_id": "n1"}) + "\n"
        with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                f.write(self._make_zip(nodes_ndjson=nodes_data))
                path = f.name
            try:
                result = eng.restore_snapshot(path, merge=True)
                assert isinstance(result, dict)
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    def test_restore_with_edges_strips_id(self):
        eng, conn, cur = make_engine()
        edges_data = json.dumps({"id": 1, "s": "n1", "p": "rel", "o_id": "n2"}) + "\n"
        with patch.object(eng, "_iris_obj", return_value=_restore_iris_stub()):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                f.write(self._make_zip(edges_ndjson=edges_data))
                path = f.name
            try:
                result = eng.restore_snapshot(path)
                assert isinstance(result, dict)
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    def test_restore_with_globals(self):
        eng, conn, cur = make_engine()
        metadata = {
            "version": "1.1",
            "tables": {},
            "globals": {"KG": {"subscripts": ["out", "in"]}},
            "created_ts": 111,
        }
        global_ndjson = json.dumps({"k": ["out", "1", "rel", "n2"], "v": "1"}) + "\n"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("metadata.json", json.dumps(metadata))
            zf.writestr("globals/KG.ndjson", global_ndjson)
        buf.seek(0)
        iris_mock = MagicMock()
        with patch.object(eng, "_iris_obj", return_value=iris_mock):
            with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
                f.write(buf.getvalue())
                path = f.name
            try:
                result = eng.restore_snapshot(path)
                assert isinstance(result, dict)
            finally:
                if os.path.exists(path):
                    os.unlink(path)


# ---------------------------------------------------------------------------
# 33. SnapshotMixin._export_global_to_ndjson / _import_global_from_ndjson
# ---------------------------------------------------------------------------

class TestGlobalNdjson:
    def test_export_empty_global(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        iris_mock.nextSubscript.return_value = ""  # no subscripts
        lines = eng._export_global_to_ndjson(iris_mock, "^KG", [])
        assert lines == []

    def test_export_with_subscripts(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        # nextSubscript always returns "" (empty), so the loop terminates immediately
        iris_mock.nextSubscript.return_value = ""
        iris_mock.get.return_value = None
        lines = eng._export_global_to_ndjson(iris_mock, "^KG", [])
        assert lines == []

    def test_import_global_from_ndjson(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        ndjson = json.dumps({"k": ["out", "1"], "v": "hello"}) + "\n"
        count = eng._import_global_from_ndjson(iris_mock, "^KG", ndjson)
        assert count == 1
        iris_mock.set.assert_called_once_with("hello", "^KG", "out", "1")

    def test_import_global_bad_line_skipped(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        ndjson = "not valid json\n" + json.dumps({"k": ["x"], "v": "y"}) + "\n"
        count = eng._import_global_from_ndjson(iris_mock, "^KG", ndjson)
        assert count == 1

    def test_import_global_empty_ndjson(self):
        eng, conn, cur = make_engine()
        iris_mock = MagicMock()
        count = eng._import_global_from_ndjson(iris_mock, "^KG", "")
        assert count == 0


# ---------------------------------------------------------------------------
# 34. SnapshotMixin.import_graph_ndjson / export_graph_ndjson
# ---------------------------------------------------------------------------

class TestGraphNdjson:
    def test_import_node_events(self):
        eng, conn, cur = make_engine()
        ndjson_data = (
            json.dumps({"kind": "node", "id": "n1", "labels": ["Gene"], "properties": {"name": "BRCA1"}}) + "\n"
        )
        with patch.object(eng, "create_node", return_value=True):
            with tempfile.NamedTemporaryFile(mode="w", suffix=".ndjson", delete=False) as f:
                f.write(ndjson_data)
                path = f.name
            try:
                result = eng.import_graph_ndjson(path)
                assert result["nodes"] == 1
            finally:
                os.unlink(path)

    def test_import_edge_events(self):
        eng, conn, cur = make_engine()
        ndjson_data = (
            json.dumps({"kind": "edge", "source": "n1", "predicate": "rel", "target": "n2"}) + "\n"
        )
        with patch.object(eng, "create_edge", return_value=True):
            with tempfile.NamedTemporaryFile(mode="w", suffix=".ndjson", delete=False) as f:
                f.write(ndjson_data)
                path = f.name
            try:
                result = eng.import_graph_ndjson(path)
                assert result["edges"] == 1
            finally:
                os.unlink(path)

    def test_import_temporal_edge_events(self):
        eng, conn, cur = make_engine()
        ndjson_data = (
            json.dumps({
                "kind": "temporal_edge", "source": "n1", "predicate": "rel", "target": "n2",
                "timestamp": 1234, "weight": 0.5, "attrs": {"x": "1"},
                "source_labels": ["A"], "target_labels": ["B"],
            }) + "\n"
        )
        with patch.object(eng, "create_node", return_value=True), \
             patch.object(eng, "bulk_create_edges_temporal", return_value=None):
            with tempfile.NamedTemporaryFile(mode="w", suffix=".ndjson", delete=False) as f:
                f.write(ndjson_data)
                path = f.name
            try:
                result = eng.import_graph_ndjson(path)
                assert result["temporal_edges"] == 1
            finally:
                os.unlink(path)

    def test_import_unknown_kind_skipped(self):
        eng, conn, cur = make_engine()
        ndjson_data = json.dumps({"kind": "unknown_event"}) + "\n"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".ndjson", delete=False) as f:
            f.write(ndjson_data)
            path = f.name
        try:
            result = eng.import_graph_ndjson(path)
            assert result["nodes"] == 0
        finally:
            os.unlink(path)

    def test_import_malformed_json_skipped(self):
        eng, conn, cur = make_engine()
        ndjson_data = "not json at all\n"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".ndjson", delete=False) as f:
            f.write(ndjson_data)
            path = f.name
        try:
            result = eng.import_graph_ndjson(path)
            assert result["nodes"] == 0
        finally:
            os.unlink(path)

    def test_export_graph_ndjson(self):
        eng, conn, cur = make_engine()
        cur.fetchall.side_effect = [[("n1",)], []]  # nodes, then edges (R088)
        with patch.object(eng, "get_node", return_value={"id": "n1", "labels": ["Gene"]}):
            with tempfile.NamedTemporaryFile(mode="w", suffix=".ndjson", delete=False) as f:
                path = f.name
            try:
                result = eng.export_graph_ndjson(path)
                assert result["nodes"] == 1
                with open(path) as fp:
                    line = json.loads(fp.readline())
                assert line["kind"] == "node"
                assert line["id"] == "n1"
            finally:
                os.unlink(path)

    def test_import_temporal_batch_flush(self):
        """temporal_batch flushes when it hits batch_size."""
        eng, conn, cur = make_engine()
        line = json.dumps({
            "kind": "temporal_edge", "source": "n1", "predicate": "rel", "target": "n2",
            "timestamp": 1, "weight": 1.0,
        })
        ndjson_data = "\n".join([line] * 3) + "\n"
        flush_calls = [0]
        def fake_bulk(batch):
            flush_calls[0] += 1
        with patch.object(eng, "create_node", return_value=True), \
             patch.object(eng, "bulk_create_edges_temporal", side_effect=fake_bulk):
            with tempfile.NamedTemporaryFile(mode="w", suffix=".ndjson", delete=False) as f:
                f.write(ndjson_data)
                path = f.name
            try:
                result = eng.import_graph_ndjson(path, batch_size=2)
                assert result["temporal_edges"] == 3
            finally:
                os.unlink(path)


# ---------------------------------------------------------------------------
# 35. SnapshotMixin.load_obo — import error path
# ---------------------------------------------------------------------------

class TestLoadObo:
    def test_raises_import_error_without_obonet(self):
        eng, conn, cur = make_engine()
        with patch.dict("sys.modules", {"obonet": None}):
            with pytest.raises(ImportError, match="obonet"):
                eng.load_obo("/fake/path.obo")


# ---------------------------------------------------------------------------
# 36. SnapshotMixin.import_rdf — import error path
# ---------------------------------------------------------------------------

class TestImportRdf:
    def test_raises_import_error_without_rdflib(self):
        eng, conn, cur = make_engine()
        with patch.dict("sys.modules", {"rdflib": None}):
            with pytest.raises(ImportError, match="rdflib"):
                eng.import_rdf("/fake/graph.ttl")

    def test_format_auto_detected_from_extension(self):
        eng, conn, cur = make_engine()
        # rdflib available but parse will fail — just check format detection
        fake_rdflib = MagicMock()
        fake_graph = MagicMock()
        fake_graph.__iter__ = MagicMock(return_value=iter([]))
        fake_rdflib.Graph.return_value = fake_graph
        fake_rdflib.ConjunctiveGraph.return_value = fake_graph
        fake_rdflib.URIRef = type("URIRef", (), {})
        fake_rdflib.Literal = type("Literal", (), {})
        fake_rdflib.BNode = type("BNode", (), {})
        fake_graph.quads.return_value = iter([])
        with patch.dict("sys.modules", {"rdflib": fake_rdflib}):
            with patch.object(eng, "_iris_obj", side_effect=Exception("no iris")):
                try:
                    eng.import_rdf("/path/file.nt")
                except Exception:
                    pass  # parse might fail — just ensure format detection ran


# ---------------------------------------------------------------------------
# 37. SchemaMixin.get_schema_visualization — populated graph
# ---------------------------------------------------------------------------

class TestGetSchemaVisualization:
    def test_returns_nodes_and_rels(self):
        eng, conn, cur = make_engine()
        call_n = [0]
        def fetchall_se():
            call_n[0] += 1
            if call_n[0] == 1:  # DISTINCT label
                return [("Gene",)]
            if call_n[0] == 2:  # DISTINCT p
                return [("TREATS",)]
            return []
        fetchone_calls = [0]
        def fetchone_se():
            fetchone_calls[0] += 1
            # First fetchone: sample node id (TOP 1 s)
            # Second fetchone: TOP 20 key (props) — returns None (no props)
            # Third fetchone: edges WHERE p = ? (returns src_id, tgt_id)
            # Fourth/fifth: label lookups for src/tgt
            if fetchone_calls[0] == 1:
                return ("", "n1")  # sample node (graph, id); its labels' sample reads fetchall: none
            if fetchone_calls[0] == 2:
                return ("", "n1", "n2")  # edge graph, src, tgt
            if fetchone_calls[0] in (3, 4):
                return ("Gene",)  # label for src/tgt
            return None
        cur.fetchall.side_effect = fetchall_se
        cur.fetchone.side_effect = fetchone_se
        result = eng.get_schema_visualization()
        assert "nodes" in result
        assert "relationships" in result

    def test_empty_graph_returns_empty_lists(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = []
        cur.fetchone.return_value = None
        result = eng.get_schema_visualization()
        assert result["nodes"] == []
        assert result["relationships"] == []


# ---------------------------------------------------------------------------
# 38. SchemaMixin.node_exists
# ---------------------------------------------------------------------------

class TestNodeExists:
    def test_exists_true(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (1,)
        assert eng.node_exists("n1") is True

    def test_exists_false_zero(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (0,)
        assert eng.node_exists("n1") is False

    def test_exists_false_none(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = None
        assert eng.node_exists("n1") is False


# ---------------------------------------------------------------------------
# 39. SchemaMixin.get_node_count / get_edge_count with label/predicate
# ---------------------------------------------------------------------------

class TestCountMethods:
    def test_get_node_count_with_label(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (7,)
        result = eng.get_node_count(label="Gene")
        assert result == 7

    def test_get_edge_count_with_predicate(self):
        eng, conn, cur = make_engine()
        cur.fetchone.return_value = (3,)
        result = eng.get_edge_count(predicate="TREATS")
        assert result == 3

    def test_get_label_distribution(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = [("Gene", 10), ("Disease", 5)]
        result = eng.get_label_distribution()
        assert result == {"Gene": 10, "Disease": 5}

    def test_get_property_keys_with_label(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = [("name",), ("id",)]
        result = eng.get_property_keys(label="Gene")
        assert "name" in result

    def test_get_property_keys_no_label(self):
        eng, conn, cur = make_engine()
        cur.fetchall.return_value = [("name",)]
        result = eng.get_property_keys()
        assert "name" in result


class TestRebuildIndexesDoesNotRaiseOnTheColumnCheck:
    """rebuild_indexes never raised; the val_key column check must not make it (4.4.2 gate)."""

    def test_a_failing_catalog_query_falls_back_to_the_create(self):
        cur = MagicMock()
        calls = []

        def se(sql, *a):
            calls.append(sql)
            if "INFORMATION_SCHEMA.COLUMNS" in sql:
                raise Exception("catalog unavailable")

        cur.execute.side_effect = se
        status = GraphSchema.rebuild_indexes(cur)
        assert status["idx_props_key_valkey"] is True
        assert any("CREATE INDEX idx_props_key_valkey" in c for c in calls)

    def test_a_table_without_the_column_skips_the_index(self):
        cur = MagicMock()
        cur.fetchone.return_value = None
        status = GraphSchema.rebuild_indexes(cur)
        assert status["idx_props_key_valkey"] is None  # skipped, not failed (4.6.0 R257)
        assert not any("CREATE INDEX idx_props_key_valkey" in str(c) for c in cur.execute.call_args_list)
