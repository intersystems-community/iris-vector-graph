"""The shape gate: a changeset is checked against the registered shapes before it is recorded (spec 265 story 5).

How a commit is checked
-----------------------
1. The ledger's head is read first, then the shapes in force and the part of the graph the changeset reaches, so a commit
   that lands in between moves the head and the commit below is refused as stale instead of being recorded on the
   strength of a check made against an earlier head (FR-030).
2. **Scope.** The *touched* entities are the nodes the changeset names (an operation's ``id``, both ends of a
   relationship tuple, and the ends of the relationship a reference names). The *tied* entities are the nodes one
   relationship away from a touched one, in either direction, as the tables hold them before the changeset: a shape on
   a source is checked when a target loses its class, and a shape on a target when a source loses its edge (FR-029).
   The nodes one more step away are read for their labels and properties only, so a constraint on a value (``sh:class``,
   ``sh:datatype`` of a neighbour) can be decided; they are never focus nodes of the check, because their own
   relationships are not read.
3. **Projection.** Those entities are read from the tables into memory (labels, properties, relationships, as the RDF
   export maps them), the changeset's operations are applied to the copy, and the validator checks the copy. Nothing
   is written. When a shape follows the class hierarchy (``sh:targetClass``, ``sh:class``), the ``rdfs:subClassOf``
   edges of every graph are read into the copy too, so a shape on a class applies to the nodes of its subclasses; a
   changeset that adds or deletes one of them is applied to it like any edge.
4. **What rejects.** A violation (severity ``sh:Violation``; a warning or an info result is reported and never rejects)
   on a touched entity rejects. A violation on a tied entity rejects only when it is new: the same constraint of the
   same shape on the same entity and value was not violated before the changeset, so existing violations on entities a
   commit does not touch never block it (FR-033), and a commit is held responsible for the violations it causes.
5. The commit goes ahead with ``expected_head`` set to the head the check was made against, so a race is refused
   (``StaleHeadError``) and the retry is checked again.

``operation_index`` of a violation is the last operation of the changeset that named the focus entity, else the last
that named an entity tied to it. It is ``None`` when no operation can be named.

What it cannot check is an error, never a pass (FR-031, story 2): a validator that is not installed, a shape that does
not load, a read that fails, a scope or a class hierarchy over its limit, a relationship named by statement id, an
item the shapes need that is recorded as unreadable: each is
:class:`~iris_vector_graph.ledger.errors.CouldNotValidateError` with a ``reason``.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .changeset import Changeset
from .errors import CouldNotValidateError, ShapeViolationError, StaleHeadError
from .shapes import Shape, ShapeSet, require_validator

logger = logging.getLogger("iris_vector_graph.ledger")

SH = "http://www.w3.org/ns/shacl#"
#: Most nodes a check reads (touched, tied and the ring around them). Over it the commit is refused as
#: ``scope_too_large``: a partial check is not a check.
DEFAULT_SCOPE_LIMIT = 20_000
IN_CHUNK = 400
MAX_ATTEMPTS = 3

_DEFAULT_GRAPH = (None, "", "\x00")


def _g(graph) -> Optional[str]:
    return None if graph in _DEFAULT_GRAPH else str(graph)


# --------------------------------------------------------------------------- #
# the report
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class CommitViolation:
    """One constraint a changeset would leave violated (or, in ``CommitReport.warnings``, a warning)."""

    shape: str  #: the node shape (its IRI), not the blank node of a property shape under it
    shape_name: str  #: the name the shape set was registered under, "" when it cannot be told
    focus: str  #: the node id
    constraint: str  #: the constraint component's IRI, e.g. ``http://www.w3.org/ns/shacl#MinCountConstraintComponent``
    message: str
    severity: str = "Violation"
    path: Optional[str] = None
    value: Optional[str] = None  #: the offending value, as a node id when it is one of the graph's nodes
    operation_index: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "shape": self.shape,
            "shape_name": self.shape_name,
            "focus": self.focus,
            "constraint": self.constraint,
            "message": self.message,
            "severity": self.severity,
            "path": self.path,
            "value": self.value,
            "operation_index": self.operation_index,
        }


@dataclass
class CommitReport:
    """What the gate found. ``violations`` reject the commit; ``warnings`` (``sh:Warning``, ``sh:Info``) do not."""

    shape_set_digest: Optional[str]
    violations: List[CommitViolation] = field(default_factory=list)
    warnings: List[CommitViolation] = field(default_factory=list)
    touched: int = 0
    tied: int = 0

    @property
    def conforms(self) -> bool:
        return not self.violations

    def __bool__(self) -> bool:
        return self.conforms

    def to_dict(self) -> Dict[str, Any]:
        return {
            "conforms": self.conforms,
            "shape_set_digest": self.shape_set_digest,
            "violations": [v.to_dict() for v in self.violations],
            "warnings": [v.to_dict() for v in self.warnings],
            "touched": self.touched,
            "tied": self.tied,
        }


# --------------------------------------------------------------------------- #
# reading the part of the graph a changeset reaches
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class EdgeRow:
    s: str
    p: str
    o: str
    graph: Optional[str] = None
    quals: Dict[str, str] = field(default_factory=dict, compare=False, hash=False)

    @property
    def key(self) -> Tuple[str, str, str, Optional[str]]:
        return (self.s, self.p, self.o, _g(self.graph))


def _chunks(items: Sequence[str], n: int = IN_CHUNK):
    for i in range(0, len(items), n):
        yield items[i : i + n]


class LiveScopeReader:
    """Labels, properties and relationships of given nodes, from the live tables, every graph together (as
    ``validate_shacl`` reads them)."""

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

    def edges_incident(self, ids: Iterable[str]) -> List[EdgeRow]:
        import json

        out: Dict[Tuple, EdgeRow] = {}
        ids = sorted(set(ids))
        for col in ("s", "o_id"):
            for chunk in _chunks(ids):
                marks = ",".join("?" for _ in chunk)
                for s, p, o, quals, graph in self._rows(
                    f"SELECT s, p, o_id, qualifiers, graph_id FROM {self._schema}.rdf_edges WHERE {col} IN ({marks})",
                    list(chunk),
                ):
                    q: Dict[str, str] = {}
                    if quals:
                        try:
                            parsed = json.loads(quals) if isinstance(quals, str) else quals
                        except ValueError as e:
                            raise ValueError(f"the qualifiers of {s} -[{p}]-> {o} are not JSON: {e}") from e
                        if isinstance(parsed, dict):
                            q = {str(k): str(v) for k, v in parsed.items()}
                    row = EdgeRow(str(s), str(p), str(o), _g(graph), q)
                    out[row.key] = row
        return list(out.values())

    def labels(self, ids: Iterable[str]) -> Dict[str, Set[str]]:
        out: Dict[str, Set[str]] = {}
        ids = sorted(set(ids))
        for chunk in _chunks(ids):
            marks = ",".join("?" for _ in chunk)
            for s, label in self._rows(f"SELECT s, label FROM {self._schema}.rdf_labels WHERE s IN ({marks})", list(chunk)):
                out.setdefault(str(s), set()).add(str(label))
        return out

    def class_hierarchy(self, limit: int, graphs: Optional[Tuple[str, ...]] = None) -> List[EdgeRow]:
        """The ``rdfs:subClassOf`` edges of every graph (or of ``graphs``, ``""`` the default graph), at most
        ``limit + 1`` (one over says the hierarchy is)."""
        from iris_vector_graph._engine._rdf_utils import RDFS_SUBCLASSOF, read_class_hierarchy

        rows = read_class_hierarchy(self._conn, self._schema, limit, graphs)
        return [EdgeRow(s, RDFS_SUBCLASSOF, o, _g(g)) for s, o, g in rows]

    def props(self, ids: Iterable[str]) -> Dict[str, Dict[str, str]]:
        out: Dict[str, Dict[str, str]] = {}
        ids = sorted(set(ids))
        for chunk in _chunks(ids):
            marks = ",".join("?" for _ in chunk)
            for s, key, val in self._rows(
                f'SELECT s, "key", val FROM {self._schema}.rdf_props WHERE s IN ({marks})', list(chunk)
            ):
                out.setdefault(str(s), {}).setdefault(str(key), "" if val is None else str(val))
        return out


# --------------------------------------------------------------------------- #
# the projection
# --------------------------------------------------------------------------- #


@dataclass
class _Node:
    labels: Set[str] = field(default_factory=set)
    props: Dict[str, str] = field(default_factory=dict)


class Projection:
    """The nodes and relationships the check reads, and the changeset's operations applied to them in memory."""

    def __init__(self) -> None:
        self.nodes: Dict[str, _Node] = {}
        self.edges: Dict[Tuple[str, str, str, Optional[str]], Dict[str, str]] = {}

    def copy(self) -> "Projection":
        c = Projection()
        c.nodes = {k: _Node(set(v.labels), dict(v.props)) for k, v in self.nodes.items()}
        c.edges = {k: dict(v) for k, v in self.edges.items()}
        return c

    def node(self, nid: str) -> _Node:
        return self.nodes.setdefault(nid, _Node())

    def neighbours(self, nid: str) -> Set[str]:
        out: Set[str] = set()
        for s, _p, o, _g_ in self.edges:
            if s == nid:
                out.add(o)
            if o == nid:
                out.add(s)
        return out


def _rel_key(ref: Dict[str, Any], ops: Sequence[Dict[str, Any]], index: int) -> Tuple[str, str, str, Optional[str]]:
    """The tuple a relationship reference names. A statement id cannot be resolved here: the check says so."""
    if "tuple" in ref:
        t = ref["tuple"]
        return (str(t["s"]), str(t["p"]), str(t["o"]), _g(t.get("graph")))
    if "op_ref" in ref:
        j = int(ref["op_ref"])
        t = ops[j].get("tuple") or {}
        if not t:
            raise CouldNotValidateError(
                f"operation {index} refers to operation {j}, which names no relationship tuple", reason="unresolved_reference"
            )
        return (str(t["s"]), str(t["p"]), str(t["o"]), _g(t.get("graph")))
    raise CouldNotValidateError(
        f"operation {index} names a relationship by its statement id ({ref.get('stmt_id')}); the shape gate resolves "
        "tuples and references to earlier operations, so name the relationship by its tuple. Nothing was recorded",
        reason="unresolved_reference",
    )


def touched_nodes(changeset: Changeset) -> Tuple[Set[str], Dict[str, int]]:
    """``(ids, last)``: the node ids the changeset names, and for each the index of the last operation that names it.

    Raises :class:`CouldNotValidateError` (``unresolved_reference``) for a relationship named by statement id: the
    nodes it joins are not known without reading the ledger's statement map."""
    ops = changeset.ops
    last: Dict[str, int] = {}
    for i, op in enumerate(ops):
        names: List[str] = []
        if op.get("id") is not None:
            names.append(str(op["id"]))
        if isinstance(op.get("tuple"), dict):
            names += [str(op["tuple"]["s"]), str(op["tuple"]["o"])]
        if isinstance(op.get("ref"), dict):
            k = _rel_key(op["ref"], ops, i)
            names += [k[0], k[2]]
        for n in names:
            last[n] = i
    return set(last), last


def apply_ops(proj: Projection, ops: Sequence[Dict[str, Any]]) -> None:
    """Apply the changeset's operations to the projection, as the server's ``Graph.KG.LedgerApply`` applies them to
    the tables. An operation the server would refuse is applied leniently or skipped: a refused changeset is never
    recorded, so what the projection shows for it does not matter."""
    for i, op in enumerate(ops):
        kind = op.get("op")
        if kind in ("create_node", "upsert_node"):
            n = proj.node(str(op["id"]))
            n.labels.update(str(x) for x in op.get("labels") or [])
            n.props.update({str(k): str(v) for k, v in (op.get("props") or {}).items()})
        elif kind == "delete_node":
            nid = str(op["id"])
            proj.nodes.pop(nid, None)
            if op.get("mode") == "detach":
                for key in [k for k in proj.edges if k[3] is None and (k[0] == nid or k[2] == nid)]:
                    del proj.edges[key]
        elif kind == "add_label":
            proj.node(str(op["id"])).labels.add(str(op["label"]))
        elif kind == "remove_label":
            proj.node(str(op["id"])).labels.discard(str(op["label"]))
        elif kind == "set_prop":
            proj.node(str(op["id"])).props[str(op["key"])] = str(op["value"])
        elif kind == "remove_prop":
            proj.node(str(op["id"])).props.pop(str(op["key"]), None)
        elif kind in ("create_rel", "upsert_rel"):
            t = op["tuple"]
            key = (str(t["s"]), str(t["p"]), str(t["o"]), _g(t.get("graph")))
            proj.node(key[0])
            proj.node(key[2])
            proj.edges.setdefault(key, {}).update({str(k): str(v) for k, v in (op.get("quals") or {}).items()})
        elif kind == "delete_rel":
            proj.edges.pop(_rel_key(op["ref"], ops, i), None)
        elif kind == "set_qual":
            key = _rel_key(op["ref"], ops, i)
            if key in proj.edges:
                proj.edges[key][str(op["key"])] = str(op["value"])
        elif kind == "replace_quals":
            key = _rel_key(op["ref"], ops, i)
            if key in proj.edges:
                proj.edges[key] = {str(k): str(v) for k, v in (op.get("quals") or {}).items()}
        elif kind == "remove_qual":
            key = _rel_key(op["ref"], ops, i)
            if key in proj.edges:
                proj.edges[key].pop(str(op["key"]), None)
        elif kind == "mark_unreadable":
            item = op.get("item")
            if item == "node":
                proj.nodes[str(op["id"])] = _Node()
            elif item == "labels":
                proj.node(str(op["id"])).labels.clear()
            elif item == "prop":
                proj.node(str(op["id"])).props.pop(str(op["key"]), None)
            elif item == "rel":
                t = op["tuple"]
                proj.edges.pop((str(t["s"]), str(t["p"]), str(t["o"]), _g(t.get("graph"))), None)
            elif item == "qual":
                key = _rel_key(op["ref"], ops, i)
                if key in proj.edges:
                    proj.edges[key].pop(str(op["key"]), None)
        # create_temporal_edge: temporal edges are out of scope for shapes (spec 265 Out of Scope)


def load_scope(reader, touched: Set[str], limit: int) -> Tuple[Projection, Set[str], Set[str]]:
    """Read the touched nodes, the nodes one relationship from them (tied) and the ring around those, from the tables.

    Returns ``(projection, touched, tied)``. A read that fails is ``CouldNotValidateError(read_failed)``."""
    try:
        edges: Dict[Tuple, EdgeRow] = {}
        for e in reader.edges_incident(touched):
            edges[e.key] = e
        tied = {x for e in edges.values() for x in (e.s, e.o)} - touched
        if len(touched | tied) > limit:
            raise _too_large(len(touched | tied), limit)
        if tied:
            for e in reader.edges_incident(tied):
                edges[e.key] = e
        ring = {x for e in edges.values() for x in (e.s, e.o)} - touched - tied
        everything = touched | tied | ring
        if len(everything) > limit:
            raise _too_large(len(everything), limit)
        labels = reader.labels(everything)
        props = reader.props(everything)
    except CouldNotValidateError:
        raise
    except Exception as e:
        raise CouldNotValidateError(
            f"could not read the part of the graph the changeset reaches ({type(e).__name__}: {e}); nothing was recorded",
            reason="read_failed",
        ) from e
    proj = Projection()
    for nid in everything:
        node = proj.node(nid)
        node.labels = set(labels.get(nid, ()))
        node.props = dict(props.get(nid, {}))
    for e in edges.values():
        proj.edges[e.key] = dict(e.quals)
    return proj, set(touched), tied


#: The IRIs that make a shape depend on the class hierarchy: a class target, an implicit class target (a shape that is
#: also a class) and ``sh:class`` all follow ``rdf:type/rdfs:subClassOf*``.
_CLASS_TERMS = frozenset({
    SH + "targetClass",
    SH + "class",
    "http://www.w3.org/2000/01/rdf-schema#Class",
    "http://www.w3.org/2002/07/owl#Class",
})


def needs_hierarchy(parsed: "_Parsed") -> bool:
    """Does any shape of the set follow the class hierarchy? Only then is it read."""
    return any(terms & _CLASS_TERMS for terms in parsed.terms.values())


def add_hierarchy(proj: Projection, reader, limit: int, graphs: Optional[Tuple[str, ...]] = None) -> None:
    """Put the graph's ``rdfs:subClassOf`` edges (every graph, as the rest of the scope is read, or the hierarchy
    graphs ``graphs`` a shape was registered with) into ``proj``, before the changeset is applied, so an operation on
    one of them is applied to it like any edge. Over ``limit`` edges, counted in the graphs read, is
    ``CouldNotValidateError(hierarchy_too_large)``; a read that fails is ``read_failed``."""
    from iris_vector_graph._engine._rdf_utils import hierarchy_too_large

    if graphs == ():
        return  # no graph named: no hierarchy to read
    try:
        # a reader written for 4.8.0 takes the limit alone, and the default asks it for nothing more
        rows = reader.class_hierarchy(limit) if graphs is None else reader.class_hierarchy(limit, graphs=graphs)
    except Exception as e:
        raise CouldNotValidateError(
            f"could not read the class hierarchy ({type(e).__name__}: {e}); nothing was recorded", reason="read_failed"
        ) from e
    if len(rows) > limit:
        raise hierarchy_too_large(limit, "nothing was recorded", graphs)
    for edge in rows:
        proj.edges.setdefault(edge.key, dict(edge.quals))


def _hierarchy_groups(shape_set: ShapeSet) -> List[Tuple[Optional[Tuple[str, ...]], ShapeSet]]:
    """``[(hierarchy graphs, the shapes registered with them)]``: every graph (None) first, then by the graphs."""
    groups: Dict[Optional[Tuple[str, ...]], List[Shape]] = {}
    for shape in shape_set.shapes:
        groups.setdefault(shape.hierarchy_graphs, []).append(shape)
    order = sorted(groups, key=lambda g: (g is not None, g or ()))
    return [(g, ShapeSet(tuple(groups[g]))) for g in order]


def _too_large(n: int, limit: int) -> CouldNotValidateError:
    return CouldNotValidateError(
        f"the changeset reaches {n} nodes, over the shape check's limit of {limit}; nothing was recorded. A check of part "
        "of the scope is not a check",
        reason="scope_too_large",
    )


# --------------------------------------------------------------------------- #
# the validator
# --------------------------------------------------------------------------- #

_PARSED: "OrderedDict[str, Any]" = OrderedDict()


@dataclass
class _Parsed:
    graph: Any  #: every shape's triples
    owner: Dict[Any, str]  #: subject node -> the name of the shape that holds it
    terms: Dict[str, Set[str]]  #: shape name -> every IRI its triples use
    tolerant: Dict[str, bool]  #: shape name -> registered with allow_unreadable


def _parsed(shape_set: ShapeSet) -> _Parsed:
    """The shape set parsed once per digest."""
    key = shape_set.digest or ""
    hit = _PARSED.get(key)
    if hit is not None:
        _PARSED.move_to_end(key)
        return hit
    from rdflib import URIRef

    rdflib, _ = require_validator()
    out = _Parsed(rdflib.Graph(), {}, {}, {})
    for shape in shape_set.shapes:
        try:
            g = shape.graph()
        except Exception as e:
            raise CouldNotValidateError(f"{e}; nothing was recorded", reason="malformed_shape") from e
        for t in g:
            out.graph.add(t)
        for subj in set(g.subjects()):
            out.owner.setdefault(subj, shape.name)
        out.terms[shape.name] = {str(x) for t in g for x in t if isinstance(x, URIRef)}
        out.tolerant[shape.name] = shape.allow_unreadable
    _PARSED[key] = out
    while len(_PARSED) > 8:
        _PARSED.popitem(last=False)
    return out


# --------------------------------------------------------------------------- #
# items recorded as unreadable
# --------------------------------------------------------------------------- #

Item = Tuple[str, Any, str]  # ("node", id, attr) | ("rel", (s, p, o, graph), attr)


def _item_from_ledger(d: Dict[str, Any]) -> Item:
    import json

    if d["kind"] == "node":
        return ("node", str(d["id"]), str(d.get("attr") or ""))
    t = json.loads(d["id"])
    return ("rel", (str(t["s"]), str(t["p"]), str(t["o"]), _g(t.get("graph"))), str(d.get("attr") or ""))


def _item_named(item: Item):
    """``(kind, id, attr)`` as ``ledger.unreadable_items()`` gives it (a relationship's id is its tuple as JSON)."""
    import json

    kind, key, attr = item
    if kind == "node":
        return (kind, key, attr)
    s, p, o, g = key
    return (kind, json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":")), attr)


def _after_ops(items: Set[Item], ops: Sequence[Dict[str, Any]]) -> Set[Item]:
    """The unreadable items once the changeset's operations have been applied: the marks it makes are added, what it
    states a value for or deletes is resolved (as ``Graph.KG.LedgerApply`` does)."""
    out = set(items)

    def drop_node(nid: str, attr: Optional[str] = None):
        for it in [i for i in out if i[0] == "node" and i[1] == nid and (attr is None or i[2] == attr)]:
            out.discard(it)

    def drop_rel(key, attr: Optional[str] = None):
        for it in [i for i in out if i[0] == "rel" and i[1] == key and (attr is None or i[2] == attr)]:
            out.discard(it)

    for i, op in enumerate(ops):
        kind = op.get("op")
        if kind in ("create_node", "upsert_node"):
            nid = str(op["id"])
            drop_node(nid, "")
            if op.get("labels"):
                drop_node(nid, "labels")
            for k in op.get("props") or {}:
                drop_node(nid, f"prop:{k}")
        elif kind == "delete_node":
            drop_node(str(op["id"]))
        elif kind in ("set_prop", "remove_prop"):
            drop_node(str(op["id"]), f"prop:{op['key']}")
        elif kind in ("create_rel", "upsert_rel"):
            t = op["tuple"]
            drop_rel((str(t["s"]), str(t["p"]), str(t["o"]), _g(t.get("graph"))))
        elif kind == "delete_rel":
            drop_rel(_rel_key(op["ref"], ops, i))
        elif kind == "mark_unreadable":
            what = op.get("item")
            if what == "node":
                out.add(("node", str(op["id"]), ""))
            elif what == "labels":
                out.add(("node", str(op["id"]), "labels"))
            elif what == "prop":
                out.add(("node", str(op["id"]), f"prop:{op['key']}"))
            elif what == "rel":
                t = op["tuple"]
                out.add(("rel", (str(t["s"]), str(t["p"]), str(t["o"]), _g(t.get("graph"))), ""))
            elif what == "qual":
                out.add(("rel", _rel_key(op["ref"], ops, i), f"qual:{op['key']}"))
    return out


def _needed(item: Item, terms: Set[str]) -> bool:
    """Does a shape whose IRIs are ``terms`` depend on the item that could not be read?"""
    from iris_vector_graph._engine._rdf_utils import _mint_iri, _prop_predicate

    kind, key, attr = item
    if kind == "node":
        if attr == "":
            return True  # the node itself: its class, its values and whether it is there at all
        if attr == "labels":
            return SH + "class" in terms or SH + "targetClass" in terms
        return str(_prop_predicate(attr[5:])) in terms
    if attr == "":
        return _mint_iri(key[1]) in terms
    return f"urn:ivg:qualifier/{attr[5:]}" in terms


def blocking_unreadable(
    items: Iterable[Dict[str, Any]], ops: Sequence[Dict[str, Any]], scope: Set[str], parsed: _Parsed
) -> Tuple[List[Item], Set[Item]]:
    """``(blocking, now)``: ``now`` is every unreadable item in the scope once the changeset is applied; ``blocking``
    the ones a shape not registered with an allowance needs."""
    held = {_item_from_ledger(d) for d in items}
    held = {i for i in held if (i[1] in scope if i[0] == "node" else (i[1][0] in scope or i[1][2] in scope))}
    now = _after_ops(held, ops)
    strict = [t for name, t in parsed.terms.items() if not parsed.tolerant[name]]
    blocking = sorted(
        (i for i in now if any(_needed(i, terms) for terms in strict)), key=lambda i: (i[0], str(i[1]), i[2])
    )
    return blocking, now


def _could_stem(item: Item, r: Dict[str, Any]) -> bool:
    """Could the violation ``r`` be what an item that could not be read stands in for? A shape registered with the
    allowance counts an unreadable item as satisfying what it was asked for, so such a violation is not one."""
    from iris_vector_graph._engine._rdf_utils import _mint_iri, _prop_predicate

    kind, key, attr = item
    ends = {r["focus"], r["value"]}
    if kind == "node":
        if key not in ends:
            return False
        if attr in ("", "labels"):
            return True
        return r["path"] is not None and r["path"] == str(_prop_predicate(attr[5:])) and key == r["focus"]
    return key[0] == r["focus"] and attr == "" and r["path"] == _mint_iri(key[1])


def _to_rdflib(proj: Projection, ids: Iterable[str], hierarchy_graphs: Optional[Tuple[str, ...]] = None):
    """The projection as the RDF export maps it: ``(graph, {IRI: node id})``. With ``hierarchy_graphs`` the
    ``rdfs:subClassOf`` edges of other graphs are left out, whether the scope read them or the changeset wrote them."""
    from rdflib import Graph, URIRef
    from rdflib.namespace import RDF

    from iris_vector_graph._engine._rdf_utils import (
        RDFS_SUBCLASSOF,
        _add_edge_triples,
        _mint_iri,
        _prop_predicate,
        _to_literal,
        in_hierarchy_graphs,
    )

    g = Graph()
    iri_of: Dict[str, URIRef] = {}
    back: Dict[URIRef, str] = {}

    def iri(nid: str) -> URIRef:
        u = iri_of.get(nid)
        if u is None:
            u = iri_of[nid] = URIRef(_mint_iri(nid))
            back[u] = nid
        return u

    for nid in ids:
        node = proj.nodes.get(nid)
        if node is None:
            continue
        subj = iri(nid)
        for label in node.labels:
            g.add((subj, RDF.type, URIRef(_mint_iri(label))))
        for key, val in node.props.items():
            lit = _to_literal(val)
            if lit is not None:
                g.add((subj, _prop_predicate(key), lit))
    for (s, p, o, gr), quals in proj.edges.items():
        if p == RDFS_SUBCLASSOF and not in_hierarchy_graphs(gr, hierarchy_graphs):
            continue
        _add_edge_triples(g, iri(s), URIRef(_mint_iri(p)), iri(o), quals or None)
    return g, back


def _run(pyshacl, data, shapes_graph):
    try:
        _conforms, report, _text = pyshacl.validate(data, shacl_graph=shapes_graph, inference="none", abort_on_first=False)
        return report
    except Exception as e:
        name = type(e).__name__
        reason = "malformed_shape" if ("Shape" in name or "Constraint" in name) else "validator_error"
        raise CouldNotValidateError(
            f"the validator failed ({name}: {e}); nothing was recorded", reason=reason
        ) from e


def _results(report, back, owner, shapes_graph) -> List[Dict[str, Any]]:
    from rdflib import BNode, URIRef
    from rdflib.namespace import RDF

    R = lambda name: URIRef(SH + name)  # noqa: E731

    def named(node):
        seen = 0
        cur = node
        while isinstance(cur, BNode) and seen < 12:
            parents = sorted(shapes_graph.subjects(None, cur), key=str)
            if not parents:
                break
            cur = parents[0]
            seen += 1
        return cur

    out = []
    for r in report.subjects(RDF.type, R("ValidationResult")):
        focus = next(report.objects(r, R("focusNode")), None)
        if focus not in back:
            continue
        src = next(report.objects(r, R("sourceShape")), None)
        top = named(src) if src is not None else None
        msgs = sorted(str(m) for m in report.objects(r, R("resultMessage")))
        sev = next(report.objects(r, R("resultSeverity")), None)
        path = next(report.objects(r, R("resultPath")), None)
        value = next(report.objects(r, R("value")), None)
        out.append(
            {
                "focus": back[focus],
                "shape": str(top) if isinstance(top, URIRef) else (str(src) if src is not None else ""),
                "shape_name": owner.get(top) or owner.get(src) or "",
                "constraint": str(next(report.objects(r, R("sourceConstraintComponent")), "")),
                "message": msgs[0] if msgs else "",
                "severity": {SH + "Warning": "Warning", SH + "Info": "Info"}.get(str(sev), "Violation"),
                "path": str(path) if path is not None else None,
                "value": back.get(value, str(value)) if value is not None else None,
            }
        )
    return out


def _key(r: Dict[str, Any]) -> Tuple:
    return (r["focus"], r["shape"], r["constraint"], r["path"], r["value"])


def check_changeset(
    changeset: Changeset,
    shape_set: ShapeSet,
    reader,
    *,
    scope_limit: int = DEFAULT_SCOPE_LIMIT,
    unreadable: Iterable[Dict[str, Any]] = (),
    extra_touched: Iterable[str] = (),
    hierarchy_limit: Optional[int] = None,
) -> CommitReport:
    """Check ``changeset`` against ``shape_set`` on the graph ``reader`` reads, without writing anything.
    ``extra_touched`` names entities to hold to the shapes besides the ones the changeset names (an adoption, which
    records what the tables already hold, names them this way and has no operations to apply).

    ``unreadable`` is the ledger's list of items recorded as unreadable (``ledger.unreadable_items()``). Returns the
    :class:`CommitReport`; the caller raises :class:`ShapeViolationError` when it does not conform. Anything that stops
    the check is :class:`CouldNotValidateError`, which is also what an unreadable item a shape needs is.

    When a shape follows the class hierarchy (a class target or ``sh:class``), the graph's ``rdfs:subClassOf`` edges
    are read once and put in the projection, so a shape on a class applies to the nodes of its subclasses; more than
    ``hierarchy_limit`` of them (default ``_rdf_utils.HIERARCHY_LIMIT``) is ``hierarchy_too_large``."""
    from iris_vector_graph._engine import _rdf_utils

    _rdflib, pyshacl = require_validator()
    parsed = _parsed(shape_set)
    touched, last = touched_nodes(changeset)
    touched = touched | set(extra_touched)
    before, touched, tied = load_scope(reader, touched, scope_limit)
    blocked, unread_now = blocking_unreadable(unreadable, changeset.ops, set(before.nodes), parsed)
    if blocked:
        named = [_item_named(i) for i in blocked]
        shown = ", ".join(f"{k} {i!r} {a!r}" if a else f"{k} {i!r}" for k, i, a in named[:10])
        raise CouldNotValidateError(
            "a registered shape needs items that were recorded as unreadable, so the changeset cannot be shown to "
            f"satisfy it: {shown}{' and more' if len(named) > 10 else ''}. Nothing was recorded. Read them and record "
            "them, or register the shape with allow_unreadable=True",
            reason="unreadable",
            items=named,
        )
    # the shapes grouped by the graphs their class hierarchy is read from; one group (every graph) unless a shape was
    # registered with hierarchy_graphs. Each group is validated on its own, with its own hierarchy
    groups = [(graphs, _parsed(sub)) for graphs, sub in _hierarchy_groups(shape_set)]
    limit = _rdf_utils.HIERARCHY_LIMIT if hierarchy_limit is None else hierarchy_limit
    for graphs, gp in groups:
        if needs_hierarchy(gp):
            add_hierarchy(before, reader, limit, graphs)
    after = before.copy()
    apply_ops(after, changeset.ops)
    ids = set(before.nodes) | set(after.nodes)
    focus_ids = touched | tied

    reject: List[Dict[str, Any]] = []
    warn: List[Dict[str, Any]] = []
    for graphs, gp in groups:
        shapes_graph = _rdflib.Graph()
        shapes_graph += gp.graph  # the validator may add to the graph it is given; the cached one stays as parsed
        data_after, back = _to_rdflib(after, ids, graphs)
        results = [
            r for r in _results(_run(pyshacl, data_after, shapes_graph), back, gp.owner, shapes_graph)
            if r["focus"] in focus_ids
        ]
        if unread_now:
            results = [
                r
                for r in results
                if not (parsed.tolerant.get(r["shape_name"], False) and any(_could_stem(i, r) for i in unread_now))
            ]
        g_reject = [r for r in results if r["severity"] == "Violation"]
        warn += [r for r in results if r["severity"] != "Violation"]
        # a violation on a tied entity rejects only when this changeset made it
        if any(r["focus"] not in touched for r in g_reject):
            data_before, back0 = _to_rdflib(before, ids, graphs)
            old = {_key(r) for r in _results(_run(pyshacl, data_before, shapes_graph), back0, gp.owner, shapes_graph)}
            g_reject = [r for r in g_reject if r["focus"] in touched or _key(r) not in old]
        reject += g_reject

    def index_of(r: Dict[str, Any]) -> Optional[int]:
        focus = r["focus"]
        if focus in last:
            return last[focus]
        near = (before.neighbours(focus) | after.neighbours(focus)) & set(last)
        if near:
            return max(last[n] for n in near)
        v = r["value"]
        return last.get(v) if v is not None else None

    def build(r: Dict[str, Any]) -> CommitViolation:
        return CommitViolation(
            shape=r["shape"], shape_name=r["shape_name"], focus=r["focus"], constraint=r["constraint"],
            message=r["message"], severity=r["severity"], path=r["path"], value=r["value"], operation_index=index_of(r),
        )

    def order(v: CommitViolation):
        return (v.operation_index is None, v.operation_index or 0, v.focus, v.shape_name, v.constraint, v.path or "")

    return CommitReport(
        shape_set_digest=shape_set.digest,
        violations=sorted((build(r) for r in reject), key=order),
        warnings=sorted((build(r) for r in warn), key=order),
        touched=len(touched),
        tied=len(tied),
    )


def open_txn(conn, schema: str):
    """IVG's own transaction on ``conn`` (nested in the caller's when it has one): the revision and the entry that
    names the shape set it was validated against are written in it, so both exist or neither does."""
    from iris_vector_graph._write_txn import write_txn

    return write_txn(conn, schema)


def commit_checked(ledger, changeset: Changeset):
    """Check ``changeset`` against the shapes in force, then commit it pinned to the head it was checked against.

    A violation is :class:`ShapeViolationError`; a check that cannot run is :class:`CouldNotValidateError`; both leave
    the head, the history, the tables and the staleness signal as they were, because nothing was sent. A head that moved
    between the check and the commit is :class:`StaleHeadError`; when the caller did not pin a head the check and the
    commit are repeated (up to :data:`MAX_ATTEMPTS`), when it did the error is the caller's to act on."""
    from .client import SHAPELOG_CLASS, _class_value

    reader = ledger._shape_reader()
    pinned_by_caller = changeset.expected_head
    last_stale: Optional[StaleHeadError] = None
    for _attempt in range(MAX_ATTEMPTS):
        head = ledger.head()
        if pinned_by_caller and pinned_by_caller != head.revision_id:
            raise StaleHeadError(
                f"expected_head {pinned_by_caller} but head is {head.revision_id}", current_head=head.revision_id
            )
        try:
            shape_set = reader.read()
        except Exception as e:
            raise CouldNotValidateError(
                f"could not read the registered shapes ({type(e).__name__}: {e}); nothing was recorded",
                reason="read_failed",
            ) from e
        pinned = replace(changeset, expected_head=head.revision_id)
        report = None
        if shape_set:
            try:
                unreadable = ledger.unreadable_items()
            except Exception as e:
                raise CouldNotValidateError(
                    f"could not read which items are recorded as unreadable ({type(e).__name__}: {e}); "
                    "nothing was recorded",
                    reason="read_failed",
                ) from e
            report = check_changeset(
                changeset,
                shape_set,
                ledger._scope_reader(),
                scope_limit=ledger.shape_scope_limit,
                unreadable=unreadable,
                hierarchy_limit=ledger.shape_hierarchy_limit,
            )
            if not report.conforms:
                raise ShapeViolationError(report)
        try:
            with open_txn(ledger._engine.conn, ledger._schema()) as txn:
                result = ledger._commit(pinned, "changeset", txn)
                # a replay or an unchanged answer names a revision that already has its entry (or none): the unchanged
                # one is the old head, never validated against this digest (FR-034, spec 265 story 6)
                if report is not None and not result.replayed and not result.unchanged:
                    answer = str(
                        _class_value(txn.native(), SHAPELOG_CLASS, "Record", result.revision.revision_id, shape_set.digest)
                    )
                    if answer != "ok":
                        raise CouldNotValidateError(
                            f"the shape set the revision was validated against could not be recorded ({answer}); "
                            "the commit was taken back. Redeploy the ledger classes (initialize_schema())",
                            reason="validator_error",
                        )
        except StaleHeadError as e:
            if pinned_by_caller:
                raise
            last_stale = e
            continue
        result.validation = report
        return result
    assert last_stale is not None
    raise last_stale


def adoption_note(ledger, entries) -> Optional[Dict[str, Any]]:
    """What an adoption's record says about the shapes (spec 265 story 5 scenario 7, FR-032): None when no shape is
    registered, else ``{"shape_check": {...}}`` for the adoption's ``source``. An adoption records what the tables
    already hold, so it is never rejected; when that content breaks a shape the violations are in the record, and when
    the check could not be made the record says that, never that it conformed."""
    import json

    def note(**kw):
        return {"shape_check": kw}

    reader = ledger._shape_reader()
    try:
        if not reader.has_shapes():
            return None
        shape_set = reader.read()
        if not shape_set:
            return None
    except Exception as e:
        return note(status="could_not_validate", reason="read_failed", message=f"{type(e).__name__}: {e}")
    ids: Set[str] = set()
    for e in entries:
        if e.entity_kind == "node":
            ids.add(str(e.entity_id))
            continue
        for side in (e.after, e.before):
            try:
                t = json.loads(side) if isinstance(side, str) and side.startswith("{") else None
            except ValueError:
                t = None
            if isinstance(t, dict) and "s" in t:
                ids.update((str(t["s"]), str(t["o"])))
    try:
        report = check_changeset(
            Changeset(actor="system:adoption", actor_type="system"),
            shape_set,
            ledger._scope_reader(),
            scope_limit=ledger.shape_scope_limit,
            unreadable=ledger.unreadable_items(),
            extra_touched=ids,
            hierarchy_limit=ledger.shape_hierarchy_limit,
        )
    except CouldNotValidateError as e:
        return note(status="could_not_validate", reason=e.reason, message=str(e), shape_set_sha256=shape_set.digest)
    except Exception as e:
        return note(
            status="could_not_validate", reason="validator_error", message=f"{type(e).__name__}: {e}",
            shape_set_sha256=shape_set.digest,
        )
    return note(
        status="conforms" if report.conforms else "violations",
        shape_set_sha256=shape_set.digest,
        violations=[v.to_dict() for v in report.violations],
    )


__all__ = [
    "CommitReport",
    "CommitViolation",
    "EdgeRow",
    "LiveScopeReader",
    "Projection",
    "check_changeset",
    "commit_checked",
    "open_txn",
    "DEFAULT_SCOPE_LIMIT",
]
