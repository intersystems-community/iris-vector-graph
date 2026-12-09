"""NDJSON export of a reconstruction (spec 213 FR-037, research R10; byte-stable since spec 263).

Line shapes follow ``contracts/changeset.schema.json`` → ``ExportLine`` and are
accepted by ``IRISGraphEngine.import_graph_ndjson`` (which also still accepts the
legacy ``kind: node|edge|temporal_edge`` lines). Every line is canonical JSON (sorted
keys, compact separators, non-ASCII written as is); the file is UTF-8 and every line ends
in ``\\n`` on every operating system::

    {"format":"ivg-ledger-export","type":"header","version":1}
    {"id":"pump-7","labels":["Equipment"],"props":{"status":"ok"},"type":"node"}
    {"graph":null,"o":"tank-2","p":"FEEDS","quals":{"weight":"1.0"},"s":"pump-7","type":"rel"}

Two ledgers that hold the same graph write the same bytes. The one value that depends on how a ledger was
built, the statement id its counter assigned, is not written: a relationship is identified by
``(s, p, o, graph)``. Nodes come first, by id; then relationships by ``(s, p, o, graph, canonical quals)``,
the default graph (``null``) before any named graph, all in Unicode code point order.

Version 2 (spec 265) is written only when the state holds an item that could not be read, and carries it as a marker
where the value would be, never as an absence and never as ``""``::

    {"format":"ivg-ledger-export","type":"header","version":2}
    {"id":"a","labels":["L"],"props":{"k":"v","u":{"unreadable":true}},"type":"node"}
    {"id":"b","labels":{"unreadable":true},"props":{},"type":"node"}
    {"id":"c","type":"node","unreadable":true}
    {"graph":null,"o":"e","p":"R","quals":{"x":{"unreadable":true}},"s":"d","type":"rel"}
    {"graph":null,"o":"d","p":"R","s":"e","type":"rel","unreadable":true}

The reason and detail of a mark are not state and are not written. A state with nothing unreadable writes version 1,
byte for byte as before; a reader that knows only version 1 refuses a version 2 file.

Version 3 (spec 266) is written only when the state holds a value whose record carried its kind (a typed record,
contracts/ledger-format.md), other than a string 4.8.0 reads as that string (the changeset fingerprint's rule), and
writes that value as its kind and canonical text; every other value stays a plain string, and markers are as in
version 2::

    {"format":"ivg-ledger-export","type":"header","version":3}
    {"id":"n1","labels":["L"],"props":{"age":{"type":"integer","value":"30"},"name":"Ada"},"type":"node"}
    {"graph":null,"o":"b","p":"R","quals":{"s":{"type":"string","value":"1"}},"s":"a","type":"rel"}

A state reached by untyped records only is version 1 or 2, byte for byte as 4.8.0 writes it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Union

from .record_types import export_value, kind_of, plain
from .replay import GraphState, NodeState, StmtState
from .state_root import UNREADABLE


@dataclass
class ExportSummary:
    path: str
    nodes: int
    rels: int


#: The first line of every export (spec 263 FR-002): the format and its version, nothing that varies per run.
EXPORT_FORMAT = "ivg-ledger-export"
EXPORT_VERSION = 1
#: Written instead of ``EXPORT_VERSION`` when the state holds an item that could not be read (spec 265 FR-022).
EXPORT_VERSION_UNREADABLE = 2
#: Written when the state holds a typed value (spec 266), whatever else it holds.
EXPORT_VERSION_TYPED = 3

#: What stands in a file where a value, a label set, a node or a relationship could not be read.
_MARKER = {"unreadable": True}


def _header(version: int) -> str:
    return _canonical({"type": "header", "format": EXPORT_FORMAT, "version": version})


def _wire_map(values, store: str) -> dict:
    """A property (`store` "node") or qualifier ("rel") map as the file writes it: sorted, an unreadable value as the
    marker, a typed value as its kind and text (spec 266)."""
    return {k: (dict(_MARKER) if v is UNREADABLE else export_value(v, store)) for k, v in sorted(values.items())}


def _holds_typed(values, store: str) -> bool:
    return any(kind_of(v) is not None and not plain(kind_of(v), str(v), store) for v in values.values())


def _canonical(obj) -> str:
    """One line's JSON: sorted keys, compact separators, non-ASCII as is."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _rel_sort_key(st: StmtState):
    # the statement id is left out: it is the ledger's counter. Qualifiers break a tie between statements that
    # share (s, p, o, graph); the default graph (None) sorts before any named graph.
    return (st.s, st.p, st.o, st.graph or "", _canonical(_wire_map(st.quals, "rel")))


def _iter_entities(state_or_iter: Union[GraphState, Iterable]):
    if isinstance(state_or_iter, GraphState):
        # one line per id, the graphs merged: a node line carries no graph (4.7.2: the replay keeps a node per graph)
        for nid, ns in sorted(state_or_iter.blind_nodes().items()):
            yield ("node", nid, ns)
        rels = list(state_or_iter.statements.items()) + list(state_or_iter.unreadable_rels.items())
        for sid, st in sorted(rels, key=lambda kv: _rel_sort_key(kv[1])):
            yield ("rel", sid, st)
    else:
        yield from state_or_iter


def _node_line(ident: str, ns: NodeState) -> dict:
    if ns.unreadable:
        line = {"type": "node", "id": ident, "unreadable": True}
        if ns.labels or ns.props:  # what was recorded after the mark (plan-unreadable-with-state.md); else as always
            line["labels"] = sorted(ns.labels)
            line["props"] = _wire_map(ns.props, "node")
        return line
    return {
        "type": "node",
        "id": ident,
        "labels": dict(_MARKER) if ns.labels_unreadable else sorted(ns.labels),
        "props": _wire_map(ns.props, "node"),
    }


def _rel_line(st: StmtState) -> dict:
    line = {"type": "rel", "s": st.s, "p": st.p, "o": st.o, "graph": st.graph}
    if st.unreadable:
        line["unreadable"] = True
    else:
        line["quals"] = _wire_map(st.quals, "rel")
    return line


def _holds_unreadable(kind: str, ent) -> bool:
    if kind == "node":
        return ent.unreadable or ent.labels_unreadable or any(v is UNREADABLE for v in ent.props.values())
    return ent.unreadable or any(v is UNREADABLE for v in ent.quals.values())


def export_ndjson(state_or_iter: Union[GraphState, Iterable], path: str) -> ExportSummary:
    """Write ``state_or_iter`` to ``path``: the header line, then the nodes and relationships (see the module doc).

    A ``GraphState`` is written in the byte-stable order. An iterable of ``(kind, id, state)`` (a streamed
    reconstruction) is written as it comes. The summary's counts leave the header out.

    The header says version 1 until an item that could not be read turns up; then it is rewritten in place as version 2
    (the two lines have the same length), so a stream is never held in memory to find out; and as version 3 when a
    typed value turns up (spec 266)."""
    nodes = rels = 0
    unreadable = typed = False
    # newline="\n": text mode would write \r\n on Windows, and the same graph would differ between systems
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(_header(EXPORT_VERSION))
        f.write("\n")
        for kind, ident, ent in _iter_entities(state_or_iter):
            unreadable = unreadable or _holds_unreadable(kind, ent)
            typed = typed or _holds_typed(ent.props if kind == "node" else ent.quals, kind)
            if kind == "node":
                line = _node_line(ident, ent)
                nodes += 1
            else:
                line = _rel_line(ent)
                rels += 1
            f.write(_canonical(line))
            f.write("\n")
    if typed or unreadable:
        with open(path, "r+b") as f:
            # the same length as the version 1 line
            f.write(_header(EXPORT_VERSION_TYPED if typed else EXPORT_VERSION_UNREADABLE).encode("utf-8"))
    return ExportSummary(path=path, nodes=nodes, rels=rels)


__all__ = ["export_ndjson", "ExportSummary", "EXPORT_FORMAT", "EXPORT_VERSION", "EXPORT_VERSION_TYPED",
           "EXPORT_VERSION_UNREADABLE"]
