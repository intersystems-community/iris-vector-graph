"""Client-side replay: records → GraphState, diff, reconstruction, verification (spec 213, R9).

Everything here is pure Python over an iterator of :class:`MutationRecord`, so it is
unit-testable without IRIS. The SQL helpers at the bottom read the ledger tables and
the ``Graph_KG.ledger_records`` procedure through a DB-API connection.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple, Union

from .append_only import RedactionAccount
from .errors import LedgerVerificationReadError, ReconstructionTooLargeError
from .record_types import REL_FLOAT_LEAVES, TypedText, kind_of, record_kinds, typed
from ..typed_kinds import rel_reading_480
from . import state_root as _state_root
from .state_root import UNREADABLE, _Unreadable

RESERVED_PROPERTIES = frozenset({"id", "__graph"})
RECORD_PAGE = 5_000
# Spec 256: the op of a tombstone, and the entity kind of a redaction revision's records.
REDACTED_OP = "redacted"
REVISION_KIND = "revision"
REDACTION_IN_PROGRESS = "redaction_in_progress"
COULD_NOT_VERIFY = "could_not_verify"
# Spec 265 story 2. An item someone tried to read and could not is recorded by an operation of its own, never by a
# value: `attr` says what ("" the whole entity, "labels", "prop:<key>", "qual:<key>") and `new` holds the reason and
# detail as JSON (metadata, not state). An operation that resolves an unreadable item carries the flag below.
MARK_UNREADABLE = "mark_unreadable"
PRIOR_UNREADABLE = "prior_unreadable"


def contributes(r: "MutationRecord") -> bool:
    """False for records that carry no graph content: tombstones and redaction-audit records."""
    return not (r.redacted or r.entity_kind == REVISION_KIND)


# --------------------------------------------------------------------------- #
# records
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class MutationRecord:
    seq: int
    ordinal: int
    op: str
    entity_kind: str
    entity_id: str
    attr: str
    prior: Optional[str]
    new: Optional[str]
    graph: Optional[str]
    flags: List[str] = field(default_factory=list)
    # Spec 256: a tombstone has op "redacted", no id, attribute, values or graph, the
    # SHA-256 of the canonical record it replaced, and that record's op.
    digest: Optional[str] = None
    redacted_op: Optional[str] = None

    @property
    def redacted(self) -> bool:
        return self.op == REDACTED_OP

    @property
    def prior_kind(self) -> Optional[str]:
        """Spec 266: the kind of the prior value a typed (version 2) record carries in its flags; None untyped."""
        return record_kinds(self.flags)[0]

    @property
    def new_kind(self) -> Optional[str]:
        """Spec 266: the kind of the new value a typed record carries; None for a version 1 record."""
        return record_kinds(self.flags)[1]

    @property
    def version(self) -> int:
        """2 for a record with type flags (``rv=2``), 1 for every other (4.8.0's canonical bytes)."""
        return record_kinds(self.flags)[2]

    @property
    def is_unreadable_mark(self) -> bool:
        """The record says an item could not be read (spec 265 FR-012)."""
        return self.op == MARK_UNREADABLE

    @property
    def prior_unreadable(self) -> bool:
        """The item this record changes was unreadable before it: the record resolves it (scenarios 4 and 5)."""
        return PRIOR_UNREADABLE in self.flags

    def _reason_object(self) -> Dict[str, Any]:
        if not self.is_unreadable_mark or not self.new:
            return {}
        try:
            obj = json.loads(self.new)
        except ValueError:
            return {}
        return obj if isinstance(obj, dict) else {}

    @property
    def unreadable_reason(self) -> Optional[str]:
        """Why the item could not be read (``error``, ``timeout``, ``refused``, ``unavailable``): metadata only."""
        return self._reason_object().get("reason")

    @property
    def unreadable_detail(self) -> Optional[str]:
        return self._reason_object().get("detail") or None

    @classmethod
    def from_row(cls, row) -> "MutationRecord":
        # 14 columns since spec 256 (digest, redacted_op); a server without it sends 12.
        (seq, ordinal, op, kind, eid, attr, prior, prior_null, new, new_null, graph, flags) = row[:12]
        digest, redacted_op = (row[12], row[13]) if len(row) >= 14 else (None, None)
        flag_list = [f for f in str(flags or "").split(",") if f]
        # SQL sends a record text of "" as NULL and of $Char(0) as ''. A typed record means the string "\x00" by
        # $Char(0); a 4.8.0 record is read as 4.8.0 reads it, both as "".
        nul = "\x00" if record_kinds(flag_list)[2] == 2 else ""

        def text(value, is_null):
            if int(is_null or 0):
                return None
            if value is None:
                return ""
            if value == "":
                return nul
            return str(value)

        return cls(
            seq=int(seq),
            ordinal=int(ordinal),
            op=str(op),
            entity_kind=str(kind),
            entity_id=str(eid),
            attr=str(attr or ""),
            prior=text(prior, prior_null),
            new=text(new, new_null),
            graph=_graph_key(graph),
            flags=flag_list,
            digest=str(digest) if digest else None,
            redacted_op=str(redacted_op) if redacted_op else None,
        )

    @classmethod
    def from_wire(cls, d: Dict[str, Any]) -> "MutationRecord":
        return cls(
            seq=int(d["seq"]),
            ordinal=int(d["ordinal"]),
            op=str(d["op"]),
            entity_kind=str(d["entity_kind"]),
            entity_id=str(d["entity_id"]),
            attr=str(d.get("attr") or ""),
            prior=d.get("prior"),
            new=d.get("new"),
            graph=d.get("graph") or None,
            flags=list(d.get("flags") or []),
            digest=d.get("digest") or None,
            redacted_op=d.get("redacted_op") or None,
        )

    def to_wire(self) -> Dict[str, Any]:
        wire = {
            "seq": self.seq,
            "ordinal": self.ordinal,
            "op": self.op,
            "entity_kind": self.entity_kind,
            "entity_id": self.entity_id,
            "attr": self.attr,
            "prior": self.prior,
            "new": self.new,
            "graph": self.graph,
            "flags": list(self.flags),
        }
        if self.redacted:
            wire["digest"] = self.digest
            wire["redacted_op"] = self.redacted_op
        return wire


# --------------------------------------------------------------------------- #
# graph state (reconstruction model)
# --------------------------------------------------------------------------- #


@dataclass
class NodeState:
    labels: Set[str] = field(default_factory=set)
    props: Dict[str, str] = field(default_factory=dict)
    # A default-graph node the replay made only because a ledger write put a label or property in the default graph
    # for a node that only a named graph holds (NodeExists reads every graph, the write is the default graph's).
    implicit: bool = field(default=False, compare=False, repr=False)
    # Spec 265. ``unreadable``: the whole node could not be read (it has no labels or properties in the state);
    # ``labels_unreadable``: its label set could not be read. A property that could not be read is
    # ``props[key] is UNREADABLE``: present in the state, with no value, never ``""`` and never absent.
    unreadable: bool = False
    labels_unreadable: bool = False


@dataclass
class StmtState:
    s: str
    p: str
    o: str
    graph: Optional[str]
    quals: Dict[str, str] = field(default_factory=dict)
    # Spec 265: a relationship that could not be read at all (``GraphState.unreadable_rels``). A qualifier that could
    # not be read is ``quals[key] is UNREADABLE``.
    unreadable: bool = False

    @property
    def tuple(self) -> Tuple[str, str, str, Optional[str]]:
        return (self.s, self.p, self.o, self.graph)


#: The default graph's spellings: None, "", and $Char(0), which the genesis writes and IRIS stores for SQL's ''.
_DEFAULT_GRAPH = (None, "", "\x00")


def _graph_key(g: Optional[str]) -> Optional[str]:
    """A statement's graph as the comparison keys it: None for the default graph, however it was spelled."""
    return None if g in _DEFAULT_GRAPH else str(g)


def _parse_tuple(text: Optional[str]) -> Tuple[str, str, str, Optional[str]]:
    d = json.loads(text or "{}")
    return (
        str(d.get("s", "")),
        str(d.get("p", "")),
        str(d.get("o", "")),
        _graph_key(d.get("graph")),
    )


def _tuple_text(t: Tuple[str, str, str, Optional[str]]) -> str:
    """A relationship's tuple as the canonical JSON the ledger and the comparison use as its identity."""
    return json.dumps({"graph": t[3], "o": t[2], "p": t[1], "s": t[0]}, sort_keys=True, separators=(",", ":"))


def _copy_node(ns: NodeState) -> NodeState:
    return NodeState(set(ns.labels), dict(ns.props), unreadable=ns.unreadable, labels_unreadable=ns.labels_unreadable)


def _merge_node(cur: NodeState, ns: NodeState) -> None:
    """Fold a named graph's node into the one the export lists for the id: the default graph's value wins, a node
    that could not be read stays so."""
    if cur.unreadable:
        return
    if ns.unreadable:
        cur.unreadable, cur.labels, cur.props, cur.labels_unreadable = True, set(), {}, False
        return
    cur.labels |= ns.labels
    cur.labels_unreadable = cur.labels_unreadable or ns.labels_unreadable
    for k, v in ns.props.items():
        cur.props.setdefault(k, v)


class GraphState:
    """Logical structural graph: nodes (labels, props) and statements (tuple, quals).

    ``nodes`` holds the default graph's nodes by id. A named graph's node is ``graph_nodes[(graph, id)]``: the same id
    in two graphs is two nodes, as it is in the tables (4.7.2; before it the replay kept one node per id).
    """

    def __init__(self) -> None:
        self.nodes: Dict[str, NodeState] = {}
        self.graph_nodes: Dict[Tuple[str, str], NodeState] = {}
        self.statements: Dict[str, StmtState] = {}
        # The statement a by-tuple lookup answers: the latest live statement of the tuple.
        self._stmt_by_tuple: Dict[Tuple[str, str, str, Optional[str]], str] = {}
        # Every live statement of a tuple, in the order they were created (apply keeps it; a state filled by hand has
        # none). A statement is identified by its id: several may share a tuple (parallel edges, told apart by their
        # qualifiers), so a tuple is not an identity and never stands for one statement.
        self._sids_by_tuple: Dict[Tuple[str, str, str, Optional[str]], Dict[str, None]] = {}
        self._named_ids: Dict[str, int] = {}
        # (graph, id) of every endpoint of an edge row in a named graph (read_canonical) and, in a replay, of every
        # statement ever created there, deleted or not (apply): the node rows those edges needed. See compare().
        self.implied_endpoints: Set[Tuple[str, str]] = set()
        # Spec 265: relationships that could not be read, by tuple. Not in ``statements``: nothing is known of them.
        self.unreadable_rels: Dict[Tuple[str, str, str, Optional[str]], StmtState] = {}

    @property
    def entity_count(self) -> int:
        return len(self.nodes) + len(self.graph_nodes) + len(self.statements) + len(self.unreadable_rels)

    def shed_content(self) -> None:
        """Drop the labels, properties and qualifiers held, keeping every entity (and an implicit node's content, which
        decides whether the node stays). What is left counts the entities and nothing else."""
        for node in list(self.nodes.values()) + list(self.graph_nodes.values()):
            if not node.implicit:
                node.labels = set()
                node.props = {}
        for st in self.statements.values():
            st.quals = {}

    def apply_counting(self, r: MutationRecord) -> None:
        """``apply`` after ``shed_content``: a record that only changes content (a label, a property, a qualifier) of an
        entity that is there changes no count and is not kept. Every other record is applied as it is."""
        if contributes(r):
            if r.entity_kind == "rel" and r.op in ("set_qual", "remove_qual"):
                return
            if r.entity_kind == "node" and r.op in ("add_label", "remove_label", "set_prop", "remove_prop"):
                graph = _graph_key(r.graph)
                node = self.nodes.get(r.entity_id) if graph is None else self.graph_nodes.get((graph, r.entity_id))
                if node is not None and not node.implicit:
                    return
        self.apply(r)

    def stmt_for_tuple(self, t: Tuple[str, str, str, Optional[str]]) -> Optional[str]:
        """The latest live statement of the tuple (the one a record that names the tuple means)."""
        return self._stmt_by_tuple.get(t)

    def statements_at(self, t: Tuple[str, str, str, Optional[str]]) -> List["StmtState"]:
        """Every live statement of the tuple, oldest first (a state that ``apply`` built)."""
        return [self.statements[sid] for sid in self._sids_by_tuple.get(t, ()) if sid in self.statements]

    def _index_stmt(self, sid: str, st: "StmtState") -> None:
        self._sids_by_tuple.setdefault(st.tuple, {})[sid] = None
        self._stmt_by_tuple[st.tuple] = sid

    def _unindex_stmt(self, sid: str, st: "StmtState") -> None:
        """Take one statement out of its tuple's entries; the tuple answers with its latest remaining statement."""
        t = st.tuple
        bucket = self._sids_by_tuple.get(t)
        if bucket is not None:
            bucket.pop(sid, None)
            if not bucket:
                del self._sids_by_tuple[t]
        if self._stmt_by_tuple.get(t) == sid:
            if bucket:
                self._stmt_by_tuple[t] = next(reversed(bucket))
            else:
                del self._stmt_by_tuple[t]

    def _drop_tuple(self, t: Tuple[str, str, str, Optional[str]]) -> None:
        """Take out every statement of a tuple."""
        for sid in list(self._sids_by_tuple.pop(t, ())):
            self.statements.pop(sid, None)
        sid = self._stmt_by_tuple.pop(t, None)
        if sid is not None:
            self.statements.pop(sid, None)

    def blind_nodes(self) -> Dict[str, NodeState]:
        """One node per id, the graphs merged: the default graph's value wins, a named graph adds what it has.

        What the export lists (its node lines carry no graph) and what ``nodes`` held before 4.7.2.
        """
        if not self.graph_nodes:
            return self.nodes
        out = {nid: _copy_node(ns) for nid, ns in self.nodes.items()}
        for (_g, nid), ns in sorted(self.graph_nodes.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            _merge_node(out.setdefault(nid, NodeState()), ns)
        return out

    def blind_node(self, nid: str) -> Optional[NodeState]:
        """:meth:`blind_nodes` for one id (None when no graph holds it)."""
        base = self.nodes.get(nid)
        if nid not in self._named_ids:
            return base
        cur = _copy_node(base) if base is not None else NodeState()
        found = base is not None
        for (_g, gid), ns in sorted(self.graph_nodes.items()):
            if gid == nid:
                found = True
                _merge_node(cur, ns)
        return cur if found else None

    def _set_named(self, graph: str, nid: str, node: NodeState) -> None:
        if (graph, nid) not in self.graph_nodes:
            self._named_ids[nid] = self._named_ids.get(nid, 0) + 1
        self.graph_nodes[(graph, nid)] = node

    def _drop_named(self, graph: str, nid: str) -> None:
        if self.graph_nodes.pop((graph, nid), None) is not None:
            left = self._named_ids.get(nid, 1) - 1
            if left > 0:
                self._named_ids[nid] = left
            else:
                self._named_ids.pop(nid, None)

    def apply(self, r: MutationRecord) -> None:
        if not contributes(r):
            return
        op = r.op
        if r.entity_kind == "node":
            graph = _graph_key(r.graph)
            if op == "create_node":
                # a node that could not be read and holds what was recorded since: creating it ends the flag and keeps
                # that (specs/265-graph-version-control/plan-unreadable-with-state.md, rule 3)
                old = self.nodes.get(r.entity_id) if graph is None else self.graph_nodes.get((graph, r.entity_id))
                node = NodeState(set(old.labels), dict(old.props)) if old is not None and old.unreadable else NodeState()
                if graph is None:
                    self.nodes[r.entity_id] = node
                else:
                    self._set_named(graph, r.entity_id, node)
            elif op == "delete_node":
                if graph is None:
                    self.nodes.pop(r.entity_id, None)
                else:
                    self._drop_named(graph, r.entity_id)
            elif op == MARK_UNREADABLE:
                self._mark_node(r, graph)
            else:
                node = self.nodes.get(r.entity_id) if graph is None else self.graph_nodes.get((graph, r.entity_id))
                if node is None and graph is None and r.entity_id in self._named_ids:
                    # a ledger write to the default graph of a node only a named graph holds: orphan rows
                    node = self.nodes[r.entity_id] = NodeState(implicit=True)
                if node is None:
                    return
                # an unreadable node takes the write and stays unreadable (plan-unreadable-with-state.md, rule 2)
                if op == "add_label":
                    if node.labels_unreadable:
                        # a label named while the set was unreadable states the set (the server allows it only
                        # through upsert_node): it is the first of the labels the node has
                        node.labels_unreadable = False
                        node.labels = set()
                    node.labels.add(r.attr)
                elif op == "remove_label":
                    if not node.labels_unreadable:
                        node.labels.discard(r.attr)
                elif op == "set_prop":
                    node.props[r.attr] = typed(r.new, r.new_kind) if r.new is not None else ""
                elif op == "remove_prop":
                    node.props.pop(r.attr, None)
                if node.implicit and not node.labels and not node.props:
                    del self.nodes[r.entity_id]
            return
        # relationship
        if op == "create_rel":
            s, p, o, g = _parse_tuple(r.new)
            if g is not None:
                self.implied_endpoints.update(((g, s), (g, o)))
            st = StmtState(s, p, o, g)
            # A statement is its id: an id used again replaces its statement, and the old tuple loses it. Statements
            # that share a tuple stay separate (parallel edges, told apart by their qualifiers).
            old = self.statements.get(r.entity_id)
            if old is not None:
                self._unindex_stmt(r.entity_id, old)
            self.statements[r.entity_id] = st
            self._index_stmt(r.entity_id, st)
            self.unreadable_rels.pop(st.tuple, None)
        elif op == "delete_rel":
            if r.entity_id.startswith("{"):
                # by tuple: resolves an unreadable relationship to absent (the statement identity is not live)
                self.unreadable_rels.pop(_parse_tuple(r.entity_id), None)
                return
            st = self.statements.pop(r.entity_id, None)
            if st is not None:
                self._unindex_stmt(r.entity_id, st)
        elif op == MARK_UNREADABLE:
            self._mark_rel(r)
        else:
            st = self.statements.get(r.entity_id)
            if st is None:
                return
            if op == "set_qual":
                st.quals[r.attr] = typed(r.new, r.new_kind) if r.new is not None else ""
            elif op == "remove_qual":
                st.quals.pop(r.attr, None)

    def _mark_node(self, r: MutationRecord, graph: Optional[str]) -> None:
        """A node, its label set or one property could not be read (spec 265 FR-012)."""
        if r.attr == "":
            node = NodeState(unreadable=True)
            if graph is None:
                self.nodes[r.entity_id] = node
            else:
                self._set_named(graph, r.entity_id, node)
            return
        node = self.nodes.get(r.entity_id) if graph is None else self.graph_nodes.get((graph, r.entity_id))
        if node is None or node.unreadable:
            return
        if r.attr == "labels":
            node.labels = set()
            node.labels_unreadable = True
        elif r.attr.startswith("prop:"):
            node.props[r.attr[5:]] = UNREADABLE

    def _mark_rel(self, r: MutationRecord) -> None:
        """A relationship or one qualifier could not be read. The record names a live statement by id, or a
        relationship that was not live (or never known) by its tuple."""
        if r.attr.startswith("qual:"):
            st = self.statements.get(r.entity_id)
            if st is not None:
                st.quals[r.attr[5:]] = UNREADABLE
            return
        st = self.statements.pop(r.entity_id, None)
        if st is not None:
            self._unindex_stmt(r.entity_id, st)
            t = st.tuple
        elif r.entity_id.startswith("{"):
            t = _parse_tuple(r.entity_id)
        elif r.prior:
            t = _parse_tuple(r.prior)
        else:
            return
        # the relationship at the tuple could not be read: nothing is known of any statement there
        self._drop_tuple(t)
        if t[3] is not None:
            self.implied_endpoints.update(((t[3], t[0]), (t[3], t[2])))
        self.unreadable_rels[t] = StmtState(t[0], t[1], t[2], t[3], unreadable=True)

    def unreadable_items(self) -> List[Tuple[str, str, str]]:
        """What this state holds that could not be read, as ``(kind, id, attr)``: for a node its id and ``""``
        (the node), ``"labels"`` or ``"prop:<key>"``; for a relationship its tuple as canonical JSON and ``""`` or
        ``"qual:<key>"``. Sorted. A reader that returns a graph can say which of its items it did not see."""
        out: List[Tuple[str, str, str]] = []
        for nid, ns in sorted(self.blind_nodes().items()):
            if ns.unreadable:
                out.append(("node", nid, ""))
                continue
            if ns.labels_unreadable:
                out.append(("node", nid, "labels"))
            out.extend(("node", nid, f"prop:{k}") for k, v in sorted(ns.props.items()) if v is UNREADABLE)
        rels: List[Tuple[Tuple[str, str, str, str], str, str]] = []
        for st in self.statements.values():
            tid = _tuple_text(st.tuple)
            rels.extend(
                ((st.s, st.p, st.o, st.graph or ""), tid, f"qual:{k}") for k, v in st.quals.items() if v is UNREADABLE
            )
        rels.extend(((t[0], t[1], t[2], t[3] or ""), _tuple_text(t), "") for t in self.unreadable_rels)
        out.extend(("rel", tid, attr) for _k, tid, attr in sorted(rels))
        return out

    # -- comparison helpers --------------------------------------------------

    def as_comparable(self) -> Dict[str, Any]:
        def node(n: NodeState) -> Dict[str, Any]:
            return {
                "labels": set(n.labels),
                "props": dict(n.props),
                "unreadable": n.unreadable,
                "labels_unreadable": n.labels_unreadable,
            }

        return {
            "nodes": {
                **{("", nid): node(n) for nid, n in self.nodes.items()},
                **{(g, nid): node(n) for (g, nid), n in self.graph_nodes.items()},
            },
            "rels": {
                st.tuple: {"quals": dict(st.quals), "stmt_id": sid}
                for sid, st in self.statements.items()
            },
            "unreadable_rels": set(self.unreadable_rels),
        }


# --------------------------------------------------------------------------- #
# record iteration / paging
# --------------------------------------------------------------------------- #


def iter_records(
    fetch_page: Callable[[int, int], List[Tuple]], seq_from: int, seq_to: int
) -> Iterator[MutationRecord]:
    """Yield records in (seq, ordinal) order across pages.

    ``fetch_page(seq, ordinal_from)`` returns the next page of raw rows starting at
    that position (bounded by seq_to on the server side); an empty page ends iteration.
    """
    seq, ord_from = seq_from, 1
    while True:
        rows = fetch_page(seq, ord_from)
        if not rows:
            return
        for row in rows:
            rec = MutationRecord.from_row(row)
            if rec.seq > seq_to:
                return
            yield rec
        seq, ord_from = rec.seq, rec.ordinal + 1


def iter_records_sql(
    conn, schema: str, seq_from: int, seq_to: int, page_size: int = RECORD_PAGE
) -> Iterator[MutationRecord]:
    if seq_to < seq_from:
        return iter(())

    def fetch_page(seq: int, ord_from: int) -> List[Tuple]:
        cur = conn.cursor()
        try:
            cur.execute(
                f"SELECT * FROM {schema}.ledger_records(?, ?, ?, ?)",
                [int(seq), int(seq_to), int(ord_from), int(page_size)],
            )
            return [tuple(r) for r in cur.fetchall()]
        finally:
            cur.close()

    return iter_records(fetch_page, seq_from, seq_to)


# --------------------------------------------------------------------------- #
# history (SQL over ledger_revisions)
# --------------------------------------------------------------------------- #

_REV_COLS = (
    "seq, revision_id, parent_id, kind, actor, actor_type, conn_user, committed_ms, "
    "message, source, correlation_id, idempotency_key, op_count, obs_instance, obs_connection, obs_read_ms"
)


def _rev_from_row(row):
    from .client import RevisionInfo

    keys = [c.strip() for c in _REV_COLS.split(",")]
    return RevisionInfo.from_wire(dict(zip(keys, row)))


def fetch_revision_info(conn, schema: str, seq: int):
    cur = conn.cursor()
    try:
        cur.execute(f"SELECT {_REV_COLS} FROM {schema}.ledger_revisions WHERE seq = ?", [int(seq)])
        row = cur.fetchone()
        return _rev_from_row(row) if row else None
    finally:
        cur.close()


def fetch_history(
    conn,
    schema: str,
    *,
    after_seq: int = 0,
    limit: int = 100,
    actor: Optional[str] = None,
    actor_type: Optional[str] = None,
    since_ms: Optional[int] = None,
    until_ms: Optional[int] = None,
    descending: bool = False,
    correlation_id: Optional[str] = None,
    source: Optional[str] = None,
    instance: Optional[str] = None,
):
    from .client import HistoryPage

    where = []
    params: List[Any] = []
    if descending:
        if after_seq:
            where.append("seq < ?")
            params.append(int(after_seq))
    else:
        where.append("seq > ?")
        params.append(int(after_seq))
    if actor is not None:
        where.append("actor = ?")
        params.append(actor)
    if actor_type is not None:
        where.append("actor_type = ?")
        params.append(actor_type)
    if since_ms is not None:
        where.append("committed_ms >= ?")
        params.append(int(since_ms))
    if until_ms is not None:
        where.append("committed_ms <= ?")
        params.append(int(until_ms))
    if correlation_id is not None:
        where.append("correlation_id = ?")
        params.append(correlation_id)
    if source is not None:
        where.append("source = ?")
        params.append(source)
    if instance is not None:
        where.append("obs_instance = ?")
        params.append(instance)
    sql = f"SELECT TOP {int(limit)} {_REV_COLS} FROM {schema}.ledger_revisions"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY seq " + ("DESC" if descending else "ASC")
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        rows = cur.fetchall()
    finally:
        cur.close()
    revs = [_rev_from_row(r) for r in rows]
    nxt = revs[-1].seq if len(revs) == int(limit) and revs else None
    return HistoryPage(revisions=revs, next_after_seq=nxt)


# --------------------------------------------------------------------------- #
# diff
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class DiffEntry:
    entity_kind: str
    entity_id: str
    attr: str  # "" existence; "label:<name>"; "prop:<key>"; "qual:<key>"; "labels" (the label set, unreadable)
    # ``None`` is absent, a string is a value (``""`` too), and ``UNREADABLE`` is "could not be read" (spec 265): a
    # third thing, never turned into either of the first two.
    before: Union[str, None, _Unreadable]
    after: Union[str, None, _Unreadable]
    # A node's graph (4.7.2): None is the default graph. A relationship names its graph in its tuple, not here.
    graph: Optional[str] = None

    def inverse(self) -> "DiffEntry":
        return DiffEntry(self.entity_kind, self.entity_id, self.attr, self.after, self.before, self.graph)

    @property
    def before_kind(self) -> Optional[str]:
        """Spec 266: the kind the record of the ``before`` value carried; None for an untyped value or none."""
        return kind_of(self.before)

    @property
    def after_kind(self) -> Optional[str]:
        """Spec 266: the kind the record of the ``after`` value carried; None for an untyped value or none."""
        return kind_of(self.after)

    def changes(self) -> bool:
        """Whether the two sides differ: in text, or (spec 266) in the kind their records carry."""
        return self.before != self.after or self.before_kind != self.after_kind

    @property
    def rel_info(self) -> Optional[Dict[str, Any]]:
        """For relationship diff entries, return the parsed (s, p, o, graph) tuple.

        ``entity_id`` for ``entity_kind == "rel"`` entries is an opaque numeric
        statement-identity string (``^IVG.Ledger("stmt", N)``).  The human-readable
        subject, predicate, object and named graph are encoded in ``after`` for
        create_rel records and in ``before`` for delete_rel records as a JSON string
        of the form ``{"s": "...", "p": "...", "o": "...", "graph": "..."}``.

        Returns ``None`` for non-relationship entries or when both ``after`` and
        ``before`` are ``None``.
        """
        if self.entity_kind != "rel":
            return None
        # the tuple is in the side that holds one: ``after`` for a new statement, ``before`` for a deleted one or one
        # that became unreadable; a statement never seen that could not be read names itself by its tuple
        for src in (self.after, self.before, self.entity_id):
            if isinstance(src, str) and src.startswith("{"):
                try:
                    return json.loads(src)
                except ValueError:
                    return None
        return None

    def to_wire(self) -> Dict[str, Any]:
        wire = {
            "entity_kind": self.entity_kind,
            "entity_id": self.entity_id,
            "attr": self.attr,
            "before": _side_wire(self.before),
            "after": _side_wire(self.after),
        }
        if self.graph is not None:
            wire["graph"] = self.graph
        # spec 266: a side's kind, only when its record carried one, so an untyped diff's wire is 4.8.0's
        if self.before_kind is not None:
            wire["before_kind"] = self.before_kind
        if self.after_kind is not None:
            wire["after_kind"] = self.after_kind
        return wire


def _side_wire(v):
    """A diff side on the wire: text, null (absent), or ``{"unreadable": true}`` (could not be read)."""
    return {"unreadable": True} if v is UNREADABLE else v


def _sort_key(e: DiffEntry):
    return (0 if e.entity_kind == "node" else 1, e.entity_id, e.attr, e.graph or "")


@dataclass
class Diff:
    entries: List[DiffEntry] = field(default_factory=list)
    # Spec 256 FR-003: the (seq, ordinal) of every tombstone in the range. A tombstone
    # contributes no entry, and is listed here rather than silently skipped.
    redacted: List[Tuple[int, int]] = field(default_factory=list)

    def inverse(self) -> "Diff":
        return Diff(sorted((e.inverse() for e in self.entries), key=_sort_key), list(self.redacted))

    def to_list(self) -> List[Dict[str, Any]]:
        return [e.to_wire() for e in self.entries]

    def __len__(self) -> int:
        return len(self.entries)

    def __eq__(self, other) -> bool:
        return isinstance(other, Diff) and self.entries == other.entries


class _Lifecycle:
    """Per-entity delta tracking with lifecycle awareness (FR-029, FR-029a)."""

    __slots__ = (
        "existed_before",
        "exists_after",
        "attrs_before",
        "attrs_after",
        "created_in_range",
        "existence_prior",
        "existence_new",
        "prior_unreadable",
        "unreadable_whole",
    )

    def __init__(self) -> None:
        self.existed_before: Optional[bool] = None  # unknown until first record
        self.exists_after: bool = True
        self.attrs_before: Dict[str, Any] = {}  # str, None (absent) or UNREADABLE
        self.attrs_after: Dict[str, Any] = {}
        self.created_in_range = False
        self.existence_prior: Optional[str] = None
        self.existence_new: Any = None
        # spec 265: the entity could not be read before this lifecycle's first record / at some point in the range
        self.prior_unreadable = False
        self.unreadable_whole = False


def compute_diff(records: Iterable[MutationRecord]) -> Diff:
    """Net, lifecycle-aware, totally ordered change over a record range.

    A delete followed by a re-create inside the range yields a deletion entry for the
    first lifecycle and a creation entry for the second (never a silent no-op).
    """
    entries: List[DiffEntry] = []
    # active lifecycle per (kind, id); closed lifecycles are flushed immediately
    live: Dict[Tuple[str, str, Optional[str]], _Lifecycle] = {}

    def flush_closed(kind: str, eid: str, graph: Optional[str], lc: _Lifecycle) -> None:
        # deletion entry for a lifecycle that existed before the range
        if lc.existed_before:
            if lc.unreadable_whole:
                # it could not be read in the range, and what it was before is what the mark's record held
                before: Any = lc.attrs_before.get("")
                before = UNREADABLE if before is None else before
            elif lc.prior_unreadable:
                before = UNREADABLE
            else:
                before = lc.existence_prior if lc.existence_prior is not None else ""
            entries.append(DiffEntry(kind, eid, "", before, None, graph))
        elif lc.prior_unreadable:
            # it could not be read when the range began, was created again and deleted again: it resolved to absent
            entries.append(DiffEntry(kind, eid, "", UNREADABLE, None, graph))
        # any other lifecycle created and deleted inside the range leaves no trace

    def attr_key(op: str, attr: str) -> str:
        if op == MARK_UNREADABLE:
            return attr  # "", "labels", "prop:<key>" or "qual:<key>"
        if op in ("add_label", "remove_label"):
            return f"label:{attr}"
        if op in ("set_prop", "remove_prop"):
            return f"prop:{attr}"
        return f"qual:{attr}"

    redacted: List[Tuple[int, int]] = []
    for r in records:
        if r.redacted:
            redacted.append((r.seq, r.ordinal))
            continue
        if not contributes(r):
            continue
        # a node is per graph; a relationship's record graph is already part of its identity
        graph = _graph_key(r.graph) if r.entity_kind == "node" else None
        key = (r.entity_kind, r.entity_id, graph)
        if r.op in ("create_node", "create_rel"):
            old = live.get(key)
            lc = _Lifecycle()
            if old is not None and old.unreadable_whole and old.existed_before:
                # it could not be read in the range and is created again: one change of an entity that was there
                lc.existed_before = True
                lc.attrs_before[""] = old.attrs_before.get("")
                lc.attrs_after[""] = r.new if r.new is not None else ""
            else:
                lc.existed_before = False
                lc.created_in_range = True
                lc.existence_new = r.new if r.new is not None else ""
                lc.prior_unreadable = r.prior_unreadable or (old is not None and old.prior_unreadable)
            if old is not None and old.unreadable_whole:
                # what was recorded while it could not be read stays when it is created again (plan-unreadable-with-state)
                for ak, after in old.attrs_after.items():
                    if ak != "":
                        lc.attrs_after[ak] = after
                        if lc.existed_before:
                            lc.attrs_before[ak] = old.attrs_before.get(ak)
            live[key] = lc
            continue
        if r.op in ("delete_node", "delete_rel"):
            lc = live.pop(key, None)
            if lc is None:
                lc = _Lifecycle()
                lc.existed_before = True
                lc.prior_unreadable = r.prior_unreadable
            lc.existence_prior = r.prior
            lc.exists_after = False
            flush_closed(r.entity_kind, r.entity_id, graph, lc)
            continue
        # attribute change, or a mark: the item could not be read
        lc = live.get(key)
        if lc is None:
            lc = _Lifecycle()
            lc.existed_before = True
            live[key] = lc
        ak = attr_key(r.op, r.attr)
        if r.is_unreadable_mark and ak == "":
            # the whole entity: what it held before the mark is no longer in the state, and nothing of it is known
            if lc.created_in_range:
                lc.existence_new = UNREADABLE
                lc.attrs_after.clear()
            else:
                lc.attrs_before = {"": lc.attrs_before.get("", r.prior)}
                lc.attrs_after = {"": UNREADABLE}
            lc.unreadable_whole = True
            continue
        if ak not in lc.attrs_before:
            if r.prior_unreadable and lc.existed_before:
                lc.attrs_before[ak] = UNREADABLE
            else:
                lc.attrs_before[ak] = typed(r.prior, r.prior_kind) if lc.existed_before else None
        lc.attrs_after[ak] = UNREADABLE if r.is_unreadable_mark else typed(r.new, r.new_kind)

    # flush live lifecycles
    for (kind, eid, graph), lc in live.items():
        if lc.created_in_range:
            entries.append(
                DiffEntry(
                    kind,
                    eid,
                    "",
                    UNREADABLE if lc.prior_unreadable else None,
                    lc.existence_new if lc.existence_new is not None else "",
                    graph,
                )
            )
            for ak, after in lc.attrs_after.items():
                if after is not None:
                    entries.append(DiffEntry(kind, eid, ak, None, after, graph))
        else:
            for ak, after in lc.attrs_after.items():
                entry = DiffEntry(kind, eid, ak, lc.attrs_before.get(ak), after, graph)
                if entry.changes():
                    entries.append(entry)
    entries.sort(key=_sort_key)
    return Diff(entries, redacted)


# --------------------------------------------------------------------------- #
# reconstruction
# --------------------------------------------------------------------------- #


def reconstruct(records: Iterable[MutationRecord], bound: Optional[int], stream: bool = False):
    """Fold records into a GraphState. Enforces the entity bound (FR-036).

    stream=False → returns GraphState, raising ReconstructionTooLargeError above the bound.
    stream=True  → returns an iterator of ("node", id, NodeState) / ("rel", stmt_id, StmtState).
    """
    state = GraphState()
    peak = 0
    shed = False
    for r in records:
        if shed:
            state.apply_counting(r)
        else:
            state.apply(r)
        peak = max(peak, state.entity_count)
        if bound is not None and not stream and not shed and state.entity_count > bound:
            # Past the bound the answer is a refusal. The replay goes on to learn how large the graph really got (the
            # estimate the refusal names), and keeps only what that count needs: no more labels, properties or
            # qualifiers.
            shed = True
            state.shed_content()
    if shed:
        raise ReconstructionTooLargeError(bound=bound, estimate=peak)
    if not stream:
        return state

    def _gen():
        for nid, ns in state.blind_nodes().items():
            yield ("node", nid, ns)
        for sid, st in state.statements.items():
            yield ("rel", sid, st)
        for t, st in state.unreadable_rels.items():
            yield ("rel", _tuple_text(t), st)

    return _gen()


# --------------------------------------------------------------------------- #
# verification
# --------------------------------------------------------------------------- #


@dataclass
class VerificationReport:
    """What ``verify()`` found, as two findings (spec 265 FR-005).

    ``roots`` is the state root each revision recorded against a replay (spec 265 FR-009, FR-042).
    ``result`` is the store against the replay: ``equal`` or ``diverges``; ``redaction_in_progress`` (spec 256) and
    ``could_not_verify`` (a read the check needed failed: ``unread`` names it) are neither. ``chain`` is the history
    against itself (:class:`~iris_vector_graph.ledger.chain.ChainReport`; None while a redaction runs). ``ok`` is both:
    a store that equals its replay under a history that was edited is not a pass.
    """

    verified_head: str
    verified_seq: int
    result: str  # "equal" | "diverges" | "redaction_in_progress" (spec 256) | "could_not_verify" (spec 265)
    differences: List[DiffEntry] = field(default_factory=list)
    classification: Optional[str] = None  # "unrecorded_writes" | "ledger_inconsistency"
    adoption_revision: Any = None
    chain: Any = None
    #: The recorded state roots against a replay (:class:`~iris_vector_graph.ledger.state_root.RootReport`); None while
    #: a redaction runs.
    roots: Any = None
    #: The tombstones the history holds against the redaction revisions that account for them
    #: (:class:`~iris_vector_graph.ledger.append_only.RedactionReport`, spec 265 story 7); None while a redaction runs.
    redactions: Any = None
    unread: List[str] = field(default_factory=list)

    @property
    def equal(self) -> bool:
        return self.result == "equal"

    @property
    def ok(self) -> bool:
        return (
            self.equal
            and self.chain is not None
            and self.chain.intact
            and (self.roots is None or self.roots.ok)
            and (self.redactions is None or self.redactions.ok)
        )


class _TableValue(str):
    """A qualifier's text as the tables hold it, with the JSON value it was read from.

    The genesis (ObjectScript) spells a JSON number the way IRIS does (``.8``, ``-.25``, ``1`` for 1.0, ``.00001``,
    ``10000000000000000000000`` for 1e22) and a nested value in IRIS's compact form; Python spells them ``0.8``,
    ``-0.25``, ``1.0``, ``1e-05``, ``1e+22``. The comparison asks :func:`_qual_same`, which reads the ledger's text
    as the value it names, so a graph bulk-loaded with a fractional weight does not diverge with nothing written.
    The text itself (what a difference reports, and what an adoption records) stays as Python spells it.
    """

    __slots__ = ("value",)

    def __new__(cls, text: str, value: Any):
        obj = super().__new__(cls, text)
        obj.value = value
        return obj


_NUMBER_TEXT = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _qualifier_text(v: Any) -> str:
    """A table qualifier's JSON value as the comparison's text (a boolean is ``true``/``false``, as genesis writes it,
    with its kind, so a recorded string ``"true"`` is not it)."""
    if isinstance(v, bool):
        return TypedText("true" if v else "false", "boolean")
    if isinstance(v, (dict, list)):
        return _TableValue(json.dumps(v, separators=(",", ":"), ensure_ascii=False), v)
    if isinstance(v, int) or (isinstance(v, float) and math.isfinite(v)):
        return _TableValue(str(v), v)
    return str(v)


def _json_equal(a: Any, b: Any) -> bool:
    """JSON equality: 1 equals 1.0, true is not 1, and key order does not matter."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def _qual_same(ledger: Optional[str], table: Optional[str]) -> bool:
    """Whether the ledger's qualifier text and the tables' name the same value.

    Spec 266: a typed record of a string names a string, and one of another kind names no string. The table's leaf is
    a string when it is a JSON string 4.8.0 reads as a string, or one its marker calls a string (``read_canonical``
    gives every other JSON string, and a boolean, the kind it reads as)."""
    lk, tk = kind_of(ledger), kind_of(table)
    # spec 266: a relationship float NaN or infinity is stored as the JSON string "NAN", "INF" or "-INF"
    if lk == "float" and tk != "string" and table == REL_FLOAT_LEAVES.get(str(ledger)):
        return True
    if lk is not None and table is not None:
        table_is_string = tk == "string" or (tk is None and not isinstance(table, _TableValue))
        if (lk == "string") != table_is_string:
            return False
    if ledger == table:
        return True
    if ledger is None or not isinstance(table, _TableValue):
        return False
    value = table.value
    if isinstance(value, (dict, list)):
        try:
            return _json_equal(json.loads(ledger), value)
        except ValueError:
            return False
    if not _NUMBER_TEXT.fullmatch(ledger):
        return False
    try:
        return Decimal(ledger) == Decimal(str(value)) or float(ledger) == float(value)
    except (InvalidOperation, OverflowError, ValueError):
        return False


def _typed_same(ledger: Optional[str], table: Optional[str]) -> bool:
    """Spec 266: whether a node value a typed record names is the value the tables hold, where the two texts differ.

    A float is compared by value, the sign of zero included: a node float a 4.9.0 writer stores is a ``$DOUBLE``,
    which the two drivers read differently (5.4.0 a Python float, 5.4.1 IRIS's text, ``.5``), and the ledger records
    its FloatText (``0.5``). The string NUL is IRIS's ``''`` (``$Char(0)``), which SQL answers as the empty string; its
    marker tells the two apart, and verify() reads no marker. An untyped record keeps 4.8.0's comparison of texts."""
    kind = kind_of(ledger)
    if kind == "string":
        return str(ledger) == "\x00" and table == ""
    if kind != "float" or table is None:
        return False
    if not (_NUMBER_TEXT.fullmatch(table) or table.lower().lstrip("-") in ("nan", "inf")):
        return False
    try:
        a, b = float(ledger), float(table)
    except ValueError:
        return False
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)


def _prop_same(ledger: Optional[str], table: Optional[str]) -> bool:
    """Whether a node value the ledger records is the value the tables hold.

    Spec 266: a value the driver answers as a float (``read_canonical``) is a ``$DOUBLE``: driver 5.4.0 reads it as a
    Python float and 5.4.1 as IRIS's text (``.80000000000000004441``), the text 4.8.0's genesis records in a version 1
    record. So an untyped record's number text equals it by value, a typed string record names no number, and every
    other untyped record keeps 4.8.0's comparison of texts."""
    double = table.value if isinstance(table, _TableValue) and isinstance(table.value, float) else None
    if double is not None:
        kind = kind_of(ledger)
        if kind == "string":
            return False
        if kind is None and ledger is not None and math.isfinite(double) and _NUMBER_TEXT.fullmatch(ledger):
            try:
                return float(ledger) == double and math.copysign(1.0, float(ledger)) == math.copysign(1.0, double)
            except (OverflowError, ValueError):
                return False
    return ledger == table or _typed_same(ledger, table)


def _plain(text: Optional[str]) -> Optional[str]:
    """A difference reports plain text, not the comparison's :class:`_TableValue`."""
    return None if text is None else str(text)


def canonical_selects(schema: str) -> Dict[str, str]:
    """The statement :func:`read_canonical` sends for each table, keyed by table name.

    Graph.KG.LedgerGenesis.Capture sends the same four texts, with no ORDER BY, and sorts the rows itself (a unit case
    holds the two to each other). An ORDER BY that names an index's leading columns is read through that index, and a
    row inserted ``%NOINDEX`` (``BulkLoader.load_edges``) is in none: the genesis did not record the bulk-loaded edges
    and verify() read them, so an untouched ledger diverged (4.7.3).
    """
    return {
        "nodes": f"SELECT node_id, graph_id FROM {schema}.nodes",
        "rdf_labels": f"SELECT s, label, graph_id FROM {schema}.rdf_labels",
        "rdf_props": f'SELECT s, "key", val, graph_id FROM {schema}.rdf_props',
        "rdf_edges": f"SELECT s, p, o_id, graph_id, qualifiers FROM {schema}.rdf_edges",
    }


def read_canonical(
    conn,
    schema: str,
    tuple_stmt_lookup: Optional[Callable[[Tuple], Optional[str]]] = None,
    rel_markers: Optional[Callable[[Tuple], Dict[str, str]]] = None,
) -> GraphState:
    """Read the governed graph from the canonical tables (reserved props excluded, FR-014b).

    Statement ids come from the ledger's tuple index when a lookup is supplied; live
    edges without an identity get a synthetic key ``tuple:<json>``.

    Spec 266: a qualifier leaf that is a JSON string 4.8.0 reads as another kind (``"0.8"`` is the number 0.8) is a
    string only when its marker says so. ``rel_markers((s, p, o, graph))`` answers the row's marker letters by leaf; it
    is asked once for a row holding such a string, and the leaf carries the kind it reads as.
    """
    st = GraphState()

    def node_of(graph_id, nid) -> NodeState:
        g = _graph_key(graph_id)
        if g is None:
            return st.nodes.setdefault(nid, NodeState())
        return st.graph_nodes.setdefault((g, nid), NodeState())

    sql = canonical_selects(schema)
    cur = conn.cursor()
    try:
        # A node is per graph (4.7.2): the same id in two graphs is two nodes, and a row of a named graph is not
        # the default graph's.
        cur.execute(sql["nodes"])
        for nid, graph_id in cur.fetchall():
            node_of(graph_id, nid)
        cur.execute(sql["rdf_labels"])
        for s, label, graph_id in cur.fetchall():
            node_of(graph_id, s).labels.add(label)
        cur.execute(sql["rdf_props"])
        for s, key, val, graph_id in cur.fetchall():
            if key in RESERVED_PROPERTIES:
                continue
            # spec 266: a value the driver answers as a float is a $DOUBLE (driver 5.4.0; 5.4.1 answers IRIS's text)
            node_of(graph_id, s).props[key] = (
                "" if val is None else _TableValue(str(val), val) if isinstance(val, float) else str(val)
            )
        cur.execute(sql["rdf_edges"])
        for s, p, o, g, quals in cur.fetchall():
            g = _graph_key(g)
            if g is not None:
                # every edge row counts, a temporal edge's marked row too: it needs its endpoints' rows in its graph
                st.implied_endpoints.update(((g, s), (g, o)))
            q: Dict[str, str] = {}
            if quals:
                try:
                    parsed = json.loads(quals) if isinstance(quals, str) else dict(quals)
                    if parsed.get("temporal") is True:
                        # A temporal edge's structural row (ADR-0009) is derived from the temporal store, like
                        # ^KG, and is not a governed statement: temporal writes create no revisions (spec 213 US11).
                        continue
                    marks = None
                    for k, v in parsed.items():
                        if v is None:
                            continue
                        text = _qualifier_text(v)
                        if isinstance(v, str):
                            kind = rel_reading_480(json.dumps(v))[0]
                            if kind != "string":
                                if marks is None:
                                    marks = rel_markers((s, p, o, g)) if rel_markers else {}
                                text = TypedText(v, "string" if marks.get(str(k)) == "S" else kind)
                        q[str(k)] = text
                except (ValueError, TypeError) as e:
                    raise LedgerVerificationReadError(
                        f"could not read the qualifiers of the relationship {s} {p} {o} (graph {g}): {e}"
                    ) from e
            t = (s, p, o, g)
            sid = tuple_stmt_lookup(t) if tuple_stmt_lookup else None
            if not sid:
                sid = "tuple:" + json.dumps(
                    {"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":")
                )
            stx = StmtState(s, p, o, g, q)
            st.statements[sid] = stx
            st._stmt_by_tuple[t] = sid
    finally:
        cur.close()
    return st


def compare(replayed: GraphState, canonical: GraphState) -> Tuple[List[DiffEntry], Optional[str]]:
    """Differences from replayed → canonical, with a classification.

    Anything present in the canonical tables that the ledger did not record (or absent
    though the ledger says it exists) is an unrecorded write. Structural disagreements
    inside the ledger itself are reported by the caller as ledger_inconsistency.
    """
    entries: List[DiffEntry] = []
    a, b = replayed.as_comparable(), canonical.as_comparable()
    # An edge in a named graph needs a node row for each endpoint in that graph (rdf_edges' foreign keys, spec 227).
    # A ledger commit registers them without a record (LedgerApply.EnsureEndpoint) and a temporal write makes them
    # too, so a node with no label and no property that an edge row of its own graph names is part of that edge, not
    # a separate node: left out of both sides, so neither a recorded nor an unrecorded one is a difference. The row
    # stays when the edge goes (delete_rel does not remove it), so the ledger's statements, deleted ones too, count
    # with the edge rows the tables hold.
    implied = canonical.implied_endpoints | replayed.implied_endpoints
    for side in (a, b):
        side["nodes"] = {
            k: n
            for k, n in side["nodes"].items()
            if not (
                k[0]
                and k in implied
                and not n["labels"]
                and not n["props"]
                and not n["unreadable"]
                and not n["labels_unreadable"]
            )
        }
    # The live tables hold values only, so a read of them shows an item the ledger says could not be read as absent
    # (spec 265 Open question 2). Absent is what the ledger and the tables agree on; a live value (or row) where the
    # ledger says unreadable is the divergence, reported with the ledger's side as UNREADABLE (FR-016).
    # A default-graph node the tables must hold for a live relationship (the foreign keys) is a row of that
    # relationship: a bare one for an endpoint the ledger holds as unreadable is what the ledger wrote (a relationship
    # created with an unreadable endpoint, plan-unreadable-with-state.md rule 2), not a resolved node.
    endpoints = {x for st in replayed.statements.values() if st.graph is None for x in (st.s, st.o)}
    for key in sorted(set(a["nodes"]) | set(b["nodes"])):
        # a node is per graph: ("", id) is the default graph's, (name, id) a named graph's
        g, nid = key
        graph = g or None
        na, nb = a["nodes"].get(key), b["nodes"].get(key)
        # an unreadable node that holds what was recorded after the mark is compared like a readable one: the tables
        # must hold what is known (the flag itself is the ledger's)
        known = na is not None and na["unreadable"] and bool(na["labels"] or na["props"])
        if na is None or (na["unreadable"] and not known):
            if na is not None and nb is None:
                continue  # unreadable in the ledger, absent in the tables: the same thing
            if na is not None and not g and nid in endpoints and not nb["labels"] and not nb["props"]:
                continue  # the bare row a live relationship needs
            # what the tables hold is an unrecorded node (or, where the ledger says unreadable, a resolved one)
            entries.append(DiffEntry("node", nid, "", UNREADABLE if na is not None else None, "", graph))
            for lbl in sorted(nb["labels"]):
                entries.append(DiffEntry("node", nid, f"label:{lbl}", None, "", graph))
            for k, v in sorted(nb["props"].items()):
                entries.append(DiffEntry("node", nid, f"prop:{k}", None, _plain(v), graph))
            continue
        if nb is None:
            entries.append(DiffEntry("node", nid, "", "", None, graph))
            continue
        for lbl in sorted(na["labels"] ^ nb["labels"]):
            entries.append(
                DiffEntry(
                    "node",
                    nid,
                    f"label:{lbl}",
                    UNREADABLE
                    if na["labels_unreadable"]
                    else ("" if lbl in na["labels"] else None),
                    "" if lbl in nb["labels"] else None,
                    graph,
                )
            )
        for k in sorted(set(na["props"]) | set(nb["props"])):
            va, vb = na["props"].get(k), nb["props"].get(k)
            if va is UNREADABLE:
                if vb is not None:
                    entries.append(DiffEntry("node", nid, f"prop:{k}", UNREADABLE, _plain(vb), graph))
            elif not _prop_same(va, vb):
                entries.append(DiffEntry("node", nid, f"prop:{k}", va, _plain(vb), graph))
    unreadable_a = a["unreadable_rels"]
    for t in sorted(
        set(a["rels"]) | set(b["rels"]) | unreadable_a, key=lambda x: (x[0], x[1], x[2], x[3] or "")
    ):
        ra, rb = a["rels"].get(t), b["rels"].get(t)
        tid = _tuple_text(t)
        if t in unreadable_a:
            if rb is None:
                continue
            entries.append(DiffEntry("rel", tid, "", UNREADABLE, tid))
            for k, v in sorted(rb["quals"].items()):
                entries.append(DiffEntry("rel", tid, f"qual:{k}", None, _plain(v)))
            continue
        if ra is None:
            entries.append(DiffEntry("rel", tid, "", None, tid))
            for k, v in sorted(rb["quals"].items()):
                entries.append(DiffEntry("rel", tid, f"qual:{k}", None, _plain(v)))
            continue
        if rb is None:
            entries.append(DiffEntry("rel", ra["stmt_id"], "", tid, None))
            continue
        for k in sorted(set(ra["quals"]) | set(rb["quals"])):
            va, vb = ra["quals"].get(k), rb["quals"].get(k)
            if va is UNREADABLE:
                if vb is not None:
                    entries.append(DiffEntry("rel", ra["stmt_id"], f"qual:{k}", UNREADABLE, _plain(vb)))
            elif not _qual_same(va, vb):
                entries.append(DiffEntry("rel", ra["stmt_id"], f"qual:{k}", va, _plain(vb)))
    entries.sort(key=_sort_key)
    return entries, ("unrecorded_writes" if entries else None)


def _adoption_items(entries: List[DiffEntry], replayed: GraphState) -> List[Dict[str, Any]]:
    """Translate compare() entries into Graph.KG.LedgerGenesis.Adopt items."""
    items: List[Dict[str, Any]] = []
    for e in entries:
        if e.entity_kind == "node":
            if e.attr == "":
                op = "create_node" if (e.before is None or e.before is UNREADABLE) else "delete_node"
                items.append(
                    {
                        "op": op,
                        "entity_kind": "node",
                        "entity_id": e.entity_id,
                        "attr": "",
                        "prior": e.before,
                        "new": e.after,
                        "graph": e.graph,
                    }
                )
            elif e.attr.startswith("label:"):
                op = "add_label" if e.after is not None else "remove_label"
                items.append(
                    {
                        "op": op,
                        "entity_kind": "node",
                        "entity_id": e.entity_id,
                        "attr": e.attr[6:],
                        "prior": e.before,
                        "new": e.after,
                        "graph": e.graph,
                    }
                )
            elif e.attr.startswith("prop:"):
                op = "set_prop" if e.after is not None else "remove_prop"
                items.append(
                    {
                        "op": op,
                        "entity_kind": "node",
                        "entity_id": e.entity_id,
                        "attr": e.attr[5:],
                        "prior": e.before,
                        "new": e.after,
                        "graph": e.graph,
                    }
                )
        else:
            if e.attr == "":
                if (
                    e.before is None or e.before is UNREADABLE
                ):  # unrecorded live relationship → create_rel with tuple JSON in "new"
                    g = json.loads(e.after).get("graph")
                    items.append(
                        {
                            "op": "create_rel",
                            "entity_kind": "rel",
                            "entity_id": "",
                            "attr": "",
                            "prior": None,
                            "new": e.after,
                            "graph": g,
                        }
                    )
                else:  # ledger statement whose row disappeared
                    st = replayed.statements.get(e.entity_id)
                    items.append(
                        {
                            "op": "delete_rel",
                            "entity_kind": "rel",
                            "entity_id": e.entity_id,
                            "attr": "",
                            "prior": e.before,
                            "new": None,
                            "graph": st.graph if st else None,
                        }
                    )
            elif e.attr.startswith("qual:"):
                op = "set_qual" if e.after is not None else "remove_qual"
                st = replayed.statements.get(e.entity_id)
                items.append(
                    {
                        "op": op,
                        "entity_kind": "rel",
                        "entity_id": e.entity_id,
                        "attr": e.attr[5:],
                        "prior": e.before,
                        "new": e.after,
                        "graph": st.graph if st else None,
                    }
                )
        if e.before is UNREADABLE and items:
            # what the tables hold resolves an item the ledger says could not be read: the record says so (the
            # marker object never goes into the adoption payload, which is JSON text)
            items[-1]["prior"] = None
            items[-1]["prior_unreadable"] = True
        elif kind_of(e.before) is not None and items:
            # spec 266: the kind a typed record gave the value the ledger held; the payload carries its plain text,
            # and Graph.KG.TypedLedgerGenesis.Adopt reads the adopted value's kind from the store
            items[-1]["prior"] = str(e.before)
            items[-1]["prior_type"] = kind_of(e.before)
    return items


def _drop_temporal_marked(replayed: GraphState) -> None:
    """Leave out of the replay the statements whose qualifier ``temporal`` is ``"true"``: the rule
    :func:`read_canonical` applies to the tables, applied to the ledger's side too.

    A genesis before 4.6.0 (R094) recorded a temporal edge's marked row as a statement, with the
    marker as a qualifier (``set_qual temporal "true"``); verify's read of the tables leaves that row
    out, so every such ledger diverged by those statements, before an upgrade and after it (R114).
    """
    for sid in [k for k, st in replayed.statements.items() if st.quals.get("temporal") == "true"]:
        replayed._unindex_stmt(sid, replayed.statements.pop(sid))


def _record_verify(ledger, result: str) -> Optional[str]:
    """Record the outcome in the ledger's statistics. None, or what could not be done (FR-014: not swallowed)."""
    try:
        ledger._call("RecordVerify", result)
    except Exception as e:
        return f"the verification result ({result}) could not be recorded: {type(e).__name__}: {e}"
    return None


def verify(
    ledger, *, adopt: bool = False, actor: str = "system:ledger-verify", anchor=None
) -> VerificationReport:
    from .changeset import Changeset

    head = ledger.head()
    if ledger.redaction_in_progress() is not None:
        # Spec 256 Decision 3: half the target is tombstoned, so replay and store disagree by
        # construction. Neither "equal" nor "diverges" is true, and adopting the difference
        # would write the erased content back.
        report = VerificationReport(
            verified_head=head.revision_id, verified_seq=head.seq, result=REDACTION_IN_PROGRESS
        )
        failed = _record_verify(ledger, REDACTION_IN_PROGRESS)
        if failed:
            report.result, report.unread = COULD_NOT_VERIFY, [failed]
        return report
    conn = ledger._engine.conn
    schema = ledger._schema()
    # the chain first: it carries the state roots the replay below is asked to reproduce
    # held to the head read above: a commit landing while the chain is read is after the history this verifies, not a
    # revision beyond its head
    chain = ledger.verify_chain(anchor=anchor, through=head.seq)
    recorded_roots = dict(chain.state_roots)
    # the same pass holds each tombstone to the redaction revision that accounts for it (spec 265 story 7, FR-042)
    account = RedactionAccount()
    records = account.observe(iter_records_sql(conn, schema, 1, head.seq))
    if recorded_roots:
        # one pass builds the state and the root after each revision that recorded one (FR-005b)
        replayed, replayed_roots, redacted_seqs = _state_root.replay_with_roots(records, wanted=set(recorded_roots))
    else:
        replayed = reconstruct(records, bound=None, stream=False)
        replayed_roots, redacted_seqs = {}, set()
    redactions = account.report()
    roots = _state_root.check_roots(head.seq, recorded_roots, replayed_roots, redacted_seqs)

    def lookup(t):
        s, p, o, g = t
        try:
            v = ledger._iris().classMethodValue("Graph.KG.Ledger", "StmtForTuple", s, p, o, g or "")
        except Exception as e:
            # 4.7.2 answered "no statement" here, and a relationship whose identity could not be read then looked
            # unrecorded. A failed read is not an absent answer.
            raise LedgerVerificationReadError(
                f"could not read the statement identity of ({s}, {p}, {o}, graph {g}): {type(e).__name__}: {e}"
            ) from e
        return str(v) if str(v) else None

    def rel_markers(t):
        s, p, o, g = t
        try:
            # spec 266: a marker exists only on a typed namespace, whose classes answer for it
            if not ledger._iris().isDefined("^IVG.QualType"):
                return {}
            got = ledger._iris().classMethodValue("Graph.KG.TypedStore", "QualKindsJson", g or "", s, p, o)
        except Exception as e:
            raise LedgerVerificationReadError(
                f"could not read the type marker of ({s}, {p}, {o}, graph {g}): {type(e).__name__}: {e}"
            ) from e
        return json.loads(str(got) or "{}")

    canonical = read_canonical(conn, schema, lookup, rel_markers)
    _drop_temporal_marked(replayed)
    entries, classification = compare(replayed, canonical)
    result = "equal" if not entries else "diverges"
    report = VerificationReport(
        verified_head=head.revision_id,
        verified_seq=head.seq,
        result=result,
        differences=entries,
        classification=classification,
        chain=chain,
        roots=roots,
        redactions=redactions,
    )
    if chain.status == "broken":
        outcome = "chain_broken"
    elif not roots.ok:
        outcome = "state_root_mismatch"
    elif not redactions.ok:
        outcome = "redaction_unaccounted"
    else:
        outcome = result
    failed = _record_verify(ledger, outcome)
    if failed:
        report.result, report.unread = COULD_NOT_VERIFY, [failed]
        return report
    if adopt and entries:
        cs = Changeset(
            actor=actor,
            actor_type="system",
            message=f"adoption of {len(entries)} unrecorded change(s) observed at {head.revision_id}",
        )
        cs.ops = _adoption_items(entries, replayed)
        # spec 265 story 5 scenario 7: never rejected by shapes; a violation or a check that could not be made is
        # carried in the adoption's record
        from .shape_gate import adoption_note

        cs.source = adoption_note(ledger, entries)
        res = ledger._commit_adoption(cs)
        report.adoption_revision = res.revision
    return report


__all__ = [
    "MutationRecord",
    "NodeState",
    "StmtState",
    "GraphState",
    "iter_records",
    "iter_records_sql",
    "fetch_history",
    "fetch_revision_info",
    "DiffEntry",
    "Diff",
    "compute_diff",
    "reconstruct",
    "VerificationReport",
    "canonical_selects",
    "read_canonical",
    "compare",
    "verify",
]
