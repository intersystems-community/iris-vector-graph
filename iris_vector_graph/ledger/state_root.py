"""The state root of a graph: a SHA-256 Merkle tree over graph state only (spec 265, FR-008).

The construction is published in ``docs/ledger-state-root.md``; this module is its reference implementation, and
``tests/unit/test_480_ledger_state_root.py`` checks it against a second implementation written from that document
alone. Read the document before changing anything here: a change to the construction changes every root.

Nothing in this module reads a ledger, a revision id, a statement id or a clock. A graph state goes in, 32 bytes come
out, and the same state gives the same root whichever ledger holds it, however it was built, and whichever tool
(this one or one written from the document) computes it.

Hash operations are counted (:data:`METER`): the budget test of SC-005 asserts how many SHA-256 operations a
change costs, which does not depend on how fast the machine is.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple, Union

# --------------------------------------------------------------------------- #
# the construction's constants (docs/ledger-state-root.md, "Hashes")
# --------------------------------------------------------------------------- #

TAG_LEAF = b"\x00"
TAG_INTERIOR = b"\x01"
TAG_UNREADABLE = b"\x02"

#: Hex digits of SHA-256(key) that place an entity in the tree: one digit per level, four levels.
BUCKET_LEVELS = 4

#: The export format this module reads (spec 263).
EXPORT_FORMAT = "ivg-ledger-export"
#: Version 2 is a file that carries items that could not be read (spec 265 FR-015); version 1 is every other file.
EXPORT_VERSIONS = (1, 2)


class _Unreadable:
    """The value of an item someone tried to read and could not. One value, whatever the reason."""

    _instance: Optional["_Unreadable"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "UNREADABLE"

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


UNREADABLE = _Unreadable()

Value = Union[str, _Unreadable]
Labels = Union[Iterable[str], _Unreadable]

#: A relationship's identity: (subject, predicate, object, graph); graph None is the default graph.
RelKey = Tuple[str, str, str, Optional[str]]


# --------------------------------------------------------------------------- #
# the meter
# --------------------------------------------------------------------------- #


class _Reading:
    ops = 0
    bytes = 0


class HashMeter:
    """Counts SHA-256 operations and the bytes they absorbed."""

    def __init__(self) -> None:
        self.ops = 0
        self.bytes = 0

    @contextmanager
    def measure(self) -> Iterator[_Reading]:
        reading = _Reading()
        ops0, bytes0 = self.ops, self.bytes
        try:
            yield reading
        finally:
            reading.ops = self.ops - ops0
            reading.bytes = self.bytes - bytes0


METER = HashMeter()


def _sha(data: bytes) -> bytes:
    METER.ops += 1
    METER.bytes += len(data)
    return hashlib.sha256(data).digest()


# Constants are hashed once, outside the meter: a reader may cache them.
_EMPTY_LEAF = hashlib.sha256(TAG_LEAF).digest()
_UNREADABLE_HASH = hashlib.sha256(TAG_UNREADABLE).digest()
_EMPTY_INTERIOR = hashlib.sha256(TAG_INTERIOR).digest()


# --------------------------------------------------------------------------- #
# nodes of the tree
# --------------------------------------------------------------------------- #


def leaf_hash(value: str) -> bytes:
    """``SHA-256(0x00 || utf8(value))``."""
    if value == "":
        return _EMPTY_LEAF
    return _sha(TAG_LEAF + value.encode("utf-8"))


def unreadable_hash() -> bytes:
    """``SHA-256(0x02)``: the leaf of an item that could not be read. It names no reason."""
    return _UNREADABLE_HASH


def interior_hash(children: Mapping[bytes, bytes]) -> bytes:
    """``SHA-256(0x01 || for each child by name bytes: u32be(len(name)) || name || child hash)``."""
    if not children:
        return _EMPTY_INTERIOR
    out = [TAG_INTERIOR]
    for name in sorted(children):
        out.append(len(name).to_bytes(4, "big"))
        out.append(name)
        out.append(children[name])
    return _sha(b"".join(out))


def _item(value: Value) -> bytes:
    return unreadable_hash() if value is UNREADABLE else leaf_hash(value)  # type: ignore[arg-type]


def node_hash(labels: Labels, props: Mapping[str, Value]) -> bytes:
    """A node: ``{"l": labels, "p": props}``. An unreadable label set is the unreadable leaf in place of ``"l"``."""
    if labels is UNREADABLE:
        lab = unreadable_hash()
    else:
        lab = interior_hash({str(name).encode("utf-8"): _EMPTY_LEAF for name in labels})  # type: ignore[union-attr]
    prop = interior_hash({str(k).encode("utf-8"): _item(v) for k, v in props.items()})
    return interior_hash({b"l": lab, b"p": prop})


def rel_hash(quals: Mapping[str, Value]) -> bytes:
    """A relationship: ``{"q": qualifiers}``."""
    return interior_hash({b"q": interior_hash({str(k).encode("utf-8"): _item(v) for k, v in quals.items()})})


def _enc(text: str) -> bytes:
    raw = text.encode("utf-8")
    return str(len(raw)).encode("ascii") + b":" + raw


def node_key(node_id: str) -> bytes:
    """A node's name in the tree: the UTF-8 bytes of its id."""
    return node_id.encode("utf-8")


def rel_key(s: str, p: str, o: str, graph: Optional[str]) -> bytes:
    """A relationship's name: three length-prefixed strings, then ``-`` (default graph) or ``+`` and the graph."""
    return _enc(s) + _enc(p) + _enc(o) + (b"-" if graph is None else b"+" + _enc(graph))


def bucket_path(key: bytes) -> str:
    """Where an entity lives: the first :data:`BUCKET_LEVELS` hex digits of ``SHA-256(key)``."""
    return _sha(key).hex()[:BUCKET_LEVELS]


# --------------------------------------------------------------------------- #
# the tree, maintained incrementally
# --------------------------------------------------------------------------- #

_NODES, _RELS = "n", "r"


class StateTree:
    """A state root that is updated, not recomputed.

    Entities (nodes, relationships) sit at the leaves of a fixed-depth tree whose path is taken from the hash of the
    entity's key, so a change re-hashes the entity, four bucket levels, the kind's root and the top: a bounded number
    of hash operations that does not grow with the graph. Changes are applied lazily; :meth:`root` (or leaving
    :meth:`batch`) hashes each touched bucket once, however many of its entities changed.
    """

    def __init__(self) -> None:
        # kind -> path -> {name bytes: hash}. A path of BUCKET_LEVELS digits holds entities; shorter paths hold buckets.
        self._buckets: Dict[str, Dict[str, Dict[bytes, bytes]]] = {_NODES: {}, _RELS: {}}
        self._kind_root: Dict[str, bytes] = {_NODES: _EMPTY_INTERIOR, _RELS: _EMPTY_INTERIOR}
        self._dirty: Dict[str, Set[str]] = {_NODES: set(), _RELS: set()}
        self._top: Optional[bytes] = None

    # -- writes -------------------------------------------------------------

    def _put(self, kind: str, key: bytes, entity: Optional[bytes]) -> None:
        path = bucket_path(key)
        bucket = self._buckets[kind].setdefault(path, {})
        if entity is None:
            bucket.pop(key, None)
        else:
            bucket[key] = entity
        self._dirty[kind].add(path)
        self._top = None

    def set_node(self, node_id: str, labels: Labels, props: Optional[Mapping[str, Value]] = None) -> None:
        self._put(_NODES, node_key(node_id), node_hash(labels, props or {}))

    def set_node_unreadable(self, node_id: str) -> None:
        self._put(_NODES, node_key(node_id), unreadable_hash())

    def remove_node(self, node_id: str) -> None:
        self._put(_NODES, node_key(node_id), None)

    def set_rel(self, key: RelKey, quals: Optional[Mapping[str, Value]] = None) -> None:
        self._put(_RELS, rel_key(*key), rel_hash(quals or {}))

    def set_rel_unreadable(self, key: RelKey) -> None:
        self._put(_RELS, rel_key(*key), unreadable_hash())

    def remove_rel(self, key: RelKey) -> None:
        self._put(_RELS, rel_key(*key), None)

    @contextmanager
    def batch(self) -> Iterator["StateTree"]:
        """Changes inside are hashed once, at the end, each touched bucket once."""
        yield self
        self.flush()

    # -- hashing ------------------------------------------------------------

    def flush(self) -> None:
        for kind in (_NODES, _RELS):
            dirty = self._dirty[kind]
            if not dirty:
                continue
            buckets = self._buckets[kind]
            level = {p for p in dirty}
            for depth in range(BUCKET_LEVELS, 0, -1):
                parents: Set[str] = set()
                for path in level:
                    bucket = buckets.get(path)
                    parent_path, digit = path[:-1], path[-1].encode("ascii")
                    parent = buckets.setdefault(parent_path, {})
                    if not bucket:
                        buckets.pop(path, None)
                        parent.pop(digit, None)
                    else:
                        parent[digit] = interior_hash(bucket)
                    parents.add(parent_path)
                level = parents
            root_children = buckets.get("")
            if not root_children:
                buckets.pop("", None)
                self._kind_root[kind] = _EMPTY_INTERIOR
            else:
                self._kind_root[kind] = interior_hash(root_children)
            dirty.clear()

    def root(self) -> bytes:
        self.flush()
        if self._top is None:
            self._top = interior_hash({b"n": self._kind_root[_NODES], b"r": self._kind_root[_RELS]})
        return self._top

    def root_hex(self) -> str:
        return self.root().hex()


# --------------------------------------------------------------------------- #
# whole states
# --------------------------------------------------------------------------- #


def _tree_of(nodes: Mapping[str, Any], rels: Mapping[RelKey, Any]) -> StateTree:
    tree = StateTree()
    for node_id, v in nodes.items():
        if v is UNREADABLE:
            tree.set_node_unreadable(node_id)
        else:
            tree.set_node(node_id, v[0], v[1])
    for key, quals in rels.items():
        if quals is UNREADABLE:
            tree.set_rel_unreadable(key)
        else:
            tree.set_rel(key, quals)
    return tree


def state_root_hex(nodes: Mapping[str, Any], rels: Mapping[RelKey, Any]) -> str:
    """The root of a state given as plain data.

    ``nodes``: id -> ``(labels, props)`` (``props``: name -> value) or ``UNREADABLE``; ``rels``: ``(s, p, o, graph)``
    -> quals (name -> value) or ``UNREADABLE``. A label set or a value may be ``UNREADABLE`` too.
    """
    return _tree_of(nodes, rels).root_hex()


def _plain_of(state) -> Tuple[Dict[str, Tuple[List[str], Dict[str, str]]], Dict[RelKey, Dict[str, str]]]:
    """A GraphState as the export lists it: one node per id (graphs merged), a relationship per tuple."""
    nodes: Dict[str, Any] = {}
    for nid, ns in state.blind_nodes().items():
        if ns.unreadable:
            nodes[nid] = UNREADABLE
        else:
            nodes[nid] = (UNREADABLE if ns.labels_unreadable else sorted(ns.labels), dict(ns.props))
    rels: Dict[RelKey, Any] = {}
    for st in state.statements.values():
        rels[(st.s, st.p, st.o, st.graph)] = dict(st.quals)
    for t in state.unreadable_rels:
        rels[t] = UNREADABLE
    return nodes, rels


def state_root_of(state) -> str:
    """The root of a :class:`~iris_vector_graph.ledger.replay.GraphState` (a reconstruction)."""
    nodes, rels = _plain_of(state)
    return state_root_hex(nodes, rels)


def state_root_from_export(path: str) -> str:
    """The root of a ledger export file (spec 263, 265), read the way a tool outside IVG would read it.

    The header line is optional (4.7.x files have none) and a ``stmt_id`` on a ``rel`` line is ignored. A header of
    another format or a version this module does not know is refused, as the importer refuses it (263 FR-006). Version 2
    marks an item that could not be read as ``{"unreadable":true}`` where its value would be (a property or qualifier
    value, a label set), or ``"unreadable":true`` on a node or ``rel`` line; a file that is not version 2 has no
    markers, and a marker in it is refused.
    """
    nodes: Dict[str, Any] = {}
    rels: Dict[RelKey, Any] = {}
    version = None
    with open(path, "r", encoding="utf-8", newline="") as f:
        for line_no, raw in enumerate(f, 1):
            raw = raw.rstrip("\n")
            if not raw:
                continue
            line = json.loads(raw)
            kind = line.get("type")
            where = f"{path}:{line_no}"
            if kind == "header":
                v = line.get("version")
                # an integer, as the importer reads it: 2.0 and True are not versions
                if line.get("format") != EXPORT_FORMAT or type(v) is not int or v not in EXPORT_VERSIONS:
                    raise ValueError(
                        f"{where}: export format {line.get('format')!r} version {line.get('version')!r} "
                        f"is not one this reader knows (version {EXPORT_VERSIONS} of {EXPORT_FORMAT!r})"
                    )
                version = line["version"]
                continue
            if kind not in ("node", "rel"):
                raise ValueError(f"{where}: unknown line type {kind!r}")
            marked = _marked(line, version, where)
            if marked:
                extra = [k for k in ("labels", "props", "quals") if line.get(k)]
                if extra:
                    raise ValueError(f"{where}: an unreadable {kind} line holds no {', '.join(extra)}")
            if kind == "node":
                nodes[str(line["id"])] = (
                    UNREADABLE
                    if marked
                    else (
                        _labels_of(line.get("labels"), version, where),
                        {str(k): _value(v, version, where) for k, v in (line.get("props") or {}).items()},
                    )
                )
            else:
                graph = line.get("graph")
                key = (str(line["s"]), str(line["p"]), str(line["o"]), None if graph is None else str(graph))
                rels[key] = (
                    UNREADABLE
                    if marked
                    else {str(k): _value(v, version, where) for k, v in (line.get("quals") or {}).items()}
                )
    return state_root_hex(nodes, rels)


def _is_marker(v: Any) -> bool:
    return isinstance(v, dict) and list(v) == ["unreadable"] and v["unreadable"] is True


def _marked(line: Dict[str, Any], version: Any, where: str) -> bool:
    """Whether a node or rel line is itself an unreadable item (``"unreadable":true``)."""
    if "unreadable" not in line:
        return False
    if version != 2:
        raise ValueError(f"{where}: an unreadable marker in a file that is not export version 2")
    if line["unreadable"] is not True:
        raise ValueError(f"{where}: 'unreadable' must be true, got {line['unreadable']!r}")
    return True


def _labels_of(v: Any, version: Any, where: str) -> Any:
    if _is_marker(v):
        if version != 2:
            raise ValueError(f"{where}: an unreadable marker in a file that is not export version 2")
        return UNREADABLE
    if v is not None and not isinstance(v, list):
        raise ValueError(f"{where}: labels must be a list or the unreadable marker, got {v!r}")
    return [str(x) for x in v or []]


def _value(v: Any, version: Any, where: str) -> Any:
    if isinstance(v, dict):
        if version == 2 and _is_marker(v):
            return UNREADABLE
        if version != 2 and "unreadable" in v:
            raise ValueError(f"{where}: an unreadable marker in a file that is not export version 2")
        raise ValueError(f"{where}: a value must be a string or the unreadable marker, got {v!r}")
    return _text(v)


def _text(v: Any) -> str:
    if not isinstance(v, str):
        raise ValueError(f"a property or qualifier value must be a string, got {type(v).__name__}")
    return v


# --------------------------------------------------------------------------- #
# following a ledger's records
# --------------------------------------------------------------------------- #


class StateRootTracker:
    """A reconstruction and its state root, kept together as records are applied.

    ``apply`` folds a record into the graph state and notes which entity it touched; ``root`` re-hashes the touched
    entities only. A commit of k changed entities costs about k times a bounded path, not the size of the graph.
    """

    def __init__(self) -> None:
        from .replay import GraphState

        self.state = GraphState()
        self.tree = StateTree()
        self._nodes: Set[str] = set()
        self._rels: Set[RelKey] = set()

    def apply(self, record) -> None:
        from .replay import contributes, _parse_tuple

        if not contributes(record):
            return
        if record.entity_kind == "node":
            self._nodes.add(record.entity_id)
        else:
            known = self.state.statements.get(record.entity_id)
            if known is not None:
                self._rels.add(known.tuple)
            elif record.entity_id.startswith("{"):
                # a relationship named by its tuple: a mark on one that was not live, or a delete that resolves it
                self._rels.add(_parse_tuple(record.entity_id))
            elif record.is_unreadable_mark and record.attr == "" and record.prior:
                self._rels.add(_parse_tuple(record.prior))
            if record.op == "create_rel":
                self._rels.add(_parse_tuple(record.new))
        self.state.apply(record)

    def _refresh(self) -> None:
        for nid in self._nodes:
            ns = self.state.blind_node(nid)
            if ns is None:
                self.tree.remove_node(nid)
            elif ns.unreadable:
                self.tree.set_node_unreadable(nid)
            else:
                self.tree.set_node(nid, UNREADABLE if ns.labels_unreadable else sorted(ns.labels), ns.props)
        for t in self._rels:
            sid = self.state.stmt_for_tuple(t)
            st = self.state.statements.get(sid) if sid is not None else None
            if st is not None:
                self.tree.set_rel(t, st.quals)
            elif t in self.state.unreadable_rels:
                self.tree.set_rel_unreadable(t)
            else:
                self.tree.remove_rel(t)
        self._nodes.clear()
        self._rels.clear()

    def root(self) -> bytes:
        self._refresh()
        return self.tree.root()

    def root_hex(self) -> str:
        return self.root().hex()


__all__ = [
    "UNREADABLE",
    "StateTree",
    "StateRootTracker",
    "HashMeter",
    "METER",
    "leaf_hash",
    "unreadable_hash",
    "interior_hash",
    "node_hash",
    "rel_hash",
    "node_key",
    "rel_key",
    "bucket_path",
    "state_root_hex",
    "state_root_of",
    "state_root_from_export",
]
