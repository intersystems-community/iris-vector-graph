"""SHACL Core validation mixin for IRISGraphEngine.

Validates IVG graph data against W3C SHACL (Shapes Constraint Language) shapes
using PySHACL. No JVM required — pure Python validation.

Requires: pip install 'iris-vector-graph[rdf]'   (rdflib + pyshacl >= 0.25.0)

Public API (added to IRISGraphEngine via ShaclMixin):

    validate_shacl(shapes_source, node_ids, hierarchy_graphs) → ValidationReport
        Validate the data graph against SHACL Core shapes. shapes_source accepts:
          - file path (Turtle or JSON-LD shapes file)
          - HTTP/HTTPS URL (fetched at call time; IOError on 4xx/5xx)
          - Turtle/JSON-LD string
          - rdflib.Graph object
        node_ids scopes validation to specific focus nodes (memory-efficient).
        hierarchy_graphs names the graphs the rdfs:subClassOf hierarchy is read
        from (None: every graph).

Data classes:

    ValidationReport(conforms: bool, violations: List[Violation])
        .to_dict()   → JSON-serializable dict
        bool(report) → True if conforms

    Violation(focus_node, shape, message, severity, path, value)
        severity is one of "Violation", "Warning", "Info"
        .to_dict()   → JSON-serializable dict

Supports all SHACL Core constraint components: sh:minCount, sh:maxCount,
sh:datatype, sh:nodeKind, sh:pattern, sh:in, sh:class, sh:node, sh:property,
sh:or, sh:and, sh:not, sh:xone, and cardinality/range constraints.

See: docs/SEMANTIC_LAYER.md for shape writing guide and ingestion patterns.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

if TYPE_CHECKING:  # `rdflib` is an optional extra — annotation only, never imported
    import rdflib

logger = logging.getLogger(__name__)

_SHACL_NS = "http://www.w3.org/ns/shacl#"


@dataclass
class Violation:
    """A single SHACL constraint failure."""
    focus_node: str
    shape: str
    message: str
    severity: str  # "Violation" | "Warning" | "Info"
    path: Optional[str] = None
    value: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "focus_node": self.focus_node,
            "shape": self.shape,
            "message": self.message,
            "severity": self.severity,
            "path": self.path,
            "value": self.value,
        }


@dataclass
class ValidationReport:
    """Result of engine.validate_shacl()."""
    conforms: bool
    violations: List[Violation] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.conforms

    def to_dict(self) -> Dict[str, Any]:
        return {
            "conforms": self.conforms,
            "violations": [v.to_dict() for v in self.violations],
        }


def _require_rdflib():
    try:
        import rdflib
        return rdflib
    except ImportError as e:
        raise ImportError(
            "rdflib is required for SHACL validation. "
            "Install with: pip install 'iris-vector-graph[rdf]'"
        ) from e


def _require_pyshacl():
    try:
        import pyshacl
        return pyshacl
    except ImportError as e:
        raise ImportError(
            "pyshacl is required for SHACL validation. "
            "Install with: pip install 'iris-vector-graph[rdf]'"
        ) from e


def _load_shapes_graph(shapes_source) -> "rdflib.Graph":
    """Load a shapes graph from file path, URL, string, or rdflib Graph."""
    rdflib = _require_rdflib()
    from rdflib import Graph as RDFGraph

    # Already an rdflib Graph
    if hasattr(shapes_source, "triples"):
        return shapes_source

    if not isinstance(shapes_source, str):
        raise ValueError(
            f"shapes_source must be a file path, URL, Turtle string, or rdflib.Graph. "
            f"Got: {type(shapes_source)}"
        )

    # HTTP/HTTPS URL
    if shapes_source.startswith(("http://", "https://")):
        import urllib.request
        import urllib.error
        try:
            with urllib.request.urlopen(shapes_source, timeout=30) as resp:
                content = resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            raise IOError(f"Could not fetch shapes from {shapes_source}: HTTP {e.code}") from e
        except urllib.error.URLError as e:
            raise IOError(f"Could not fetch shapes from {shapes_source}: {e.reason}") from e
        g = RDFGraph()
        g.parse(data=content, format="turtle")
        return g

    # File path
    import os
    if os.path.exists(shapes_source):
        g = RDFGraph()
        g.parse(shapes_source)
        return g

    # Inline Turtle/JSON-LD string
    g = RDFGraph()
    fmt = "json-ld" if shapes_source.strip().startswith("{") else "turtle"
    g.parse(data=shapes_source, format=fmt)
    return g


def _parse_shacl_report(report_graph, conforms: bool) -> ValidationReport:
    """Parse a pyshacl validation report graph into ValidationReport."""
    try:
        from rdflib import URIRef
        from rdflib.namespace import RDF
    except ImportError:
        return ValidationReport(conforms=conforms)

    SH = "http://www.w3.org/ns/shacl#"
    SH_ValidationResult = URIRef(SH + "ValidationResult")
    SH_focusNode = URIRef(SH + "focusNode")
    SH_sourceShape = URIRef(SH + "sourceShape")
    SH_resultMessage = URIRef(SH + "resultMessage")
    SH_resultSeverity = URIRef(SH + "resultSeverity")
    SH_resultPath = URIRef(SH + "resultPath")
    SH_value = URIRef(SH + "value")
    SH_Violation = URIRef(SH + "Violation")
    SH_Warning = URIRef(SH + "Warning")
    SH_Info = URIRef(SH + "Info")

    _severity_map = {
        str(SH_Violation): "Violation",
        str(SH_Warning): "Warning",
        str(SH_Info): "Info",
    }

    violations = []
    for result_node in report_graph.subjects(RDF.type, SH_ValidationResult):
        focus = next(report_graph.objects(result_node, SH_focusNode), None)
        shape = next(report_graph.objects(result_node, SH_sourceShape), None)
        message = next(report_graph.objects(result_node, SH_resultMessage), None)
        severity_uri = next(report_graph.objects(result_node, SH_resultSeverity), None)
        path = next(report_graph.objects(result_node, SH_resultPath), None)
        value = next(report_graph.objects(result_node, SH_value), None)

        sev_str = _severity_map.get(str(severity_uri) if severity_uri else "", "Violation")

        violations.append(Violation(
            focus_node=str(focus) if focus else "",
            shape=str(shape) if shape else "",
            message=str(message) if message else "",
            severity=sev_str,
            path=str(path) if path else None,
            value=str(value) if value else None,
        ))

    return ValidationReport(conforms=conforms, violations=violations)


class ShaclMixin:
    """SHACL Core validation capabilities for IRISGraphEngine."""

    def validate_shacl(
        self,
        shapes_source,
        node_ids: Optional[List[str]] = None,
        hierarchy_graphs: Optional[List[str]] = None,
    ) -> ValidationReport:
        """Validate the labels, properties and edges of every graph (or only ``node_ids``) against SHACL
        Core shapes with ``pyshacl``, without inference; reads only and returns a ``ValidationReport``.

        Args:
            shapes_source: One of:
                - File path string (Turtle or JSON-LD shapes file)
                - HTTP/HTTPS URL to published SHACL shapes
                - Turtle/JSON-LD string
                - rdflib.Graph object
            node_ids: If provided, only validate these focus nodes (loads only
                their triples into the data graph for memory efficiency). The
                ``rdfs:subClassOf`` edges of the hierarchy graphs are read as
                well, so a shape on a class applies to the nodes of its subclasses.
            hierarchy_graphs: The graphs the class hierarchy (the
                ``rdfs:subClassOf`` edges that ``sh:targetClass`` and
                ``sh:class`` follow) is read from: graph ids, ``""`` for the
                default graph. None (the default) is every graph. When given,
                the ``rdfs:subClassOf`` edges of other graphs are left out of
                the data checked, and an empty list follows no hierarchy.

        Returns:
            ValidationReport with conforms flag and list of Violation objects.

        Raises:
            ImportError: If pyshacl or rdflib are not installed.
            IOError: If shapes URL is unreachable.
            TypeError: If ``hierarchy_graphs`` is not a list of graph ids.
            CouldNotValidateError: With ``node_ids`` or ``hierarchy_graphs``,
                when the hierarchy graphs hold more than 10,000
                ``rdfs:subClassOf`` edges (``reason="hierarchy_too_large"``);
                nothing is validated with part of the hierarchy.
        """
        from iris_vector_graph._engine import _rdf_utils

        graphs = _rdf_utils.normalize_hierarchy_graphs(hierarchy_graphs)
        _require_rdflib()
        pyshacl = _require_pyshacl()

        shapes_graph = _load_shapes_graph(shapes_source)
        data_graph = _rdf_utils._build_rdflib_graph(self.conn, node_ids=node_ids, schema=self._ivg_schema)
        # The whole graph already holds every rdfs:subClassOf edge. node_ids reads only those nodes, so the class
        # hierarchy is read too and added to the data graph (the graph pyshacl's ont_graph would be mixed into, without
        # the copy it makes of it): SHACL targets a class's instances through rdf:type/rdfs:subClassOf*, and without
        # the hierarchy a subclass instance passed a superclass's shape. With hierarchy_graphs the edges the data read
        # brought in, from any graph, are taken out first and the named graphs' edges put in: pyshacl validates the
        # union of the graphs, so an edge left in would apply to every graph.
        if graphs is not None:
            from rdflib.namespace import RDFS

            hierarchy = self._shacl_class_hierarchy(graphs)
            data_graph.remove((None, RDFS.subClassOf, None))
            for triple in hierarchy:
                data_graph.add(triple)
        elif node_ids:
            for triple in self._shacl_class_hierarchy():
                data_graph.add(triple)

        conforms, report_graph, _ = pyshacl.validate(
            data_graph,
            shacl_graph=shapes_graph,
            inference="none",
            abort_on_first=False,
        )

        return _parse_shacl_report(report_graph, bool(conforms))

    def _shacl_class_hierarchy(self, graphs=None):
        """The ``rdfs:subClassOf`` edges of every graph (or of ``graphs``) as an rdflib Graph, mapped to IRIs as the
        export maps them."""
        from rdflib import Graph as RDFGraph
        from rdflib import URIRef
        from rdflib.namespace import RDFS

        from iris_vector_graph._engine import _rdf_utils

        limit = _rdf_utils.HIERARCHY_LIMIT
        rows = _rdf_utils.read_class_hierarchy(self.conn, self._ivg_schema, limit, graphs)
        if len(rows) > limit:
            raise _rdf_utils.hierarchy_too_large(limit, "nothing was validated", graphs)
        ont = RDFGraph()
        for s, o, _g in rows:
            ont.add((URIRef(_rdf_utils._mint_iri(s)), RDFS.subClassOf, URIRef(_rdf_utils._mint_iri(o))))
        return ont
