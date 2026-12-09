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
import struct
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple, Union

from .record_types import KINDS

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
#: Version 2 is a file that carries items that could not be read (spec 265 FR-015); version 3 one that carries typed
#: values (spec 266), with or without such items; version 1 is every other file.
EXPORT_VERSIONS = (1, 2, 3)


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


def node_hash(labels: Labels, props: Mapping[str, Value], unreadable: bool = False) -> bytes:
    """A node: ``{"l": labels, "p": props}``. An unreadable label set is the unreadable leaf in place of ``"l"``.

    ``unreadable``: the node could not be read and holds a label or a property all the same (recorded after the mark);
    it has a third child, ``"u"``, the unreadable leaf. A node that could not be read and holds nothing is
    :func:`unreadable_hash` itself (the caller's: it has no children)."""
    if labels is UNREADABLE:
        lab = unreadable_hash()
    else:
        lab = interior_hash({str(name).encode("utf-8"): _EMPTY_LEAF for name in labels})  # type: ignore[union-attr]
    prop = interior_hash({str(k).encode("utf-8"): _item(v) for k, v in props.items()})
    children = {b"l": lab, b"p": prop}
    if unreadable:
        children[b"u"] = _UNREADABLE_HASH
    return interior_hash(children)


def rel_hash(quals: Mapping[str, Value]) -> bytes:
    """A relationship: ``{"q": qualifiers}``."""
    return interior_hash({b"q": interior_hash({str(k).encode("utf-8"): _item(v) for k, v in quals.items()})})


def parallel_rel_hash(quals_list: Sequence[Mapping[str, Value]]) -> bytes:
    """The relationship entity of a tuple that holds several statements (parallel edges): the hashes of the statements'
    ``rel_hash``, sorted as byte strings, under the names ``u32be(0)``, ``u32be(1)``, ... of one interior node, which is
    the only child, ``"m"``, of the entity. Equal statements stay two entries. One statement is plain ``rel_hash``."""
    if len(quals_list) == 1:
        return rel_hash(quals_list[0])
    hashes = sorted(rel_hash(q) for q in quals_list)
    return interior_hash({b"m": interior_hash({struct.pack(">I", i): h for i, h in enumerate(hashes)})})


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

    def set_node(
        self,
        node_id: str,
        labels: Labels,
        props: Optional[Mapping[str, Value]] = None,
        unreadable: bool = False,
    ) -> None:
        self._put(_NODES, node_key(node_id), node_hash(labels, props or {}, unreadable))

    def set_node_unreadable(self, node_id: str) -> None:
        self._put(_NODES, node_key(node_id), unreadable_hash())

    def remove_node(self, node_id: str) -> None:
        self._put(_NODES, node_key(node_id), None)

    def set_rel(self, key: RelKey, quals: Optional[Mapping[str, Value]] = None) -> None:
        self._put(_RELS, rel_key(*key), rel_hash(quals or {}))

    def set_rels(self, key: RelKey, quals_list: Sequence[Mapping[str, Value]]) -> None:
        """The statements that share one tuple (one is :meth:`set_rel`)."""
        self._put(_RELS, rel_key(*key), parallel_rel_hash(quals_list))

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
            tree.set_node(node_id, v[0], v[1], len(v) > 2 and v[2] is UNREADABLE)
    for key, quals in rels.items():
        if quals is UNREADABLE:
            tree.set_rel_unreadable(key)
        elif isinstance(quals, list):
            tree.set_rels(key, quals)
        else:
            tree.set_rel(key, quals)
    return tree


def state_root_hex(nodes: Mapping[str, Any], rels: Mapping[RelKey, Any]) -> str:
    """The root of a state given as plain data.

    ``nodes``: id -> ``(labels, props)`` (``props``: name -> value) or ``UNREADABLE``; ``rels``: ``(s, p, o, graph)``
    -> quals (name -> value) or ``UNREADABLE``, or a list of quals when the tuple holds several statements (parallel
    edges). A label set or a value may be ``UNREADABLE`` too.
    """
    return _tree_of(nodes, rels).root_hex()


def _plain_of(state) -> Tuple[Dict[str, Tuple[List[str], Dict[str, str]]], Dict[RelKey, Dict[str, str]]]:
    """A GraphState as the export lists it: one node per id (graphs merged), a relationship per tuple (a list of the
    statements' qualifiers when a tuple holds several)."""
    nodes: Dict[str, Any] = {}
    for nid, ns in state.blind_nodes().items():
        if ns.unreadable:
            # one that holds a label or a property keeps them: (labels, props, UNREADABLE)
            nodes[nid] = (sorted(ns.labels), dict(ns.props), UNREADABLE) if (ns.labels or ns.props) else UNREADABLE
        else:
            nodes[nid] = (UNREADABLE if ns.labels_unreadable else sorted(ns.labels), dict(ns.props))
    rels: Dict[RelKey, Any] = {}
    for st in state.statements.values():
        rels.setdefault(st.tuple, []).append(dict(st.quals))
    rels = {t: (v[0] if len(v) == 1 else v) for t, v in rels.items()}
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
    value, a label set), or ``"unreadable":true`` on a node or ``rel`` line; a file that is not version 2 or 3 has no
    markers, and a marker in it is refused. Version 3 (spec 266) may also write a value as ``{"type", "value"}``,
    read here as its text: the root hashes text only (rule L2).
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
                # a node line may hold what was recorded after the mark (plan-unreadable-with-state.md); a rel holds none
                extra = [k for k in (("quals",) if kind == "node" else ("labels", "props", "quals")) if line.get(k)]
                if extra:
                    raise ValueError(f"{where}: an unreadable {kind} line holds no {', '.join(extra)}")
            if kind == "node":
                labels = _labels_of(line.get("labels"), version, where)
                props = {str(k): _value(v, version, where) for k, v in (line.get("props") or {}).items()}
                if marked and (labels is UNREADABLE or UNREADABLE in props.values()):
                    raise ValueError(f"{where}: an unreadable node line holds no unreadable label set or property")
                nodes[str(line["id"])] = (
                    ((labels, props, UNREADABLE) if (labels or props) else UNREADABLE) if marked else (labels, props)
                )
            else:
                graph = line.get("graph")
                key = (str(line["s"]), str(line["p"]), str(line["o"]), None if graph is None else str(graph))
                quals = (
                    UNREADABLE
                    if marked
                    else {str(k): _value(v, version, where) for k, v in (line.get("quals") or {}).items()}
                )
                if key not in rels:
                    rels[key] = quals
                elif quals is UNREADABLE or rels[key] is UNREADABLE:
                    rels[key] = UNREADABLE
                elif isinstance(rels[key], list):
                    rels[key].append(quals)
                else:
                    rels[key] = [rels[key], quals]  # a second line at a tuple: parallel statements
    return state_root_hex(nodes, rels)


#: The export versions that may mark an item that could not be read (spec 265; 266's version 3 too).
_MARKED_VERSIONS = (2, 3)


def _is_marker(v: Any) -> bool:
    return isinstance(v, dict) and list(v) == ["unreadable"] and v["unreadable"] is True


def _marked(line: Dict[str, Any], version: Any, where: str) -> bool:
    """Whether a node or rel line is itself an unreadable item (``"unreadable":true``)."""
    if "unreadable" not in line:
        return False
    if version not in _MARKED_VERSIONS:
        raise ValueError(f"{where}: an unreadable marker in a file that is not export version 2 or 3")
    if line["unreadable"] is not True:
        raise ValueError(f"{where}: 'unreadable' must be true, got {line['unreadable']!r}")
    return True


def _labels_of(v: Any, version: Any, where: str) -> Any:
    if _is_marker(v):
        if version not in _MARKED_VERSIONS:
            raise ValueError(f"{where}: an unreadable marker in a file that is not export version 2 or 3")
        return UNREADABLE
    if v is not None and not isinstance(v, list):
        raise ValueError(f"{where}: labels must be a list or the unreadable marker, got {v!r}")
    return [str(x) for x in v or []]


def _value(v: Any, version: Any, where: str) -> Any:
    if isinstance(v, dict):
        if version in _MARKED_VERSIONS and _is_marker(v):
            return UNREADABLE
        if version not in _MARKED_VERSIONS and "unreadable" in v:
            raise ValueError(f"{where}: an unreadable marker in a file that is not export version 2 or 3")
        if version == 3 and set(v) == {"type", "value"} and isinstance(v["value"], str) and v["type"] in KINDS:
            return v["value"]  # spec 266: a typed value; the root hashes its text (rule L2)
        raise ValueError(f"{where}: a value must be a string, a typed value (version 3) or the unreadable marker, "
                         f"got {v!r}")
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
            elif ns.unreadable and not (ns.labels or ns.props):
                self.tree.set_node_unreadable(nid)
            else:
                self.tree.set_node(
                    nid, UNREADABLE if ns.labels_unreadable else sorted(ns.labels), ns.props, ns.unreadable
                )
        for t in self._rels:
            sts = self.state.statements_at(t)
            if sts:
                self.tree.set_rels(t, [st.quals for st in sts])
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


# --------------------------------------------------------------------------- #
# the root after each revision, and checking the roots a ledger recorded
# --------------------------------------------------------------------------- #

#: The attribute of the record a redaction revision writes for a run of revisions whose roots it can no longer
#: reproduce: ``op`` ``redact``, entity kind ``revision``, the first seq in ``entity_id``, the last in ``new``.
REDACTED_ROOTS_ATTR = "state_root"


def redacted_note_range(record) -> Optional[Tuple[int, int]]:
    """The ``(first, last)`` seqs a redaction note names, or None when the record is not such a note."""
    if record.op != "redact" or record.entity_kind != "revision" or record.attr != REDACTED_ROOTS_ATTR:
        return None
    try:
        first, last = int(record.entity_id), int(record.new)
    except (TypeError, ValueError):
        raise ValueError(f"revision {record.seq}, record {record.ordinal}: a redaction note names no range of revisions") from None
    if first < 1 or last < first:
        raise ValueError(f"revision {record.seq}, record {record.ordinal}: a redaction note names the range {first}..{last}")
    return first, last


def redacted_root_seqs(records: Iterable[Any]) -> Set[int]:
    """The revisions whose recorded roots a redaction says can no longer be recomputed (spec 265 FR-043)."""
    out: Set[int] = set()
    for r in records:
        rng = redacted_note_range(r)
        if rng is not None:
            out.update(range(rng[0], rng[1] + 1))
    return out


def replay_with_roots(records: Iterable[Any], wanted: Optional[Iterable[int]] = None):
    """Fold ``records`` (in ``(seq, ordinal)`` order) into a graph state and note the root after each wanted revision.

    Returns ``(state, {seq: root hex}, redacted seqs)``. ``wanted`` None is every revision that has a record; a wanted
    revision with no record of its own has the root of the one before it (the state did not move). The state is what
    :func:`~iris_vector_graph.ledger.replay.reconstruct` returns, built in the same pass.
    """
    tracker = StateRootTracker()
    pending = sorted(set(wanted)) if wanted is not None else None
    roots: Dict[int, str] = {}
    redacted: Set[int] = set()
    cur: Optional[int] = None
    for r in records:
        if pending is None:
            if cur is not None and r.seq != cur:
                roots[cur] = tracker.root_hex()
        else:
            # the state now is the state after the revision before this record's: wanted ones up to it are closed
            while pending and pending[0] < r.seq:
                roots[pending.pop(0)] = tracker.root_hex()
        cur = r.seq
        rng = redacted_note_range(r)
        if rng is not None:
            redacted.update(range(rng[0], rng[1] + 1))
        tracker.apply(r)
    if pending is None:
        if cur is not None:
            roots[cur] = tracker.root_hex()
    else:
        while pending:
            roots[pending.pop(0)] = tracker.root_hex()
    return tracker.state, roots, redacted


def roots_by_revision(records: Iterable[Any], wanted: Optional[Iterable[int]] = None) -> Dict[int, str]:
    """``{seq: state root after that revision}`` from a replay of ``records``; see :func:`replay_with_roots`."""
    return replay_with_roots(records, wanted)[1]


@dataclass(frozen=True)
class RootFailure:
    """One recorded root that does not check. ``found`` is the replay's root, ``expected`` the one recorded."""

    kind: str
    seq: int
    found: Optional[str] = None
    expected: Optional[str] = None
    detail: str = ""

    def __str__(self) -> str:
        text = f"{self.kind} at revision {self.seq}"
        if self.detail:
            text += f": {self.detail}"
        if self.found is not None or self.expected is not None:
            text += f" (found {self.found}, expected {self.expected})"
        return text


@dataclass
class RootReport:
    """What checking the recorded state roots found (spec 265 FR-005b, FR-042).

    ``status``: ``ok``, ``mismatch`` (at least one failure) or ``none`` (the ledger recorded no root: nothing to check,
    not a failure). ``checked`` counts the revisions with a recorded root; ``redacted`` the ones a redaction names whose
    root the replay no longer reproduces (neither a pass nor a failure); ``not_recorded`` the revisions with no root.
    """

    status: str
    failures: List[RootFailure] = field(default_factory=list)
    checked: int = 0
    redacted: List[int] = field(default_factory=list)
    not_recorded: int = 0

    @property
    def ok(self) -> bool:
        return self.status != "mismatch"


def check_roots(
    head: int, recorded: Mapping[int, str], replayed: Mapping[int, str], redacted_seqs: Iterable[int] = ()
) -> RootReport:
    """Compare each recorded root with the replay's. ``recorded``/``replayed``: seq -> root hex; ``redacted_seqs``: what
    the redaction revisions name. A root the replay does not reproduce is ``redacted`` when a redaction names its
    revision and a failure otherwise."""
    named = set(redacted_seqs)
    report = RootReport(status="none")
    for seq in range(1, head + 1):
        want = recorded.get(seq)
        if not want:
            report.not_recorded += 1
            continue
        report.checked += 1
        got = replayed.get(seq)
        if got == want:
            continue
        if seq in named:
            report.redacted.append(seq)
        else:
            report.failures.append(
                RootFailure(
                    "state_root_mismatch", seq, got, want,
                    "the root recorded with the revision is not the root of a replay of the history to it",
                )
            )
    for seq in sorted(s for s in recorded if recorded[s] and s > head or s < 1):
        report.failures.append(
            RootFailure("state_root_beyond_head", seq, None, recorded[seq], f"a root is recorded for a revision beyond the head ({head})")
        )
    if report.failures:
        report.status = "mismatch"
    elif report.checked or report.redacted:
        report.status = "ok"
    return report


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
    "roots_by_revision",
    "replay_with_roots",
    "redacted_root_seqs",
    "redacted_note_range",
    "check_roots",
    "RootReport",
    "RootFailure",
    "REDACTED_ROOTS_ATTR",
]
