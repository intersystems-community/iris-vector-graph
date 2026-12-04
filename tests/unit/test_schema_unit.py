"""
Unit tests for _engine/schema.py covering uncovered branches:
- is_ready (success and failure)
- get_labels, get_relationship_types, get_node_count, get_edge_count
- get_label_distribution, get_property_keys, node_exists
- initialize_schema (basic path)
- get_schema_visualization
- sync, _sync_kg (success + failure), _sync_nkg (success + failure)
- rebuild_kg, rebuild_nkg (deprecated)
- backfill_degp, backfill_deg2p_exact
- materialize_inference (rdfs and owl)
- retract_inference
- reify_edge (success + failure)
- get_reifications (success + failure)
- delete_reification (success + failure)

No IRIS connection needed — mocks conn and cursor.
"""
import pytest

from iris_vector_graph import GraphWriteError
import warnings
from unittest.mock import MagicMock, patch, call
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.capabilities import IRISCapabilities


def _make_eng(dim=4):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.execute.return_value = None
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = (0,)
    cursor.description = []
    cursor.close.return_value = None
    cursor.rowcount = 0
    return IRISGraphEngine(conn, embedding_dimension=dim), conn, cursor


# ---------------------------------------------------------------------------
# is_ready
# ---------------------------------------------------------------------------

class TestIsReady:

    def test_ready_returns_true(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = (42,)
        assert eng.is_ready() is True

    def test_failure_returns_false(self):
        eng, conn, cursor = _make_eng()
        cursor.execute.side_effect = RuntimeError("table not found")
        assert eng.is_ready() is False


# ---------------------------------------------------------------------------
# get_labels / get_relationship_types / get_node_count / get_edge_count
# ---------------------------------------------------------------------------

class TestSchemaReaders:

    def test_get_labels_returns_list(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = [("Gene",), ("Disease",)]
        result = eng.get_labels()
        assert result == ["Gene", "Disease"]

    def test_get_relationship_types(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = [("TREATS",), ("CAUSES",)]
        result = eng.get_relationship_types()
        assert result == ["TREATS", "CAUSES"]

    def test_get_node_count_no_label(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = (99,)
        result = eng.get_node_count()
        assert result == 99

    def test_get_node_count_with_label(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = (7,)
        result = eng.get_node_count(label="Gene")
        assert result == 7

    def test_get_edge_count_no_predicate(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = (200,)
        result = eng.get_edge_count()
        assert result == 200

    def test_get_edge_count_with_predicate(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = (15,)
        result = eng.get_edge_count(predicate="TREATS")
        assert result == 15

    def test_get_label_distribution(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = [("Gene", 100), ("Disease", 50)]
        result = eng.get_label_distribution()
        assert result == {"Gene": 100, "Disease": 50}

    def test_get_property_keys_no_label(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = [("name",), ("description",)]
        result = eng.get_property_keys()
        assert "name" in result

    def test_get_property_keys_with_label(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = [("name",)]
        result = eng.get_property_keys(label="Gene")
        assert result == ["name"]

    def test_node_exists_true(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = (1,)
        assert eng.node_exists("n1") is True

    def test_node_exists_false(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = (0,)
        assert eng.node_exists("missing") is False

    def test_node_exists_none_row(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchone.return_value = None
        assert eng.node_exists("gone") is False


# ---------------------------------------------------------------------------
# get_schema_visualization
# ---------------------------------------------------------------------------

class TestGetSchemaVisualization:

    def test_empty_graph_returns_empty_nodes_rels(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = None
        result = eng.get_schema_visualization()
        assert result == {"nodes": [], "relationships": []}

    def test_with_labels_and_rel_types(self):
        eng, conn, cursor = _make_eng()
        call_seq = iter([
            [("Gene",)],              # DISTINCT labels
            [("Disease",)],           # DISTINCT rel types
            ("n1",),                  # TOP 1 sample for Gene label
            [("name",)],             # prop keys for Gene
            ("n1", "n2"),            # TOP 1 edge for TREATS
            ("Gene",),               # label for src
            ("Disease",),            # label for tgt
        ])
        cursor.fetchall.side_effect = lambda: (
            next(call_seq) if isinstance(next.__self__, type(call_seq)) else []
        )
        # Simpler: mock fetchall and fetchone separately
        cursor.fetchall.side_effect = None
        cursor.fetchone.side_effect = None
        cursor.fetchall.return_value = [("Gene",)]

        all_calls = iter([
            [("Gene",)],         # labels
            [("TREATS",)],       # rel types
            [("n1",)],           # the sampled node, in its graph
            [("n1", "name", "Alice"), ("n1", "age", "\x01N7")],  # its properties, read through CY_TYPED
        ])
        cursor.fetchall.side_effect = lambda: next(all_calls)

        fetchone_calls = iter([
            ("g1", "n1"),        # sample (graph, id) for Gene
            ("g1", "n1", "n2"),  # edge for TREATS, in its graph
            ("Gene",),           # src label
            ("Disease",),        # tgt label
        ])
        cursor.fetchone.side_effect = lambda: next(fetchone_calls)

        result = eng.get_schema_visualization()
        assert len(result["nodes"]) == 1
        assert result["nodes"][0]["name"] == "Gene"
        # 4.8.0: each property's type is its value's, not String for all
        assert result["nodes"][0]["properties"] == [{"name": "age", "type": "Long"}, {"name": "name", "type": "String"}]
        assert len(result["relationships"]) == 1
        # every read after the sample names the sampled node's or edge's graph
        scoped = [c.args for c in cursor.execute.call_args_list if "graph_id = ?" in c.args[0]]
        assert len(scoped) == 4 and all(args[1][0] == "g1" for args in scoped)


# ---------------------------------------------------------------------------
# sync / _sync_kg / _sync_nkg
# ---------------------------------------------------------------------------

class TestSync:

    def test_sync_calls_both_sync_methods(self):
        eng, conn, cursor = _make_eng()
        with patch.object(eng, "_sync_kg", return_value=True) as mock_kg:
            with patch.object(eng, "_sync_nkg", return_value=True) as mock_nkg:
                result = eng.sync()
        assert result is True
        mock_kg.assert_called_once()
        mock_nkg.assert_called_once()

    def test_sync_raises_if_kg_fails(self):
        # 4.6.0 R135: a failed rebuild raises; it used to answer False
        eng, conn, cursor = _make_eng()
        with patch.object(eng, "_sync_kg", side_effect=RuntimeError("Graph.KG.Traversal.BuildKG failed")):
            with patch.object(eng, "_sync_nkg", return_value=True):
                with pytest.raises(RuntimeError, match="BuildKG"):
                    eng.sync()

    def test_sync_kg_success(self):
        eng, conn, cursor = _make_eng()
        mock_iris = MagicMock()
        mock_iris.classMethodValue.return_value = "1"  # BuildKG's $$$OK
        with patch.object(eng, "_iris_obj", return_value=mock_iris):
            result = eng._sync_kg()
        assert result is True
        assert eng.capabilities.kg_built is True
        mock_iris.classMethodValue.assert_called_once_with("Graph.KG.Traversal", "BuildKG")

    def test_sync_kg_failure_raises(self):
        # _sync_kg calls BuildKG through _iris_obj(); patched there (DEBT entry 10).
        eng, conn, cursor = _make_eng()
        mock_iris = MagicMock()
        mock_iris.classMethodValue.side_effect = RuntimeError("BuildKG failed")
        with patch.object(eng, "_iris_obj", return_value=mock_iris):
            with pytest.raises(RuntimeError, match="BuildKG failed"):
                eng._sync_kg()
        mock_iris.classMethodValue.assert_called_once_with("Graph.KG.Traversal", "BuildKG")

    def test_sync_nkg_success(self):
        eng, conn, cursor = _make_eng()
        iris_obj = MagicMock()
        iris_obj.classMethodValue.side_effect = ["1", "100"]  # BuildNKG's $$$OK, Build2HopStats
        with patch.object(eng, "_iris_obj", return_value=iris_obj):
            with patch.object(eng, "_detect_arno", return_value=False):
                result = eng._sync_nkg()
        assert result is True

    def test_sync_nkg_failure_raises(self):
        eng, conn, cursor = _make_eng()
        iris_obj = MagicMock()
        iris_obj.classMethodValue.side_effect = RuntimeError("BuildNKG failed")
        with patch.object(eng, "_iris_obj", return_value=iris_obj):
            with patch.object(eng, "_detect_arno", return_value=False):
                with pytest.raises(RuntimeError, match="BuildNKG failed"):
                    eng._sync_nkg()


# ---------------------------------------------------------------------------
# rebuild_kg / rebuild_nkg (deprecated)
# ---------------------------------------------------------------------------

class TestDeprecatedSync:

    def test_rebuild_kg_warns_and_delegates(self):
        eng, conn, cursor = _make_eng()
        with patch.object(eng, "_sync_kg", return_value=True) as mock_kg:
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                result = eng.rebuild_kg()
        assert result is True
        assert any(issubclass(warning.category, DeprecationWarning) for warning in w)

    def test_rebuild_nkg_warns_and_delegates(self):
        eng, conn, cursor = _make_eng()
        with patch.object(eng, "_sync_nkg", return_value=True) as mock_nkg:
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                result = eng.rebuild_nkg()
        assert result is True
        assert any(issubclass(warning.category, DeprecationWarning) for warning in w)


# ---------------------------------------------------------------------------
# backfill_degp / backfill_deg2p_exact
# ---------------------------------------------------------------------------

class TestBackfillDeg:

    def test_backfill_degp_is_a_deprecated_no_op(self):
        """Out-degree is no longer stored (spec 249), so there is nothing to backfill: it warns, returns 0, and
        makes no server call. It used to return the count BackfillDegp wrote."""
        eng, conn, cursor = _make_eng()
        iris_obj = MagicMock()
        iris_obj.classMethodValue.return_value = "42"
        with patch.object(eng, "_iris_obj", return_value=iris_obj):
            with pytest.warns(DeprecationWarning, match="degp"):
                result = eng.backfill_degp()
        assert result == 0
        iris_obj.classMethodValue.assert_not_called()

    def test_backfill_degp_does_not_need_a_reachable_server(self):
        eng, conn, cursor = _make_eng()
        iris_obj = MagicMock()
        iris_obj.classMethodValue.side_effect = RuntimeError("class not found")
        with patch.object(eng, "_iris_obj", return_value=iris_obj):
            with pytest.warns(DeprecationWarning):
                result = eng.backfill_degp()
        assert result == 0

    def test_backfill_deg2p_exact_success(self):
        """Cover line 565."""
        eng, conn, cursor = _make_eng()
        iris_obj = MagicMock()
        iris_obj.classMethodValue.return_value = "100"
        with patch.object(eng, "_iris_obj", return_value=iris_obj):
            result = eng.backfill_deg2p_exact()
        assert result == 100

    def test_backfill_deg2p_exact_failure_returns_zero(self):
        eng, conn, cursor = _make_eng()
        iris_obj = MagicMock()
        iris_obj.classMethodValue.side_effect = RuntimeError("not deployed")
        with patch.object(eng, "_iris_obj", return_value=iris_obj):
            result = eng.backfill_deg2p_exact()
        assert result == 0


# ---------------------------------------------------------------------------
# materialize_inference
# ---------------------------------------------------------------------------

class TestMaterializeInference:

    def test_rdfs_rules_with_empty_graph(self):
        """Cover lines 603-614, 619-633, 636-637: rdfs path, empty DB."""
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = (0,)
        result = eng.materialize_inference(rules="rdfs")
        assert "inferred" in result
        assert result["inferred"] == 0

    def test_owl_rules_with_empty_graph(self):
        """Cover lines 693-726: owl extra rules."""
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = (0,)
        result = eng.materialize_inference(rules="owl")
        assert "inferred" in result

    def test_with_graph_filter(self):
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = (0,)
        result = eng.materialize_inference(rules="rdfs", graph="named_graph_1")
        assert "inferred" in result

    def test_inferred_edges_inserted(self):
        """Cover lines 648, 650-651: transitive closure and insertion."""
        eng, conn, cursor = _make_eng()
        # Provide subClassOf chain: A subClassOf B, B subClassOf C
        call_seq = iter([
            [("A", "B")],    # subclass_direct
            [("B", "C")],    # subprop_direct
            [],              # rdf_type_edges
            [],              # domain_edges
            [],              # range_edges
            [],              # all predicate edges
        ])
        cursor.fetchall.side_effect = lambda: next(call_seq)
        cursor.fetchone.return_value = (0,)  # _exists returns 0
        result = eng.materialize_inference(rules="rdfs")
        assert "inferred" in result


# ---------------------------------------------------------------------------
# retract_inference
# ---------------------------------------------------------------------------

class TestRetractInference:

    def test_retract_all(self):
        """Cover lines 735, 746-747."""
        eng, conn, cursor = _make_eng()
        cursor.rowcount = 5
        result = eng.retract_inference()
        assert result == 5

    def test_retract_with_graph(self):
        eng, conn, cursor = _make_eng()
        cursor.rowcount = 2
        result = eng.retract_inference(graph="named_graph_1")
        assert result == 2

    def test_commit_exception_raises(self):
        """4.6.0 R276: it was swallowed and the count returned for rows still there."""
        from iris_vector_graph.errors import GraphWriteError

        eng, conn, cursor = _make_eng()
        cursor.rowcount = 1
        # 4.7.0: the commit is IVG's own transaction's (the conftest's COMMIT on the cursor), not conn.commit()
        def execute(sql, *args):
            if sql == "COMMIT":
                raise RuntimeError("commit failed")

        cursor.execute.side_effect = execute
        with pytest.raises(GraphWriteError, match="retract_inference.*commit failed"):
            eng.retract_inference()


# ---------------------------------------------------------------------------
# reify_edge
# ---------------------------------------------------------------------------

class TestReifyEdge:

    def test_success_returns_reifier_id(self):
        """Cover lines 792-795."""
        eng, conn, cursor = _make_eng()
        result = eng.reify_edge(
            edge_id=42, reifier_id="reif_1", label="Reification",
            props={"confidence": "0.9"}
        )
        assert result == "reif_1"

    def test_sql_failure_returns_none(self):
        """Cover lines 818-820."""
        eng, conn, cursor = _make_eng()
        cursor.execute.side_effect = RuntimeError("no table")
        with pytest.raises(GraphWriteError):  # 4.6.0 R203: a failed write raises; it answered None
            eng.reify_edge(edge_id=99)


# ---------------------------------------------------------------------------
# get_reifications
# ---------------------------------------------------------------------------

class TestGetReifications:

    def test_success_returns_list(self):
        """Cover lines 800-817."""
        eng, conn, cursor = _make_eng()
        cursor.fetchall.return_value = [
            ("reif_1", "confidence", "0.9"),
            ("reif_1", "source", "pubmed"),
        ]
        result = eng.get_reifications(edge_id=42)
        assert len(result) == 1
        assert result[0]["reifier_id"] == "reif_1"
        assert result[0]["properties"]["confidence"] == "0.9"

    def test_failure_raises(self):
        """A failed query raises (4.6.0; it answered [])."""
        eng, conn, cursor = _make_eng()
        cursor.execute.side_effect = RuntimeError("table missing")
        with pytest.raises(RuntimeError, match="table missing"):
            eng.get_reifications(edge_id=99)


# ---------------------------------------------------------------------------
# delete_reification
# ---------------------------------------------------------------------------

class TestDeleteReification:

    def test_success_returns_true(self):
        """Cover lines 843-846."""
        eng, conn, cursor = _make_eng()
        result = eng.delete_reification("reif_1")
        assert result is True

    def test_failure_returns_false(self):
        eng, conn, cursor = _make_eng()
        cursor.execute.side_effect = RuntimeError("constraint")
        with pytest.raises(GraphWriteError):  # 4.6.0 R203: a failed write raises; it answered False
            eng.delete_reification("reif_1")
