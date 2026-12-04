"""4.8.0: ``initialize_schema()`` on an engine built without ``embedding_dimension`` keeps the namespace's width.

Found by a LlamaIndex property-graph store built on IVG: a second store in the same namespace, for a model of another
width, raised ``EmbeddingIdentityConflict`` at setup. Its vectors would have gone to a table of their own, at their
own width (spec 227, ``_route_for_write``); the refusal was setup's 4.7.0 check (``_refuse_width_change``) of the
namespace's default vector tables (``kg_NodeEmbeddings``, ``kg_NodeEmbeddings_optimized``, ``kg_EdgeEmbeddings``),
which a named graph's vectors never touch, against the engine's ``embedding_dimension``.

With no width (``embedding_dimension=None``) setup now neither checks nor changes those tables' widths: it builds what
is missing at the width ``kg_NodeEmbeddings`` (else the first default vector table there is) declares, or at
``DEFAULT_EMBEDDING_DIMENSION`` (768) on a namespace that has none. The engine keeps no width of its own, so it reads
the namespace's when it needs one, as before. With a width, setup behaves as in 4.7.0.
"""

from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph.capabilities import IRISCapabilities
from iris_vector_graph.constants import DEFAULT_EMBEDDING_DIMENSION
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.exceptions import EmbeddingIdentityConflict
from iris_vector_graph.schema import GraphSchema


def _engine(dim):
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    conn = MagicMock()
    cur = MagicMock()
    cur.fetchall.return_value = []
    cur.fetchone.return_value = (0,)  # every vector table empty
    cur.description = []
    conn.cursor.return_value = cur
    eng.conn = conn
    eng._schema_prefix = "Graph_KG"
    eng._native_vec_available = False
    eng._embedding_function_available = False
    eng._arno_available = False
    eng._arno_capabilities = {}
    eng.embedding_dimension = dim
    eng._nkg_dirty = False
    eng.capabilities = IRISCapabilities()
    eng.vector_dtype = "DOUBLE"
    eng._iris_obj = MagicMock(side_effect=TypeError("not the driver's connection"))  # no Native API: no record
    return eng


def _widths(declared):
    """``GraphSchema.get_embedding_dimension`` answering ``declared[table short name]`` (None: no such table)."""
    return lambda cursor, table="Graph_KG.kg_NodeEmbeddings": declared.get(table.rsplit(".", 1)[-1])


def _setup(eng, declared):
    """Run setup with the catalog answering ``declared``; return its status, the width the base DDL was built at, and
    the spies on the width check and the width migration."""
    ddl = MagicMock(return_value="")
    with patch.object(GraphSchema, "get_embedding_dimension", side_effect=_widths(declared)), \
         patch.object(GraphSchema, "get_base_schema_sql", ddl), \
         patch.object(GraphSchema, "ensure_indexes", return_value={}), \
         patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]), \
         patch.object(GraphSchema, "bootstrap_kg_global", return_value=False), \
         patch.object(type(eng), "_vector_column_actions", autospec=True,
                      side_effect=lambda self, cursor, dim, rewidth: iter(
                          [(f"Graph_KG.{t}", "rewidth" if w != dim else "unchanged", w, 0)
                           for t, w in declared.items() if w is not None])), \
         patch.object(type(eng), "_migrate_vector_dimensions", autospec=True, return_value={}) as migrate:
        status = eng.initialize_schema(auto_deploy_objectscript=False)
    [call] = ddl.call_args_list
    return status, call.kwargs["embedding_dimension"], migrate


AT_3 = {"kg_NodeEmbeddings": 3, "kg_NodeEmbeddings_optimized": 3, "kg_EdgeEmbeddings": 3}


class TestNoWidth:
    def test_setup_keeps_the_namespaces_width_and_checks_nothing(self):
        eng = _engine(None)
        with patch.object(type(eng), "_refuse_width_change", autospec=True) as refuse:
            status, built_at, migrate = _setup(eng, AT_3)
        refuse.assert_not_called()
        migrate.assert_not_called()
        assert built_at == 3
        assert status["embedding_dimension"] == 3

    def test_the_engine_keeps_no_width_of_its_own(self):
        eng = _engine(None)
        _setup(eng, AT_3)
        assert eng.embedding_dimension is None

    def test_tables_at_different_widths_are_each_left_as_they_are(self):
        eng = _engine(None)
        status, built_at, migrate = _setup(eng, {"kg_NodeEmbeddings": 3, "kg_EdgeEmbeddings": 5})
        migrate.assert_not_called()
        assert built_at == 3  # kg_NodeEmbeddings's

    def test_without_kg_node_embeddings_the_first_default_vector_table_there_decides(self):
        eng = _engine(None)
        _, built_at, _ = _setup(eng, {"kg_EdgeEmbeddings": 5})
        assert built_at == 5

    def test_a_fresh_namespace_is_built_at_the_default_width(self):
        eng = _engine(None)
        status, built_at, migrate = _setup(eng, {})
        assert built_at == DEFAULT_EMBEDDING_DIMENSION == 768
        assert status["embedding_dimension"] == 768
        migrate.assert_not_called()

    def test_a_namespace_recorded_under_another_schema_still_refuses_first(self):
        """4.6.0 R173's order (tests/unit/test_460_r173_refusal_order.py) holds for an engine with no width."""
        from iris_vector_graph.schema_name import IVGSchemaError

        eng = _engine(None)
        native = MagicMock()
        eng._iris_obj = MagicMock(return_value=native)
        with patch("iris_vector_graph.schema_name.read_record", return_value="RAG"), \
             patch("iris_vector_graph.schema_name.native_namespace", return_value="NS"):
            with pytest.raises(IVGSchemaError):
                eng.initialize_schema(auto_deploy_objectscript=False)
        eng.conn.cursor.assert_not_called()


class TestAWidthGiven:
    def test_a_width_the_tables_disagree_with_is_still_refused(self):
        eng = _engine(4)
        with pytest.raises(EmbeddingIdentityConflict, match="embedding_dimension is 4"):
            _setup(eng, AT_3)

    def test_the_tables_width_given_runs_the_check_and_the_migration(self):
        eng = _engine(3)
        with patch.object(type(eng), "_refuse_width_change", autospec=True) as refuse:
            status, built_at, migrate = _setup(eng, AT_3)
        refuse.assert_called_once()
        assert refuse.call_args.args[2] == 3
        migrate.assert_called_once()
        assert migrate.call_args.args[2] == 3
        assert built_at == 3
        assert eng.embedding_dimension == 3
