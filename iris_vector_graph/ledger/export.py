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
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Union

from .replay import GraphState, NodeState, StmtState


@dataclass
class ExportSummary:
    path: str
    nodes: int
    rels: int


#: The first line of every export (spec 263 FR-002): the format and its version, nothing that varies per run.
EXPORT_FORMAT = "ivg-ledger-export"
EXPORT_VERSION = 1


def _canonical(obj) -> str:
    """One line's JSON: sorted keys, compact separators, non-ASCII as is."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _rel_sort_key(st: StmtState):
    # the statement id is left out: it is the ledger's counter. Qualifiers break a tie between statements that
    # share (s, p, o, graph); the default graph (None) sorts before any named graph.
    return (st.s, st.p, st.o, st.graph or "", _canonical(st.quals))


def _iter_entities(state_or_iter: Union[GraphState, Iterable]):
    if isinstance(state_or_iter, GraphState):
        # one line per id, the graphs merged: a node line carries no graph (4.7.2: the replay keeps a node per graph)
        for nid, ns in sorted(state_or_iter.blind_nodes().items()):
            yield ("node", nid, ns)
        for sid, st in sorted(state_or_iter.statements.items(), key=lambda kv: _rel_sort_key(kv[1])):
            yield ("rel", sid, st)
    else:
        yield from state_or_iter


def export_ndjson(state_or_iter: Union[GraphState, Iterable], path: str) -> ExportSummary:
    """Write ``state_or_iter`` to ``path``: the header line, then the nodes and relationships (see the module doc).

    A ``GraphState`` is written in the byte-stable order. An iterable of ``(kind, id, state)`` (a streamed
    reconstruction) is written as it comes. The summary's counts leave the header out."""
    nodes = rels = 0
    # newline="\n": text mode would write \r\n on Windows, and the same graph would differ between systems
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(_canonical({"type": "header", "format": EXPORT_FORMAT, "version": EXPORT_VERSION}))
        f.write("\n")
        for kind, ident, ent in _iter_entities(state_or_iter):
            if kind == "node":
                ns: NodeState = ent
                line = {
                    "type": "node",
                    "id": ident,
                    "labels": sorted(ns.labels),
                    "props": dict(sorted(ns.props.items())),
                }
                nodes += 1
            else:
                st: StmtState = ent
                line = {
                    "type": "rel",
                    "s": st.s,
                    "p": st.p,
                    "o": st.o,
                    "graph": st.graph,
                    "quals": dict(sorted(st.quals.items())),
                }
                rels += 1
            f.write(_canonical(line))
            f.write("\n")
    return ExportSummary(path=path, nodes=nodes, rels=rels)


__all__ = ["export_ndjson", "ExportSummary", "EXPORT_FORMAT", "EXPORT_VERSION"]
