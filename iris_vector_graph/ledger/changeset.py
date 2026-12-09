"""Changeset builder, wire format, canonical JSON and fingerprint (spec 213, R14).

The wire format is defined by ``contracts/changeset.schema.json``. All stored
values are strings (exact stored representation, FR-014a). The idempotency
fingerprint covers ``{actor, actor_type, ops}`` only (clarification Q2).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .errors import ChangesetOperationError, EmptyChangesetError
from .observation import Observation
from .record_types import ledger_value, plain

REVISION_ID_SENTINEL = "$REVISION_ID"
"""Placeholder value for post_commit_properties that is substituted with the
actual revision_id assigned by the server after a successful commit.

Usage::

    cs = Changeset(
        actor="ingest", actor_type="ingest",
        post_commit_properties={"audit-node": {"committed_rev": REVISION_ID_SENTINEL}},
    )
    result = engine.ledger.commit(cs)
    # audit-node.committed_rev == result.revision.revision_id
"""

RESERVED_PROPERTIES = frozenset({"id", "__graph"})

ACTOR_TYPES = ("human", "agent", "system", "ingest")

#: Why an item could not be read (spec 265 FR-012): a small closed set. The reason is metadata kept with the record;
#: it is not part of the state, the diff or the state root, so two reasons for one item are one state.
UNREADABLE_REASONS = ("error", "timeout", "refused", "unavailable")


@dataclass(frozen=True)
class OpRef:
    """Reference to a relationship created or upserted earlier in the same changeset."""

    index: int


TupleRef = Union[Tuple[str, str, str], Tuple[str, str, str, Optional[str]]]
RelRefLike = Union[str, TupleRef, OpRef]


def _typed_value(value: Any, op_index: int, what: str) -> Tuple[str, str]:
    """(canonical text, kind) of a value an op sends (spec 266, contracts/ledger-format.md)."""
    try:
        kind, text = ledger_value(value)
    except TypeError as exc:
        raise ChangesetOperationError(op_index, f"{what}: unsupported value type {exc}") from None
    except ValueError:
        raise ChangesetOperationError(
            op_index, f"{what}: NaN and infinities cannot be stored inside a list or map"
        ) from None
    return text, kind


def _typed_map(values: Optional[Dict[str, Any]], op_index: int, what: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """({key: text}, {key: kind}) of a property or qualifier map; a None value is no entry."""
    texts: Dict[str, str] = {}
    kinds: Dict[str, str] = {}
    for k, v in (values or {}).items():
        if v is None:
            continue
        texts[str(k)], kinds[str(k)] = _typed_value(v, op_index, f"{what} {k}")
    return texts, kinds


#: The kinds a namespace without typed storage cannot hold: 4.8.0's changeset refused them.
UNTYPED_REFUSED = ("null", "list", "map")

#: The store each value-carrying op writes, for the fingerprint's plain-string rule: (single-value ops, map ops).
_NODE_OPS = {"set_prop", "create_node", "upsert_node"}
_REL_OPS = {"set_qual", "create_rel", "upsert_rel", "replace_quals"}


def _fingerprint_op(op: Dict[str, Any]) -> Dict[str, Any]:
    """`op` as the fingerprint has it: the kind of a string 4.8.0 reads as that string is left out (and an empty
    ``types``), so an op holding only such strings keeps the fingerprint 4.8.0 gave it."""
    out = dict(op)
    if op.get("op") in _NODE_OPS:
        store = "node"
    elif op.get("op") in _REL_OPS:
        store = "rel"
    else:
        return out
    if "type" in out and plain(out["type"], out.get("value", ""), store):
        del out["type"]
    if "types" in out:
        values = out.get("props" if store == "node" else "quals") or {}
        kept = {k: kind for k, kind in out["types"].items() if not plain(kind, values.get(k, ""), store)}
        if kept:
            out["types"] = kept
        else:
            del out["types"]
    return out


def _check_reserved(key: str, op_index: int) -> None:
    if key in RESERVED_PROPERTIES:
        raise ChangesetOperationError(
            op_index, f"reserved_property: '{key}' may not be set or removed"
        )


def _tuple_wire(t: Sequence[Any]) -> Dict[str, Any]:
    if len(t) == 3:
        s, p, o = t
        g = None
    elif len(t) == 4:
        s, p, o, g = t
    else:
        raise ValueError("relationship tuple must be (source, type, target[, graph])")
    return {"s": str(s), "p": str(p), "o": str(o), "graph": None if g in (None, "") else str(g)}


def _rel_ref(ref: Optional[RelRefLike], stmt_id: Optional[str]) -> Dict[str, Any]:
    if (ref is None) == (stmt_id is None):
        raise ValueError("exactly one of ref (tuple or OpRef) or stmt_id must be given")
    if stmt_id is not None:
        return {"stmt_id": str(stmt_id)}
    if isinstance(ref, OpRef):
        return {"op_ref": int(ref.index)}
    if isinstance(ref, str):
        return {"stmt_id": ref}
    if isinstance(ref, (tuple, list)):
        return {"tuple": _tuple_wire(ref)}
    raise TypeError(f"unsupported relationship reference: {ref!r}")


@dataclass
class Changeset:
    """Ordered collection of structural mutations plus commit metadata."""

    actor: str
    actor_type: str
    message: Optional[str] = None
    source: Optional[Dict[str, Any]] = None
    correlation_id: Optional[str] = None
    expected_head: Optional[str] = None
    idempotency_key: Optional[str] = None
    ops: List[Dict[str, Any]] = field(default_factory=list)
    auto_stub_missing_nodes: bool = False
    post_commit_properties: Dict[str, Dict[str, str]] = field(default_factory=dict)
    #: Where the state this changeset records was read from (spec 265 story 8): an ``Observation`` or a dict with
    #: ``instance``, ``connection`` and ``read_ms``. Revision metadata only: not in the fingerprint, the diff or the
    #: state root. A connection descriptor that holds a credential is refused (``ObservationCredentialError``).
    observation: Optional[Any] = None

    # -- internal -----------------------------------------------------------

    def _add(self, op: Dict[str, Any]) -> int:
        self.ops.append(op)
        return len(self.ops) - 1

    @property
    def _next_index(self) -> int:
        return len(self.ops)

    # -- node operations ------------------------------------------------------

    def create_node(
        self,
        node_id: str,
        labels: Optional[Sequence[str]] = None,
        properties: Optional[Dict[str, Any]] = None,
    ) -> "Changeset":
        idx = self._next_index
        op: Dict[str, Any] = {"op": "create_node", "id": str(node_id)}
        if labels:
            op["labels"] = [str(lbl) for lbl in labels]
        self._add(self._with_props(op, properties, idx))
        return self

    def upsert_node(
        self,
        node_id: str,
        labels: Optional[Sequence[str]] = None,
        properties: Optional[Dict[str, Any]] = None,
    ) -> "Changeset":
        idx = self._next_index
        op: Dict[str, Any] = {"op": "upsert_node", "id": str(node_id)}
        if labels:
            op["labels"] = [str(lbl) for lbl in labels]
        self._add(self._with_props(op, properties, idx))
        return self

    @staticmethod
    def _with_props(op: Dict[str, Any], properties: Optional[Dict[str, Any]], idx: int) -> Dict[str, Any]:
        for k in properties or {}:
            _check_reserved(str(k), idx)
        texts, kinds = _typed_map(properties, idx, "property")
        if texts:
            op["props"], op["types"] = texts, kinds
        return op

    def delete_node(self, node_id: str, mode: str = "strict") -> "Changeset":
        if mode not in ("strict", "detach"):
            raise ValueError("mode must be 'strict' or 'detach'")
        self._add({"op": "delete_node", "id": str(node_id), "mode": mode})
        return self

    def add_label(self, node_id: str, label: str) -> "Changeset":
        self._add({"op": "add_label", "id": str(node_id), "label": str(label)})
        return self

    def remove_label(self, node_id: str, label: str) -> "Changeset":
        self._add({"op": "remove_label", "id": str(node_id), "label": str(label)})
        return self

    def set_property(self, node_id: str, key: str, value: Any) -> "Changeset":
        idx = self._next_index
        _check_reserved(str(key), idx)
        text, kind = _typed_value(value, idx, f"property {key}")
        self._add({"op": "set_prop", "id": str(node_id), "key": str(key), "value": text, "type": kind})
        return self

    def remove_property(self, node_id: str, key: str) -> "Changeset":
        idx = self._next_index
        _check_reserved(str(key), idx)
        self._add({"op": "remove_prop", "id": str(node_id), "key": str(key)})
        return self

    # -- relationship operations ---------------------------------------------

    @staticmethod
    def _with_quals(op: Dict[str, Any], qualifiers: Optional[Dict[str, Any]], idx: int,
                    always: bool = False) -> Dict[str, Any]:
        texts, kinds = _typed_map(qualifiers, idx, "qualifier")
        if texts or always:
            op["quals"] = texts
        if texts:
            op["types"] = kinds
        return op

    def create_relationship(
        self,
        source: str,
        rel_type: str,
        target: str,
        qualifiers: Optional[Dict[str, Any]] = None,
        graph: Optional[str] = None,
    ) -> OpRef:
        if self.auto_stub_missing_nodes:
            _existing = {op.get("id") for op in self.ops if "id" in op}
            for nid in (source, target):
                if nid not in _existing:
                    self.upsert_node(nid)
        idx = self._next_index
        op: Dict[str, Any] = {
            "op": "create_rel",
            "tuple": _tuple_wire((source, rel_type, target, graph)),
        }
        return OpRef(self._add(self._with_quals(op, qualifiers, idx)))

    def upsert_relationship(
        self,
        source: str,
        rel_type: str,
        target: str,
        qualifiers: Optional[Dict[str, Any]] = None,
        graph: Optional[str] = None,
    ) -> OpRef:
        idx = self._next_index
        op: Dict[str, Any] = {
            "op": "upsert_rel",
            "tuple": _tuple_wire((source, rel_type, target, graph)),
        }
        return OpRef(self._add(self._with_quals(op, qualifiers, idx)))

    def delete_relationship(
        self, ref: Optional[RelRefLike] = None, *, stmt_id: Optional[str] = None
    ) -> "Changeset":
        self._add({"op": "delete_rel", "ref": _rel_ref(ref, stmt_id)})
        return self

    def set_qualifier(
        self,
        ref: Optional[RelRefLike] = None,
        key: str = "",
        value: Any = None,
        *,
        stmt_id: Optional[str] = None,
    ) -> "Changeset":
        idx = self._next_index
        if not key:
            raise ValueError("qualifier key is required")
        text, kind = _typed_value(value, idx, f"qualifier {key}")
        self._add({"op": "set_qual", "ref": _rel_ref(ref, stmt_id), "key": str(key), "value": text, "type": kind})
        return self

    def replace_qualifiers(
        self,
        ref: Optional[RelRefLike] = None,
        *,
        stmt_id: Optional[str] = None,
        qualifiers: Optional[Dict[str, Any]] = None,
    ) -> "Changeset":
        idx = self._next_index
        op = {"op": "replace_quals", "ref": _rel_ref(ref, stmt_id)}
        self._add(self._with_quals(op, qualifiers, idx, always=True))
        return self

    def remove_qualifier(
        self, ref: Optional[RelRefLike] = None, *, stmt_id: Optional[str] = None, key: str = ""
    ) -> "Changeset":
        if not key:
            raise ValueError("qualifier key is required")
        self._add({"op": "remove_qual", "ref": _rel_ref(ref, stmt_id), "key": str(key)})
        return self

    # -- "could not look" (spec 265 story 2) -----------------------------------

    def _mark(self, item: str, reason: str, detail: Optional[str], **fields: Any) -> "Changeset":
        idx = self._next_index
        if reason not in UNREADABLE_REASONS:
            raise ChangesetOperationError(
                idx, f"unknown_unreadable_reason: {reason!r}; one of {', '.join(UNREADABLE_REASONS)}"
            )
        if detail is not None and not isinstance(detail, str):
            raise ChangesetOperationError(idx, f"detail must be text, got {type(detail).__name__}")
        op: Dict[str, Any] = {"op": "mark_unreadable", "item": item, **fields, "reason": reason}
        if detail is not None:
            op["detail"] = detail
        self._add(op)
        return self

    def mark_node_unreadable(self, node_id: str, reason: str, detail: Optional[str] = None) -> "Changeset":
        """The node could not be read: not its labels, not its properties, not whether it exists. The live tables
        then hold no row of it (they hold values only); a node with live relationships is refused."""
        return self._mark("node", reason, detail, id=str(node_id))

    def mark_labels_unreadable(self, node_id: str, reason: str, detail: Optional[str] = None) -> "Changeset":
        """The node's label set could not be read. An ``upsert_node`` that names labels resolves it."""
        return self._mark("labels", reason, detail, id=str(node_id))

    def mark_property_unreadable(
        self, node_id: str, key: str, reason: str, detail: Optional[str] = None
    ) -> "Changeset":
        """The property could not be read: not a value, not the empty string, not absent."""
        _check_reserved(str(key), self._next_index)
        return self._mark("prop", reason, detail, id=str(node_id), key=str(key))

    def mark_relationship_unreadable(
        self,
        source: str,
        rel_type: str,
        target: str,
        reason: str,
        detail: Optional[str] = None,
        graph: Optional[str] = None,
    ) -> "Changeset":
        """Whether the relationship exists, and its qualifiers, could not be read. Named by its tuple."""
        return self._mark("rel", reason, detail, tuple=_tuple_wire((source, rel_type, target, graph)))

    def mark_qualifier_unreadable(
        self,
        ref: Optional[RelRefLike] = None,
        key: str = "",
        reason: str = "error",
        detail: Optional[str] = None,
        *,
        stmt_id: Optional[str] = None,
    ) -> "Changeset":
        """One qualifier of a live relationship could not be read."""
        if not key:
            raise ValueError("qualifier key is required")
        return self._mark("qual", reason, detail, ref=_rel_ref(ref, stmt_id), key=str(key))

    # -- validation / serialization -------------------------------------------

    def validate(self) -> None:
        """Client-side checks that need no server: non-empty, op_ref targets valid, observation well-formed and free of
        credentials."""
        if not self.ops:
            raise EmptyChangesetError("changeset has no operations")
        if self.observation is not None:
            Observation.coerce(self.observation)
        for i, op in enumerate(self.ops):
            ref = op.get("ref")
            if isinstance(ref, dict) and "op_ref" in ref:
                j = ref["op_ref"]
                if not (0 <= j < i):
                    raise ChangesetOperationError(
                        i, f"op_ref {j} must point to an earlier operation"
                    )
                if self.ops[j]["op"] not in ("create_rel", "upsert_rel"):
                    raise ChangesetOperationError(
                        i, f"op_ref {j} must point to a create_rel or upsert_rel operation"
                    )

    # -- temporal edge operations (spec-224) ------------------------------------

    def create_temporal_edge(
        self,
        source: str,
        predicate: str,
        target: str,
        *,
        ts: int,
        weight: float = 1.0,
        graph: Optional[str] = None,
        attrs: Optional[Dict[str, Any]] = None,
        mode: str = "update",
    ) -> OpRef:
        """Add a temporal edge write to this changeset.

        The edge will be written inside the ledger's TSTART/TCOMMIT transaction,
        atomically with all structural ops in the same changeset.

        Args:
            source: Source node ID.
            predicate: Relationship type / metric name.
            target: Target node ID.
            ts: Event-time Unix timestamp (integer).
            weight: Edge weight / metric value. Default 1.0.
            graph: Named graph identifier. None = default graph (key 0).
            attrs: Optional key-value attribute dict stored in ``^KG("edgeprop")``.
            mode: Write mode — "update" (default, last-write-wins), "insert"
                (fail if key exists), or "skip" (no-op if key exists).
        """
        op: Dict[str, Any] = {
            "op": "create_temporal_edge",
            "tuple": {"s": str(source), "p": str(predicate), "o": str(target), "graph": graph},
            "ts": int(ts),
            "weight": float(weight),
            "attrs": attrs,
            "mode": str(mode),
        }
        return OpRef(self._add(op))

    def to_wire(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "actor": self.actor,
            "actor_type": self.actor_type,
            "message": self.message,
            "source": self.source,
            "correlation_id": self.correlation_id,
            "expected_head": self.expected_head,
            "idempotency_key": self.idempotency_key,
            "ops": [dict(op) for op in self.ops],
        }
        if self.post_commit_properties:
            d["post_commit_properties"] = self.post_commit_properties
        if self.observation is not None:
            d["observation"] = Observation.coerce(self.observation).to_wire()
        return d

    def canonical_json(self) -> str:
        return canonical_dumps(self.to_wire())

    def untyped_json(self) -> Tuple[Optional[str], Optional[Tuple[int, str]]]:
        """The changeset as a 4.8.0 client sends it, for a namespace without typed storage (spec 266): no ``type`` or
        ``types``, each value its text. ``(None, (op_index, reason))`` when an op holds a value 4.8.0 could not send
        (a null, a list or a map), which such a namespace has no way to store."""
        wire = self.to_wire()
        for idx, op in enumerate(wire["ops"]):
            kinds = [op.pop("type")] if "type" in op else []
            kinds += list((op.pop("types", None) or {}).values())
            bad = next((k for k in kinds if k in UNTYPED_REFUSED), None)
            if bad is not None:
                return None, (idx, f"a {bad} value needs typed storage, which this namespace does not have yet: "
                                   "initialize_schema() deploys this release's classes and turns it on")
        return canonical_dumps(wire), None

    def fingerprint(self) -> str:
        """SHA-256 hex digest used for idempotency matching.

        **Included fields**: ``actor``, ``actor_type``, ``ops``.

        **Excluded fields**: ``expected_head``, ``idempotency_key``, ``message``,
        ``correlation_id``, ``committed_at``, and all other session-operational fields.

        Consequence: two ``Changeset`` objects with the same ``actor``, ``actor_type``,
        and ``ops`` but different ``expected_head`` values produce **the same
        fingerprint**. If the first commit is replayed with a different
        ``expected_head``, the server returns ``replayed=True`` rather than
        ``StaleHeadError`` — ``expected_head`` is checked separately, after the
        idempotency check.
        """
        scope = {
            "actor": self.actor,
            "actor_type": self.actor_type,
            "ops": [_fingerprint_op(op) for op in self.ops],
        }
        return hashlib.sha256(canonical_dumps(scope).encode("utf-8")).hexdigest()


def canonical_dumps(obj: Any) -> str:
    """Byte-stable JSON: sorted keys, no insignificant whitespace, UTF-8 preserved (R14)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


__all__ = [
    "Changeset",
    "OpRef",
    "RESERVED_PROPERTIES",
    "ACTOR_TYPES",
    "UNREADABLE_REASONS",
    "canonical_dumps",
]
