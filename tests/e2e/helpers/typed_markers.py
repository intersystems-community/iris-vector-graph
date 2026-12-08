"""Read spec 266's type markers for a row through the Native API, straight from the globals (T004).

The markers are sparse globals beside the tables (data-model.md, "Markers"):

- ``^IVG.PropType(graph_id, s, key)``: a node property's kind letter;
- ``^IVG.QualType(graph_id, s, p, o_id, ekey)``: ``$LB(leaf, kind, leaf, kind, ...)`` for a relationship's leaves;
- ``^IVG.EdgePropType(gkey, ts, s, p, o, key)``: ``$LB(kind, text)`` for a temporal edge attribute, keyed as
  ``^KG("edgeprop", gkey, ts, s, p, o, key)`` is (``gkey`` is ``Graph.KG.GraphKey.ForIndex(graph)``).

A subscript that is NULL or ``''`` (the default graph, a NULL ekey) is stored as ``$Char(0)``. These helpers read the
globals themselves rather than through ``Graph.KG.TypedStore``, so a test asserts what is stored, not what the class
under test says is stored.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

NUL = "\x00"
PROP = "^IVG.PropType"
QUAL = "^IVG.QualType"
EDGEPROP = "^IVG.EdgePropType"
#: The kind letters (data-model.md, "Kinds").
KINDS = {"Z": "null", "B": "boolean", "I": "integer", "F": "float", "S": "string", "L": "list", "M": "map"}


def sub(value) -> str:
    """The subscript a column value is stored under: NULL, ``''`` and ``$Char(0)`` are all ``$Char(0)``."""
    if value is None or value == "" or value == NUL:
        return NUL
    return value


def _defined(native, gname: str, *subs) -> int:
    return int(native.isDefined(gname, *subs) or 0)


def _list(native, gname: str, *subs) -> List:
    """A ``$LB`` node's elements (``getIRISList`` crashes the 5.4 driver's process; the bytes decode fine)."""
    import iris

    raw = native.getBytes(gname, *subs)
    return list(iris.IRISList(raw).to_list()) if raw else []


def prop_marker(native, graph, s: str, key: str) -> Optional[str]:
    """The kind letter of ``(graph, s, key)``'s marker, None when it has none."""
    subs = (sub(graph), s, key)
    if _defined(native, PROP, *subs) % 10 == 0:
        return None
    return str(native.get(PROP, *subs))


def qual_marker(native, graph, s: str, p: str, o: str, ekey=0) -> Optional[List[Tuple[str, str]]]:
    """The ``(leaf, kind)`` pairs of a relationship row's marker, None when it has none."""
    subs = (sub(graph), s, p, o, sub(ekey))
    if _defined(native, QUAL, *subs) % 10 == 0:
        return None
    items = _list(native, QUAL, *subs)
    return [(str(items[i]), str(items[i + 1])) for i in range(0, len(items), 2)]


def edgeprop_marker(native, gkey, ts, s: str, p: str, o: str, key: str) -> Optional[Tuple[str, str]]:
    """``(kind, text)`` of a temporal edge attribute's marker, None when it has none."""
    subs = (gkey, ts, s, p, o, key)
    if _defined(native, EDGEPROP, *subs) % 10 == 0:
        return None
    items = _list(native, EDGEPROP, *subs)
    return (str(items[0]), str(items[1]) if len(items) > 1 else "")


def prop_markers_for(native, graph, s: str) -> Dict[str, str]:
    """``{key: kind letter}`` of every marker a node ``s`` has in ``graph``."""
    out: Dict[str, str] = {}
    g = sub(graph)
    if not _defined(native, PROP, g, s):
        return out
    key = ""
    while True:
        key = native.nextSubscript(False, PROP, g, s, key)
        if key is None or key == "":
            return out
        out[str(key)] = str(native.get(PROP, g, s, key))


def qual_markers_for(native, graph, s: str) -> Dict[Tuple[str, str, object], List[Tuple[str, str]]]:
    """``{(p, o, ekey): pairs}`` of every relationship marker whose start node is ``s`` in ``graph``."""
    out: Dict[Tuple[str, str, object], List[Tuple[str, str]]] = {}
    g = sub(graph)
    if not _defined(native, QUAL, g, s):
        return out
    p = ""
    while True:
        p = native.nextSubscript(False, QUAL, g, s, p)
        if p is None or p == "":
            return out
        o = ""
        while True:
            o = native.nextSubscript(False, QUAL, g, s, p, o)
            if o is None or o == "":
                break
            e = ""
            while True:
                e = native.nextSubscript(False, QUAL, g, s, p, o, e)
                if e is None or e == "":
                    break
                out[(str(p), str(o), e)] = qual_marker(native, graph, s, p, o, e) or []


def kill_markers_for(native, s_prefix: str) -> None:
    """Kill every node and relationship marker whose start node starts with ``s_prefix``, in every graph (a test's
    own cleanup; never the whole global, which other files' rows share)."""
    for gname in (PROP, QUAL):
        g = ""
        while True:
            g = native.nextSubscript(False, gname, g)
            if g is None or g == "":
                break
            if _defined(native, gname, g, s_prefix):
                native.kill(gname, g, s_prefix)
            s = s_prefix
            while True:
                s = native.nextSubscript(False, gname, g, s)
                if s is None or s == "" or not str(s).startswith(s_prefix):
                    break
                native.kill(gname, g, s)
