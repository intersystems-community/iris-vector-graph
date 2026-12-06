"""Shapes registered on a ledger (spec 265 story 5, FR-027, FR-034).

A shape is a record of the ledger's own graph state: a node with id ``ivg:shape:<name>`` and label ``IvgShape``,
whose properties hold the shape's text (``turtle``), its text format (``format``), its name (``name``), whether it
tolerates unreadable items (``allow_unreadable``, ``"true"`` or ``"false"``) and, when it was registered with them, the
graphs its class hierarchy is read from (``hierarchy_graphs``, a JSON list of graph ids, sorted; absent is every
graph). Registering, changing and removing a shape are ordinary changesets (an ``upsert_node``, a ``delete_node``),
so the shapes in force at any revision are whatever the reconstruction of that revision holds: ``ledger.shapes(at=...)``,
an as-of read, ``verify()`` and the state root all see them with no format of their own.

The **shape set** is the registered shapes together. Its digest (:attr:`ShapeSet.digest`) is a function of content
only: SHA-256 of the canonical JSON of ``[{"allow_unreadable", "name", "sha256"}]`` sorted by name, ``sha256`` being the
digest of the shape's text, and ``"hierarchy_graphs"`` (the sorted list) in the entry of a shape registered with them.
A shape without them has no such key, so its digest is the one 4.8.0 recorded. No shapes is ``None``, never a digest
of an empty list, so "none in force" is a value a caller can test for.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Tuple

from .changeset import canonical_dumps
from .errors import (
    LedgerVerificationReadError,
    ShapeMalformedError,
    ValidatorNotInstalledError,
)

if TYPE_CHECKING:  # rdflib is an optional extra
    import rdflib

#: The label of a shape's node, and the prefix of its id. A shape named ``edges`` is the node ``ivg:shape:edges``.
SHAPE_LABEL = "IvgShape"
SHAPE_ID_PREFIX = "ivg:shape:"
PROP_TEXT = "turtle"
PROP_FORMAT = "format"
PROP_NAME = "name"
PROP_ALLOW = "allow_unreadable"
PROP_HIERARCHY = "hierarchy_graphs"
FORMATS = ("turtle", "json-ld")
#: A property value is at most 64,000 characters in the tables (rdf_props.val); a larger shape is refused up front.
MAX_SHAPE_CHARS = 60_000


def require_validator():
    """``(rdflib, pyshacl)``, or :class:`ValidatorNotInstalledError`: a commit to a ledger that has shapes is never
    allowed to pass unvalidated because the validator is missing (spec 265 FR-031)."""
    try:
        import rdflib
        import pyshacl
    except ImportError as e:
        raise ValidatorNotInstalledError(
            f"shapes are registered on this ledger and the validator is not installed ({e}); nothing was recorded. "
            "Install it with: pip install 'iris-vector-graph[rdf]' (pyshacl and rdflib)"
        ) from e
    return rdflib, pyshacl


@dataclass(frozen=True)
class Shape:
    """One registered shape: SHACL Core text in ``format``."""

    name: str
    text: str
    format: str = "turtle"
    allow_unreadable: bool = False
    #: The graphs the class hierarchy is read from for this shape (sorted graph ids, ``""`` the default graph), or
    #: None for every graph.
    hierarchy_graphs: Optional[Tuple[str, ...]] = None

    def __post_init__(self):
        from iris_vector_graph._engine._rdf_utils import normalize_hierarchy_graphs

        object.__setattr__(self, "hierarchy_graphs", normalize_hierarchy_graphs(self.hierarchy_graphs))

    @property
    def node_id(self) -> str:
        return SHAPE_ID_PREFIX + self.name

    @property
    def text_sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def props(self) -> Dict[str, str]:
        """The node properties that hold this shape."""
        out = {
            PROP_NAME: self.name,
            PROP_TEXT: self.text,
            PROP_FORMAT: self.format,
            PROP_ALLOW: "true" if self.allow_unreadable else "false",
        }
        if self.hierarchy_graphs is not None:
            out[PROP_HIERARCHY] = canonical_dumps(list(self.hierarchy_graphs))
        return out

    def graph(self) -> "rdflib.Graph":
        """The shape parsed. :class:`ShapeMalformedError` names the shape when it does not parse."""
        rdflib, _ = require_validator()
        g = rdflib.Graph()
        try:
            g.parse(data=self.text, format=self.format)
        except Exception as e:
            raise ShapeMalformedError(
                f"shape {self.name!r} is not valid {self.format}: {type(e).__name__}: {e}"
            ) from e
        return g


@dataclass(frozen=True)
class ShapeSet:
    """The shapes registered on a ledger at one revision, sorted by name."""

    shapes: Tuple[Shape, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "shapes", tuple(sorted(self.shapes, key=lambda s: s.name)))

    def __len__(self) -> int:
        return len(self.shapes)

    def __bool__(self) -> bool:
        return bool(self.shapes)

    @property
    def names(self) -> List[str]:
        return [s.name for s in self.shapes]

    def get(self, name: str) -> Optional[Shape]:
        return next((s for s in self.shapes if s.name == name), None)

    @property
    def digest(self) -> Optional[str]:
        """SHA-256 of the set's content, or None when no shape is registered (see the module note)."""
        if not self.shapes:
            return None
        doc = []
        for s in self.shapes:
            entry: Dict[str, Any] = {"allow_unreadable": s.allow_unreadable, "name": s.name, "sha256": s.text_sha256}
            if s.hierarchy_graphs is not None:
                entry["hierarchy_graphs"] = list(s.hierarchy_graphs)
            doc.append(entry)
        return hashlib.sha256(canonical_dumps(doc).encode("utf-8")).hexdigest()

    def with_shape(self, shape: Shape) -> "ShapeSet":
        return ShapeSet(tuple(s for s in self.shapes if s.name != shape.name) + (shape,))

    def without(self, name: str) -> "ShapeSet":
        return ShapeSet(tuple(s for s in self.shapes if s.name != name))

    @classmethod
    def from_nodes(cls, nodes: Iterable[Tuple[str, Dict[str, Any]]]) -> "ShapeSet":
        """From ``(node id, properties)`` of the nodes labelled :data:`SHAPE_LABEL`. A shape node that does not hold
        its text is a failure to read, never a shape that is not there."""
        out = []
        for nid, props in nodes:
            text = props.get(PROP_TEXT)
            name = props.get(PROP_NAME)
            if name is None and nid.startswith(SHAPE_ID_PREFIX):
                name = nid[len(SHAPE_ID_PREFIX):]
            if not isinstance(text, str) or not isinstance(name, str) or not name:
                raise LedgerVerificationReadError(
                    f"could not read the shape {nid!r}: its node does not hold its name and text as values"
                )
            fmt = props.get(PROP_FORMAT) if isinstance(props.get(PROP_FORMAT), str) else "turtle"
            if fmt not in FORMATS:
                raise LedgerVerificationReadError(f"could not read the shape {nid!r}: unknown format {fmt!r}")
            allow = props.get(PROP_ALLOW)
            graphs = _stored_hierarchy_graphs(nid, props.get(PROP_HIERARCHY))
            out.append(Shape(name, text, fmt, allow == "true", graphs))
        return cls(tuple(out))

    @classmethod
    def from_state(cls, state) -> "ShapeSet":
        """The shapes a reconstruction holds (:class:`~iris_vector_graph.ledger.replay.GraphState`)."""
        return cls.from_nodes(
            (nid, dict(ns.props)) for nid, ns in state.nodes.items() if SHAPE_LABEL in ns.labels
        )

    def combined_graph(self) -> "rdflib.Graph":
        """Every shape's triples in one graph. :class:`ShapeMalformedError` names the first shape that does not parse."""
        rdflib, _ = require_validator()
        g = rdflib.Graph()
        for s in self.shapes:
            for t in s.graph():
                g.add(t)
        return g


def _stored_hierarchy_graphs(nid: str, stored) -> Optional[Tuple[str, ...]]:
    """The ``hierarchy_graphs`` property of a shape node: absent is every graph; anything but a JSON list of texts is
    a failure to read, never "every graph"."""
    if stored is None:
        return None
    try:
        parsed = json.loads(stored) if isinstance(stored, str) else None
    except ValueError as e:
        raise LedgerVerificationReadError(
            f"could not read the shape {nid!r}: its hierarchy_graphs {stored!r} are not JSON ({e})"
        ) from e
    if not isinstance(parsed, list) or not all(isinstance(g, str) for g in parsed):
        raise LedgerVerificationReadError(
            f"could not read the shape {nid!r}: its hierarchy_graphs {stored!r} are not a list of graph ids"
        )
    return tuple(parsed)


@dataclass
class ShapeRegistration:
    """What :meth:`GraphLedger.register_shape` did.

    ``changed`` is False when the same text was already registered: nothing was recorded and ``revision`` is None.
    ``shape_set_digest`` is the digest of the shape set in force from this revision on. ``existing_violations`` is the
    validator's report (a :class:`~iris_vector_graph._engine.shacl.ValidationReport`) over the live graph as it stood
    when the shape was registered, or None when it was not looked at (``check_existing=False``, or nothing changed).
    """

    name: str
    changed: bool
    revision: Optional[Any]
    shape_set_digest: Optional[str]
    existing_violations: Optional[Any] = None


def normalize_shapes_source(name: str, source) -> Tuple[str, str]:
    """``(text, format)`` of what a caller passes to ``register_shape``: Turtle or JSON-LD text, the path of a file of
    either, or an ``rdflib.Graph`` (serialized as Turtle). A URL is not accepted: a shape is recorded as text, so
    fetch it and pass the text."""
    if hasattr(source, "triples") and hasattr(source, "serialize"):
        text = source.serialize(format="turtle")
        text = text.decode("utf-8") if isinstance(text, bytes) else text
        return text, "turtle"
    if not isinstance(source, str) or not source.strip():
        raise ShapeMalformedError(
            f"shape {name!r}: pass Turtle or JSON-LD text, a file path or an rdflib.Graph, not {type(source).__name__}"
        )
    if source.startswith(("http://", "https://")):
        raise ShapeMalformedError(
            f"shape {name!r}: a URL is not accepted; a shape is recorded as text, so fetch it and pass the text"
        )
    text = source
    if "\n" not in source and len(source) < 4096 and os.path.exists(source):
        with open(source, encoding="utf-8") as fh:
            text = fh.read()
        fmt = "json-ld" if source.lower().endswith((".jsonld", ".json")) else "turtle"
        return text, fmt
    return text, ("json-ld" if text.lstrip().startswith(("{", "[")) else "turtle")


def _probe_data(rdflib, shapes_graph):
    """A tiny data graph with one focus node for each way the shapes target nodes. The validator loads a constraint
    only when a focus node reaches it, so a malformed property shape passes an empty data graph and fails at the first
    commit; with a focus node it fails here, at registration."""
    SH = rdflib.Namespace("http://www.w3.org/ns/shacl#")
    probe = rdflib.Graph()
    i = 0
    for cls in set(shapes_graph.objects(None, SH.targetClass)):
        i += 1
        probe.add((rdflib.URIRef(f"urn:ivg:probe:{i}"), rdflib.RDF.type, cls))
    for pred in set(shapes_graph.objects(None, SH.targetSubjectsOf)):
        i += 1
        probe.add((rdflib.URIRef(f"urn:ivg:probe:{i}"), pred, rdflib.URIRef(f"urn:ivg:probe:o{i}")))
    for pred in set(shapes_graph.objects(None, SH.targetObjectsOf)):
        i += 1
        probe.add((rdflib.URIRef(f"urn:ivg:probe:s{i}"), pred, rdflib.URIRef(f"urn:ivg:probe:{i}")))
    return probe


def check_shape_loads(shape: Shape) -> None:
    """The shape parses and the validator can load it. :class:`ShapeMalformedError` otherwise; nothing is recorded."""
    if len(shape.text) > MAX_SHAPE_CHARS:
        raise ShapeMalformedError(
            f"shape {shape.name!r} is {len(shape.text)} characters; a shape is at most {MAX_SHAPE_CHARS}"
        )
    rdflib, pyshacl = require_validator()
    g = shape.graph()
    try:
        pyshacl.validate(_probe_data(rdflib, g), shacl_graph=g, inference="none")
    except Exception as e:
        raise ShapeMalformedError(
            f"shape {shape.name!r} cannot be loaded by the validator: {type(e).__name__}: {e}"
        ) from e


class LiveShapeReader:
    """The shapes in force at the head, read from the live tables (the ledger's graph state at head).

    ``has_shapes`` is the one cheap read every commit pays when no shape is registered: a probe of the label index.
    """

    def __init__(self, conn, schema: str):
        self._conn = conn
        self._schema = schema

    def _rows(self, sql: str, params: list) -> List[tuple]:
        cur = self._conn.cursor()
        try:
            cur.execute(sql, params)
            return [tuple(r) for r in cur.fetchall()]
        finally:
            cur.close()

    def has_shapes(self) -> bool:
        from iris_vector_graph.constants import DEFAULT_GRAPH
        from iris_vector_graph.routing import graph_scope_predicate

        rows = self._rows(
            f"SELECT TOP 1 s FROM {self._schema}.rdf_labels WHERE label = ? AND {graph_scope_predicate('graph_id')}",
            [SHAPE_LABEL, DEFAULT_GRAPH],
        )
        return bool(rows)

    def read(self) -> ShapeSet:
        from iris_vector_graph.constants import DEFAULT_GRAPH
        from iris_vector_graph.routing import graph_scope_predicate

        ids = [
            r[0]
            for r in self._rows(
                f"SELECT s FROM {self._schema}.rdf_labels WHERE label = ? AND {graph_scope_predicate('graph_id')}",
                [SHAPE_LABEL, DEFAULT_GRAPH],
            )
        ]
        nodes = []
        for nid in sorted(ids):
            props = {
                k: v
                for k, v in self._rows(
                    f'SELECT "key", val FROM {self._schema}.rdf_props WHERE s = ? AND {graph_scope_predicate("graph_id")}',
                    [nid, DEFAULT_GRAPH],
                )
            }
            nodes.append((nid, props))
        return ShapeSet.from_nodes(nodes)


__all__ = [
    "Shape",
    "ShapeSet",
    "ShapeRegistration",
    "LiveShapeReader",
    "SHAPE_LABEL",
    "SHAPE_ID_PREFIX",
    "normalize_shapes_source",
    "check_shape_loads",
    "require_validator",
]
