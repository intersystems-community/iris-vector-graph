"""PROV-O export of ledger revisions (spec 264).

Each revision becomes a ``prov:Activity`` with its ``prov:Agent``; each node or relationship a revision created or
deleted is linked to it, and one it changed (a label, a property, a qualifier) is linked with
``prov:wasInfluencedBy``. No property value, label or qualifier value is exported, so the file cannot show content
that a redaction later removes (ADR-0013). A revision whose records a redaction replaced by tombstones keeps its
place and carries ``ivg:redacted true`` instead of its message, source, correlation id and idempotency key.

The contract is sorted N-Triples: UTF-8, ``\\n`` on every platform, one triple per line, lines in code point order,
no blank nodes, no duplicates, no header. The same history gives the same bytes. Turtle is a readable convenience
that needs ``rdflib`` and promises nothing about its layout. Nothing here imports ``rdflib`` unless Turtle is asked
for, and nothing needs IRIS: the builders take revisions and records the caller has already read.

Vocabulary::

    <urn:ivg:revision:ID>   rdf:type prov:Activity; prov:startedAtTime and prov:endedAtTime (the commit time,
                            xsd:dateTime, UTC, milliseconds); ivg:seq, ivg:opCount (xsd:integer); ivg:kind;
                            prov:wasAssociatedWith the agent; ivg:message, ivg:source (the JSON text),
                            ivg:correlationId, ivg:idempotencyKey when present; ivg:redacted true when cleared
    <urn:ivg:agent:TYPE:ACTOR>  rdf:type prov:Agent; ivg:actorType (parts percent-encoded)
    <urn:ivg:entity/NODE_ID> rdf:type prov:Entity (the IRI the temporal PROV-O export gives the node)
    <urn:ivg:rel:S:P:O:G>   rdf:type prov:Entity (parts percent-encoded; G empty for the default graph)
    entity prov:wasGeneratedBy / prov:wasInvalidatedBy / prov:wasInfluencedBy revision

A revision that still holds an observation (spec 265 story 8) also has ``ivg:instance``, ``ivg:readAtTime``
(xsd:dateTime, UTC, milliseconds), ``ivg:connectionKind`` and ``ivg:connectionEndpoint``: the descriptor's kind and
endpoint label, nothing else of it (``observation.prov_lines`` withholds what looks like a credential). A cleared
revision has none.

``ivg:`` is ``urn:ivg:vocab/``. The connection user is never exported.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, FrozenSet, Iterable, List, Optional, Set, Tuple, Union
from urllib.parse import quote

from .observation import prov_lines
from .replay import MutationRecord, _parse_tuple

PROV_NS = "http://www.w3.org/ns/prov#"
XSD_NS = "http://www.w3.org/2001/XMLSchema#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
IVG_NS = "urn:ivg:vocab/"

#: How many revisions ``GraphLedger.export_prov`` reads per ``history()`` page.
HISTORY_PAGE = 1000

#: Separates the four parts of a relationship's IRI. Spec 264 FR-005 wrote ``|``, which an N-Triples IRI cannot hold
#: (rdflib refuses to write Turtle with it); ``:`` is legal, and each part is percent-encoded so none can contain one.
REL_SEP = ":"

FORMATS = ("nt", "turtle")

_REVISION_PREFIX = "urn:ivg:revision:"
_AGENT_PREFIX = "urn:ivg:agent:"
_REL_PREFIX = "urn:ivg:rel:"
_ABSOLUTE_PREFIXES = ("http://", "https://", "urn:", "ftp://")  # what the RDF export leaves as they are
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

_GENERATED, _INVALIDATED, _INFLUENCED = "wasGeneratedBy", "wasInvalidatedBy", "wasInfluencedBy"
_RELATION_OF_OP = {"create_node": _GENERATED, "create_rel": _GENERATED, "delete_node": _INVALIDATED, "delete_rel": _INVALIDATED}

RelTuple = Tuple[str, str, str, Optional[str]]


@dataclass
class ProvExportSummary:
    path: str
    revisions: int
    entities: int
    triples: int


@dataclass
class ProvTriples:
    """What :func:`build_prov` made: the sorted, de-duplicated N-Triples lines and the counts behind them."""

    lines: List[str]
    revisions: int
    entities: int


# --------------------------------------------------------------------------- #
# terms
# --------------------------------------------------------------------------- #


def _breaks_line_or_unencodable(o: int) -> bool:
    """A control character, one ``str.splitlines`` breaks at, or a lone surrogate (UTF-8 cannot hold it)."""
    return o < 0x20 or o in (0x7F, 0x85, 0x2028, 0x2029) or 0xD800 <= o <= 0xDFFF


def escape_literal(text: str) -> str:
    """``text`` as the inside of an N-Triples string literal. Non-ASCII stays as written (the file is UTF-8); the
    characters ``str.splitlines`` would break a line at are written ``\\uXXXX`` so one triple is always one line."""
    out: List[str] = []
    for ch in text:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif _breaks_line_or_unencodable(o):
            out.append(f"\\u{o:04X}")
        else:
            out.append(ch)
    return "".join(out)


_IRIREF_FORBIDDEN = frozenset('<>"{}|^`\\')


def _escape_iri(text: str, *, keep_percent: bool) -> str:
    """Percent-encode what an N-Triples IRIREF cannot hold (controls, space and ``<>"{}|^`\\``) and the characters
    that would split a line. ``%`` is encoded too unless ``keep_percent`` (an id that already is an IRI)."""
    out: List[str] = []
    for ch in text:
        if (
            ch == " "
            or _breaks_line_or_unencodable(ord(ch))
            or ch in _IRIREF_FORBIDDEN
            or (ch == "%" and not keep_percent)
        ):
            out.append("".join(f"%{b:02X}" for b in ch.encode("utf-8", "surrogatepass")))
        else:
            out.append(ch)
    return "".join(out)


def node_iri(node_id: str) -> str:
    """The IRI of a node: the one the temporal PROV-O export gives it (``_engine/prov.py``, ``_node_to_iri``). An id
    that is an absolute IRI is used as it is, any other is appended to ``urn:ivg:entity/``. Characters an N-Triples
    IRI cannot hold are percent-encoded."""
    if node_id.startswith(_ABSOLUTE_PREFIXES):
        return _escape_iri(node_id, keep_percent=True)
    return "urn:ivg:entity/" + _escape_iri(node_id, keep_percent=False)


def rel_iri(s: str, p: str, o: str, graph: Optional[str]) -> str:
    """The IRI of a relationship: its ``(s, p, o, graph)``, each part percent-encoded, never the ledger's counter."""
    parts = (s, p, o, graph or "")
    return _REL_PREFIX + REL_SEP.join(quote(part, safe="") for part in parts)


def agent_iri(actor_type: str, actor: str) -> str:
    return f"{_AGENT_PREFIX}{quote(actor_type, safe='')}:{quote(actor, safe='')}"


def revision_iri(revision_id: str) -> str:
    return _REVISION_PREFIX + quote(revision_id, safe="")


def format_ms(ms: int) -> str:
    """Epoch milliseconds as an ``xsd:dateTime`` lexical form: UTC, millisecond precision, ``Z``."""
    moment = _EPOCH + timedelta(milliseconds=int(ms))
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}T"
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}.{moment.microsecond // 1000:03d}Z"
    )


def _triple(s: str, p: str, o: str) -> str:
    return f"<{s}> <{p}> {o} ."


def _lit(text: str) -> str:
    return f'"{escape_literal(text)}"'


def _typed(lexical: str, datatype: str) -> str:
    return f'"{lexical}"^^<{XSD_NS}{datatype}>'


# --------------------------------------------------------------------------- #
# records -> entity links
# --------------------------------------------------------------------------- #


def _record_tuple(r: MutationRecord) -> Optional[RelTuple]:
    """The ``(s, p, o, graph)`` a relationship record carries: create_rel in ``new``, delete_rel in ``prior``."""
    if r.op == "create_rel":
        text = r.new
    elif r.op == "delete_rel":
        text = r.prior
    else:
        return None
    if not text:
        return None
    s, p, o, g = _parse_tuple(text)
    return (s, p, o, g) if s and p and o else None


def unresolved_stmt_ids(records: Iterable[MutationRecord]) -> Set[str]:
    """Statement ids the records change or name but whose tuple no record of the same set carries: a qualifier
    changed in a revision whose relationship was created earlier. The caller finds them before the range."""
    referenced: Set[str] = set()
    known: Set[str] = set()
    for r in records:
        if r.redacted or r.entity_kind != "rel":
            continue
        referenced.add(r.entity_id)
        if _record_tuple(r) is not None:
            known.add(r.entity_id)
    return referenced - known


def collect_stmt_tuples(records: Iterable[MutationRecord], wanted: Set[str]) -> Dict[str, RelTuple]:
    """The tuples of the ``wanted`` statements, read off ``records`` (a stream: it stops at the last one found)."""
    found: Dict[str, RelTuple] = {}
    if not wanted:
        return found
    for r in records:
        if r.redacted or r.entity_kind != "rel" or r.entity_id not in wanted or r.entity_id in found:
            continue
        tup = _record_tuple(r)
        if tup is not None:
            found[r.entity_id] = tup
            if len(found) == len(wanted):
                break
    return found


def normalize_nodes(nodes: Union[None, str, Iterable[str]]) -> Optional[FrozenSet[str]]:
    if nodes is None:
        return None
    ids = [nodes] if isinstance(nodes, str) else list(nodes)
    if not ids:
        raise ValueError("nodes: give a node id or a list of them; an empty list names nothing (use None for all)")
    if not all(isinstance(n, str) for n in ids):
        raise ValueError("nodes: node ids are strings")
    return frozenset(ids)


def check_format(format: str) -> str:
    """``format`` if it is one this module writes; a Turtle request checks for ``rdflib`` here, before any read."""
    if format not in FORMATS:
        raise ValueError(f"format: {format!r} is not one of {', '.join(FORMATS)}")
    if format == "turtle":
        _require_rdflib()
    return format


def _require_rdflib():
    try:
        import rdflib
    except ImportError as e:
        raise ImportError(
            "rdflib is required for Turtle output. Install with: pip install 'iris-vector-graph[rdf]' "
            "(format='nt' needs no extra)"
        ) from e
    return rdflib


# --------------------------------------------------------------------------- #
# the builder
# --------------------------------------------------------------------------- #


def build_prov(
    revisions: Iterable,
    records: Iterable[MutationRecord],
    *,
    nodes: Union[None, str, Iterable[str]] = None,
    stmt_tuples: Optional[Dict[str, RelTuple]] = None,
) -> ProvTriples:
    """The PROV-O triples of ``revisions`` (``RevisionInfo``) and their ``records``, sorted and de-duplicated.

    The order of the two inputs does not matter. ``nodes`` (one id or several) keeps the revisions that created,
    deleted or changed one of those nodes or a relationship with one of them as an endpoint, and exports only
    those entities from them; ``None`` keeps every revision and every entity. ``stmt_tuples`` names statements
    whose creating record is not among ``records`` (see :func:`unresolved_stmt_ids`); a statement that cannot be
    named gets no link. A tombstone names no entity and adds no link; its revision is marked."""
    node_scope = normalize_nodes(nodes)
    rev_by_seq = {r.seq: r for r in revisions}
    tuples: Dict[str, RelTuple] = dict(stmt_tuples or {})
    pending: Dict[int, Set[Tuple[str, str, str]]] = {seq: set() for seq in rev_by_seq}  # (kind, id, relation)
    cleared: Set[int] = set()

    for r in records:
        if r.redacted:
            cleared.add(r.seq)
            continue
        if r.entity_kind not in ("node", "rel"):
            continue  # a redaction revision's own records name the revisions they redacted, not graph content
        if r.entity_kind == "rel":
            tup = _record_tuple(r)
            if tup is not None:
                tuples[r.entity_id] = tup
        if r.seq in pending:
            pending[r.seq].add((r.entity_kind, r.entity_id, _RELATION_OF_OP.get(r.op, _INFLUENCED)))

    lines: Set[str] = set()
    entities: Set[str] = set()
    kept = 0
    for seq in sorted(rev_by_seq):
        info = rev_by_seq[seq]
        revision = revision_iri(info.revision_id)
        links: List[Tuple[str, str]] = []  # (entity iri, relation), in scope
        for kind, ident, relation in pending[seq]:
            if kind == "node":
                if node_scope is not None and ident not in node_scope:
                    continue
                links.append((node_iri(ident), relation))
            else:
                tup = tuples.get(ident)
                if tup is None:
                    continue
                s, p, o, g = tup
                if node_scope is not None and s not in node_scope and o not in node_scope:
                    continue
                links.append((rel_iri(s, p, o, g), relation))
        if node_scope is not None and not links:
            continue
        kept += 1
        lines.update(_activity_triples(info, revision, seq in cleared))
        for iri, relation in links:
            entities.add(iri)
            lines.add(_triple(iri, RDF_TYPE, f"<{PROV_NS}Entity>"))
            lines.add(_triple(iri, PROV_NS + relation, f"<{revision}>"))
    return ProvTriples(sorted(lines), kept, len(entities))


def _activity_triples(info, revision: str, cleared: bool) -> List[str]:
    stamp = _typed(format_ms(info.committed_ms), "dateTime")
    agent = agent_iri(info.actor_type, info.actor)
    out = [
        _triple(revision, RDF_TYPE, f"<{PROV_NS}Activity>"),
        _triple(revision, PROV_NS + "startedAtTime", stamp),
        _triple(revision, PROV_NS + "endedAtTime", stamp),
        _triple(revision, IVG_NS + "seq", _typed(str(int(info.seq)), "integer")),
        _triple(revision, IVG_NS + "kind", _lit(info.kind)),
        _triple(revision, IVG_NS + "opCount", _typed(str(int(info.op_count or 0)), "integer")),
        _triple(revision, PROV_NS + "wasAssociatedWith", f"<{agent}>"),
        _triple(agent, RDF_TYPE, f"<{PROV_NS}Agent>"),
        _triple(agent, IVG_NS + "actorType", _lit(info.actor_type)),
    ]
    if cleared:
        # a revision with a tombstone loses its free text whatever the row still holds (ADR-0013)
        out.append(_triple(revision, IVG_NS + "redacted", _typed("true", "boolean")))
        return out
    if info.message:
        out.append(_triple(revision, IVG_NS + "message", _lit(info.message)))
    if info.source:
        text = json.dumps(info.source, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        out.append(_triple(revision, IVG_NS + "source", _lit(text)))
    if info.correlation_id:
        out.append(_triple(revision, IVG_NS + "correlationId", _lit(info.correlation_id)))
    if info.idempotency_key:
        out.append(_triple(revision, IVG_NS + "idempotencyKey", _lit(info.idempotency_key)))
    # spec 265 story 8: where the state was read from; after the redaction check above, so a cleared one has none
    out.extend(prov_lines(revision, getattr(info, "observation", None)))
    return out


# --------------------------------------------------------------------------- #
# writing
# --------------------------------------------------------------------------- #


def write_ntriples(path: str, lines: Iterable[str]) -> None:
    # newline="\n": text mode would write \r\n on Windows, and the same history would differ between systems
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for line in lines:
            f.write(line)
            f.write("\n")


def write_turtle(path: str, lines: List[str]) -> None:
    rdflib = _require_rdflib()
    graph = rdflib.Graph()
    graph.parse(data="".join(line + "\n" for line in lines), format="nt")
    graph.bind("prov", rdflib.Namespace(PROV_NS))
    graph.bind("xsd", rdflib.Namespace(XSD_NS))
    graph.bind("ivg", rdflib.Namespace(IVG_NS))
    graph.serialize(destination=path, format="turtle")


def export_prov_file(
    path: str,
    revisions: Iterable,
    records: Iterable[MutationRecord],
    *,
    nodes: Union[None, str, Iterable[str]] = None,
    stmt_tuples: Optional[Dict[str, RelTuple]] = None,
    format: str = "nt",
) -> ProvExportSummary:
    """Build the triples and write them to ``path``. A bad ``format`` or ``nodes`` raises before the file is made."""
    check_format(format)
    built = build_prov(revisions, records, nodes=nodes, stmt_tuples=stmt_tuples)
    if format == "nt":
        write_ntriples(path, built.lines)
    else:
        write_turtle(path, built.lines)
    return ProvExportSummary(path=path, revisions=built.revisions, entities=built.entities, triples=len(built.lines))


__all__ = [
    "ProvExportSummary",
    "ProvTriples",
    "build_prov",
    "export_prov_file",
    "write_ntriples",
    "write_turtle",
    "node_iri",
    "rel_iri",
    "agent_iri",
    "revision_iri",
    "format_ms",
    "escape_literal",
    "unresolved_stmt_ids",
    "collect_stmt_tuples",
    "check_format",
    "normalize_nodes",
    "HISTORY_PAGE",
]
