"""4.9.0 item 4: the embedding width belongs to each graph, and ``initialize_schema(graph=...)`` checks a width only
against the tables that graph writes to.

A named graph's vectors go to routed tables of their own (spec 227: one table per ``(graph, model)`` pair, and an edge
route beside the node route, spec 230), each declared at its own width. The default graph's are the namespace's default
vector tables (``kg_NodeEmbeddings``, ``kg_NodeEmbeddings_optimized``, ``kg_EdgeEmbeddings``). Setup with
``graph="g"`` and a width therefore checks that width against graph ``g``'s routes for this engine's model, and neither
checks nor changes the default tables (it builds a missing one at the namespace's width, as 4.8.0 does for an engine
with no width). With ``graph`` left out, or the default graph named, setup is as in 4.8.0.

The live answers (three widths in one namespace, a known nearest neighbour each, each write path refused at the wrong
width, a 4.8.0 namespace upgraded) are in tests/e2e/test_490_width_per_graph_e2e.py.
"""

from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph._engine.embeddings import EmbeddingRoute
from iris_vector_graph.capabilities import IRISCapabilities
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.exceptions import EmbeddingIdentityConflict
from iris_vector_graph.routing import edge_route_table_name, route_table_name
from iris_vector_graph.schema import GraphSchema

G = "wpg_b"
NODE_ROUTE = route_table_name(G, None)
EDGE_ROUTE = edge_route_table_name(G, None)
OTHER_ROUTE = route_table_name(G, "model-five")
DEFAULTS_AT_3 = {"kg_NodeEmbeddings": 3, "kg_NodeEmbeddings_optimized": 3, "kg_EdgeEmbeddings": 3}


def _engine(dim, *, embedding_config=None):
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    eng.conn = MagicMock()
    eng._schema_prefix = "Graph_KG"
    eng._native_vec_available = False
    eng._embedding_function_available = False
    eng._arno_available = False
    eng._arno_capabilities = {}
    eng.embedding_dimension = dim
    eng.embedding_config = embedding_config
    eng.embedder = None
    eng._nkg_dirty = False
    eng.capabilities = IRISCapabilities()
    eng.vector_dtype = "DOUBLE"
    eng._iris_obj = MagicMock(side_effect=TypeError("not the driver's connection"))  # no Native API: no record
    return eng


class _Catalog:
    """The namespace a test describes: each table's declared width and row count, and the registry's routes. The
    engine's cursor answers ``SELECT COUNT(*) FROM <table>`` from ``rows``; every statement is recorded."""

    def __init__(self, widths, rows=None, routes=None):
        self.widths = dict(widths)
        self.rows = dict(rows or {})
        self.routes = dict(routes or {})  # (graph_id, model_key, kind) -> EmbeddingRoute
        self.sql = []
        self.route_reads = []

    def cursor(self):
        cur = MagicMock()
        cur.fetchall.return_value = []
        cur.description = []
        cur.fetchone.return_value = (0,)

        def execute(sql, params=None):
            self.sql.append(sql)
            if "COUNT(*)" in sql:
                table = sql.rsplit("FROM", 1)[-1].strip().split()[0].rsplit(".", 1)[-1]
                cur.fetchone.return_value = (self.rows.get(table, 0),)
            else:
                cur.fetchone.return_value = (0,)

        cur.execute.side_effect = execute
        return cur

    def width(self, cursor, table="Graph_KG.kg_NodeEmbeddings"):
        return self.widths.get(table.rsplit(".", 1)[-1])

    def read_route(self, eng, graph_id, model_key, kind="node"):
        self.route_reads.append((graph_id, model_key, kind))
        return True, self.routes.get((graph_id, model_key, kind))

    def altered(self):
        return [s for s in self.sql if s.startswith("ALTER TABLE") and "ALTER COLUMN emb" in s]


def _route(table, width, kind="node", graph=G, model_key=None):
    return EmbeddingRoute(graph_id=graph, model_key=model_key, table_name=table, dimension=width, kind=kind)


def _setup(eng, catalog, **kwargs):
    """Run setup over ``catalog``; return its status, the width the base DDL was built at (None: not built), and the
    spies on the default tables' width check and width migration."""
    eng.conn.cursor.side_effect = catalog.cursor
    ddl = MagicMock(return_value="")
    with patch.object(GraphSchema, "get_embedding_dimension", side_effect=catalog.width), \
         patch.object(GraphSchema, "get_base_schema_sql", ddl), \
         patch.object(GraphSchema, "ensure_indexes", return_value={}), \
         patch.object(GraphSchema, "get_procedures_sql_list", return_value=[]), \
         patch.object(GraphSchema, "bootstrap_kg_global", return_value=False), \
         patch("iris_vector_graph.migrations.kg_node_stores._table_exists",
               side_effect=lambda cursor, schema, name: name in catalog.widths), \
         patch.object(type(eng), "_read_route", autospec=True, side_effect=catalog.read_route), \
         patch.object(type(eng), "get_embedding_identity", autospec=True, return_value=None), \
         patch.object(type(eng), "_sync_recorded_dimension", autospec=True) as synced, \
         patch.object(type(eng), "_refuse_width_change", autospec=True,
                      side_effect=type(eng)._refuse_width_change) as refuse, \
         patch.object(type(eng), "_migrate_vector_dimensions", autospec=True, return_value={}) as migrate:
        try:
            status = eng.initialize_schema(auto_deploy_objectscript=False, **kwargs)
        finally:
            built = [c.kwargs["embedding_dimension"] for c in ddl.call_args_list]
            catalog.synced = [c.args[1:] for c in synced.call_args_list]
            catalog.refuse, catalog.migrate = refuse, migrate
    return status, (built[0] if built else None), refuse, migrate


class TestANamedGraphsWidth:
    def test_a_width_the_default_tables_disagree_with_sets_up_for_a_named_graph(self):
        """The 4.8.0 refusal (default tables at 3, an engine at 4) is not raised for graph wpg_b, whose vectors never
        go to the default tables; those are built at, and left at, their own width."""
        eng = _engine(4)
        cat = _Catalog(DEFAULTS_AT_3)
        status, built_at, refuse, migrate = _setup(eng, cat, graph=G)
        refuse.assert_not_called()
        migrate.assert_not_called()
        assert built_at == 3
        assert status["embedding_dimension"] == 3  # the default graph's width, kept
        assert status["graph_width"]["graph"] == G
        assert status["graph_width"]["configured"] == 4
        assert cat.altered() == []
        assert eng.embedding_dimension == 4

    def test_the_same_engine_without_a_graph_is_refused_as_in_4_8_0(self):
        eng = _engine(4)
        with pytest.raises(EmbeddingIdentityConflict, match="embedding_dimension is 4"):
            _setup(eng, _Catalog(DEFAULTS_AT_3))

    @pytest.mark.parametrize("default", ["", None])
    def test_the_default_graph_named_is_the_default_graph(self, default):
        eng = _engine(4)
        with pytest.raises(EmbeddingIdentityConflict, match="embedding_dimension is 4"):
            _setup(eng, _Catalog(DEFAULTS_AT_3), graph=default)

    def test_a_graph_route_at_the_engines_width_is_unchanged(self):
        eng = _engine(4)
        cat = _Catalog({**DEFAULTS_AT_3, NODE_ROUTE: 4, EDGE_ROUTE: 4}, rows={NODE_ROUTE: 2},
                       routes={(G, None, "node"): _route(NODE_ROUTE, 4),
                               (G, None, "edge"): _route(EDGE_ROUTE, 4, "edge")})
        status, _, _, _ = _setup(eng, cat, graph=G)
        gw = status["graph_width"]
        assert sorted(gw["unchanged"]) == sorted([f"Graph_KG.{NODE_ROUTE}", f"Graph_KG.{EDGE_ROUTE}"])
        assert gw["altered"] == [] and gw["needs_manual_migration"] == []
        assert cat.altered() == []

    def test_an_empty_route_at_another_width_is_refused_before_anything_is_written(self):
        eng = _engine(4)
        cat = _Catalog({**DEFAULTS_AT_3, NODE_ROUTE: 5}, routes={(G, None, "node"): _route(NODE_ROUTE, 5)})
        with pytest.raises(EmbeddingIdentityConflict) as info:
            _setup(eng, cat, graph=G)
        err = info.value
        assert err.table_name == NODE_ROUTE
        assert err.graph_id == G
        assert "embedding_dimension is 4" in str(err)
        assert "VECTOR(DOUBLE, 5)" in str(err)
        assert f"initialize_schema(graph={G!r}, rewidth=True)" in str(err)
        assert cat.altered() == []
        assert not any(s.startswith("CREATE") for s in cat.sql)

    def test_rewidth_re_declares_only_the_graphs_empty_route_and_its_registry_row(self):
        eng = _engine(4)
        cat = _Catalog({**DEFAULTS_AT_3, NODE_ROUTE: 5}, routes={(G, None, "node"): _route(NODE_ROUTE, 5)})
        with patch.object(type(eng), "invalidate_route_cache", autospec=True) as forget:
            status, built_at, refuse, migrate = _setup(eng, cat, graph=G, rewidth=True)
        assert cat.altered() == [f"ALTER TABLE Graph_KG.{NODE_ROUTE} ALTER COLUMN emb VECTOR(DOUBLE, 4)"]
        assert cat.synced == [(NODE_ROUTE, 4)]
        assert status["graph_width"]["altered"] == [f"Graph_KG.{NODE_ROUTE}"]
        forget.assert_any_call(eng, G)
        refuse.assert_not_called()  # the default tables: neither checked nor changed
        migrate.assert_not_called()
        assert built_at == 3

    def test_a_route_holding_vectors_at_another_width_is_listed_and_left(self):
        """As the default tables are (4.7.0): a populated column is never re-declared, and without rewidth it is
        listed in needs_manual_migration; its writes at the engine's width are refused at the write."""
        eng = _engine(4)
        cat = _Catalog({**DEFAULTS_AT_3, NODE_ROUTE: 5}, rows={NODE_ROUTE: 3},
                       routes={(G, None, "node"): _route(NODE_ROUTE, 5)})
        status, _, _, _ = _setup(eng, cat, graph=G)
        assert status["graph_width"]["needs_manual_migration"] == [f"Graph_KG.{NODE_ROUTE}"]
        assert cat.altered() == []
        assert any(f"Graph_KG.{NODE_ROUTE}" in w and "5" in w for w in status["warnings"])

    def test_a_route_holding_vectors_is_refused_with_rewidth(self):
        eng = _engine(4)
        cat = _Catalog({**DEFAULTS_AT_3, NODE_ROUTE: 5}, rows={NODE_ROUTE: 3},
                       routes={(G, None, "node"): _route(NODE_ROUTE, 5)})
        with pytest.raises(EmbeddingIdentityConflict, match="holds 3 vectors"):
            _setup(eng, cat, graph=G, rewidth=True)
        assert cat.altered() == []

    def test_only_this_engines_model_routes_are_read(self):
        """Another model's route in the same graph is another width's business (spec 227: one table per pair)."""
        eng = _engine(4, embedding_config="model-four")
        other = _route(OTHER_ROUTE, 5, model_key="model-five")
        cat = _Catalog({**DEFAULTS_AT_3, OTHER_ROUTE: 5}, routes={(G, "model-five", "node"): other})
        status, _, _, _ = _setup(eng, cat, graph=G)
        assert {key for _, key, _ in cat.route_reads} == {"model-four"}
        assert {g for g, _, _ in cat.route_reads} == {G}
        assert {k for _, _, k in cat.route_reads} == {"node", "edge"}
        assert status["graph_width"]["unchanged"] == []
        assert cat.altered() == []

    def test_a_named_graphs_engine_claims_no_default_table_for_its_model(self):
        """The default tables are the default graph's: an engine declaring a model for graph wpg_b records nothing on
        them (it would name its model as theirs), and the default graph's own engine still does."""
        eng = _engine(4, embedding_config="model-four")
        with patch.object(type(eng), "set_embedding_identity", autospec=True) as claimed:
            _setup(eng, _Catalog(DEFAULTS_AT_3), graph=G)
        claimed.assert_not_called()

        own = _engine(3, embedding_config="model-three")
        with patch.object(type(own), "set_embedding_identity", autospec=True) as claimed:
            _setup(own, _Catalog(DEFAULTS_AT_3))
        assert {c.args[2] for c in claimed.call_args_list} == set(DEFAULTS_AT_3)

    def test_a_graph_with_no_width_keeps_every_width_as_4_8_0(self):
        eng = _engine(None)
        cat = _Catalog({**DEFAULTS_AT_3, NODE_ROUTE: 5}, routes={(G, None, "node"): _route(NODE_ROUTE, 5)})
        status, built_at, refuse, migrate = _setup(eng, cat, graph=G)
        refuse.assert_not_called()
        migrate.assert_not_called()
        assert built_at == 3
        assert status["graph_width"] is None
        assert cat.altered() == []

    def test_graph_must_be_a_string(self):
        eng = _engine(4)
        with pytest.raises(TypeError, match="graph"):
            _setup(eng, _Catalog(DEFAULTS_AT_3), graph=7)


class TestTheDryRun:
    def test_it_plans_the_graphs_routes_and_not_the_default_tables(self):
        eng = _engine(4)
        cat = _Catalog({**DEFAULTS_AT_3, NODE_ROUTE: 5, EDGE_ROUTE: 4},
                       routes={(G, None, "node"): _route(NODE_ROUTE, 5),
                               (G, None, "edge"): _route(EDGE_ROUTE, 4, "edge")})
        eng.conn.cursor.side_effect = cat.cursor
        with patch.object(GraphSchema, "get_embedding_dimension", side_effect=cat.width), \
             patch.object(type(eng), "_read_route", autospec=True, side_effect=cat.read_route), \
             patch.object(type(eng), "_plan_setup", autospec=True, return_value={}), \
             patch("iris_vector_graph._engine.legacy.copy_grants", return_value=[]), \
             patch("iris_vector_graph._engine.legacy.copy_ledger_history", return_value={}), \
             patch.object(type(eng), "_ledger_seal_plan", return_value=None), \
             patch.object(type(eng), "_vector_column_actions", autospec=True) as default_tables:
            status = eng.initialize_schema(auto_deploy_objectscript=False, dry_run=True, graph=G)
        default_tables.assert_not_called()
        plan = status["embedding_dimension"]
        assert plan["graph"] == G
        assert plan["configured"] == 4
        assert plan["needs_rewidth"] == [f"Graph_KG.{NODE_ROUTE}"]
        assert plan["unchanged"] == [f"Graph_KG.{EDGE_ROUTE}"]
        assert cat.altered() == []
