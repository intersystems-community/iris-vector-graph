"""An independent implementation of the ledger state root and revision chain.

Written from ``docs/ledger-state-root.md`` alone, using only ``hashlib`` and the standard library. It imports nothing
from ``iris_vector_graph`` and reads nothing from a database, so a test that compares IVG's answers with this module's
compares two implementations of one published construction.

Inputs are plain Python values:

* ``UNREADABLE``: the marker for an item that could not be read (a whole node or relationship, a label set, a property
  or qualifier value).
* a node: ``nodes[node_id] = (labels, props)`` where ``labels`` is an iterable of label strings or ``UNREADABLE`` and
  ``props`` maps a name to a string or ``UNREADABLE``; or ``nodes[node_id] = UNREADABLE``; or
  ``nodes[node_id] = (labels, props, UNREADABLE)``: a node that could not be read and holds a label or a property.
* a relationship statement: ``(subject, predicate, object, graph_or_None, quals)`` where ``quals`` maps a name to a
  string or ``UNREADABLE``, or is ``UNREADABLE`` for the whole statement. Two statements with one tuple are two
  statements of that tuple.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

class _Unreadable:
    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "UNREADABLE"


UNREADABLE = _Unreadable()

Name = Union[str, bytes]


def _h(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _u32(n: int) -> bytes:
    return n.to_bytes(4, "big")


def _b(name: Name) -> bytes:
    return name if isinstance(name, bytes) else name.encode("utf-8")


def leaf(value: str) -> bytes:
    return _h(b"\x00" + value.encode("utf-8"))


def unreadable_hash() -> bytes:
    return _h(b"\x02")


def interior(children: Dict[Name, bytes]) -> bytes:
    """``H(0x01 || (u32be(len(name)) || name || hash) in ascending byte order of name)``."""
    items = sorted((_b(k), v) for k, v in children.items())
    body = b"".join(_u32(len(k)) + k + v for k, v in items)
    return _h(b"\x01" + body)


def _value_hash(value: Any) -> bytes:
    return unreadable_hash() if value is UNREADABLE else leaf(value)


def node_hash(entry: Any) -> bytes:
    if entry is UNREADABLE:
        return unreadable_hash()
    labels, props = entry[0], entry[1]
    labels_hash = (
        unreadable_hash()
        if labels is UNREADABLE
        else interior({label: leaf("") for label in labels})
    )
    props_hash = interior({name: _value_hash(v) for name, v in props.items()})
    children: Dict[Name, bytes] = {"l": labels_hash, "p": props_hash}
    if len(entry) > 2 and entry[2] is UNREADABLE:
        # a node that could not be read and holds state: a third child "u", the unreadable leaf
        children["u"] = unreadable_hash()
    return interior(children)


def statement_hash(quals: Any) -> bytes:
    if quals is UNREADABLE:
        return unreadable_hash()
    return interior({"q": interior({name: _value_hash(v) for name, v in quals.items()})})


def _enc(text: str) -> bytes:
    raw = text.encode("utf-8")
    return str(len(raw)).encode("ascii") + b":" + raw


def rel_key(subject: str, predicate: str, obj: str, graph: Optional[str]) -> bytes:
    tail = b"-" if graph is None else b"+" + _enc(graph)
    return _enc(subject) + _enc(predicate) + _enc(obj) + tail


def tuple_hash(statements: Sequence[Any]) -> bytes:
    """One entity per tuple: a lone statement hashes as itself, several as the sorted multiset under ``m``."""
    if any(q is UNREADABLE for q in statements):
        return unreadable_hash()
    hashes = [statement_hash(q) for q in statements]
    if len(hashes) == 1:
        return hashes[0]
    hashes.sort()
    return interior({"m": interior({_u32(i): h for i, h in enumerate(hashes)})})


def _kind_root(entities: Dict[bytes, bytes]) -> bytes:
    by_path: Dict[str, Dict[bytes, bytes]] = {}
    for key, entity in entities.items():
        path = hashlib.sha256(key).hexdigest()[:4]
        by_path.setdefault(path, {})[key] = entity

    def bucket(prefix: str) -> Optional[bytes]:
        if len(prefix) == 4:
            members = by_path.get(prefix)
            return interior(members) if members else None
        children: Dict[Name, bytes] = {}
        for digit in "0123456789abcdef":
            child = bucket(prefix + digit)
            if child is not None:
                children[digit] = child
        return interior(children) if children else None

    top: Dict[Name, bytes] = {}
    for digit in "0123456789abcdef":
        child = bucket(digit)
        if child is not None:
            top[digit] = child
    return interior(top)


def state_root(nodes: Dict[str, Any], statements: Iterable[Tuple[Any, ...]] = ()) -> str:
    """The state root, 64 lowercase hex digits."""
    node_entities = {node_id.encode("utf-8"): node_hash(entry) for node_id, entry in nodes.items()}
    by_tuple: Dict[bytes, List[Any]] = {}
    for s, p, o, g, quals in statements:
        by_tuple.setdefault(rel_key(s, p, o, g), []).append(quals)
    rel_entities = {key: tuple_hash(quals) for key, quals in by_tuple.items()}
    return interior({"n": _kind_root(node_entities), "r": _kind_root(rel_entities)}).hex()


# --- reading an export file (versions 1, 2 and 3) ----------------------------------------------------------------------


#: The kinds a version 3 typed value names (docs/ledger-state-root.md, "Reading a spec 263 export file", step 5).
TYPED_KINDS = ("integer", "float", "boolean", "string", "list", "map")


def _typed_text(value: Any) -> Optional[str]:
    """The text of a version 3 typed value ``{"type": <kind>, "value": <text>}``, None for any other value."""
    if isinstance(value, dict) and set(value) == {"type", "value"}:
        if value["type"] not in TYPED_KINDS or not isinstance(value["value"], str):
            raise ValueError("bad typed value: %r" % (value,))
        return value["value"]
    return None


def _marker(value: Any) -> bool:
    if isinstance(value, dict):
        if value != {"unreadable": True}:
            raise ValueError("bad unreadable marker: %r" % (value,))
        return True
    return False


def state_root_from_export_text(text: str) -> str:
    lines = [json.loads(line) for line in text.splitlines() if line.strip()]
    version = 1
    if lines and lines[0].get("type") == "header":
        header = lines.pop(0)
        if header.get("format") != "ivg-ledger-export" or header.get("version") not in (1, 2, 3):
            raise ValueError("unknown export format")
        version = header["version"]
    nodes: Dict[str, Any] = {}
    statements: List[Tuple[Any, ...]] = []

    def values(obj: Dict[str, Any]) -> Dict[str, Any]:
        out = {}
        for name, value in obj.items():
            text = _typed_text(value) if version == 3 else None
            if text is not None:
                out[name] = text  # the root hashes a typed value's text
            elif _marker(value):
                if version == 1:
                    raise ValueError("marker in a version 1 file")
                out[name] = UNREADABLE
            else:
                out[name] = value
        return out

    for line in lines:
        kind = line.get("type")
        if kind == "node":
            unread_node = False
            if "unreadable" in line:
                if line["unreadable"] is not True or version == 1:
                    raise ValueError("bad unreadable node line")
                unread_node = True
                if not line.get("labels") and not line.get("props"):
                    nodes[line["id"]] = UNREADABLE
                    continue
            labels = line["labels"]
            if _marker(labels):
                if version == 1:
                    raise ValueError("marker in a version 1 file")
                labels = UNREADABLE
            entry = (labels, values(line["props"]))
            nodes[line["id"]] = entry + (UNREADABLE,) if unread_node else entry
        elif kind == "rel":
            if "unreadable" in line:
                if line["unreadable"] is not True or version == 1:
                    raise ValueError("bad unreadable rel line")
                statements.append((line["s"], line["p"], line["o"], line.get("graph"), UNREADABLE))
                continue
            statements.append((line["s"], line["p"], line["o"], line.get("graph"), values(line["quals"])))
    return state_root(nodes, statements)


# --- the revision chain --------------------------------------------------------------------------------------------

ZERO = "0" * 64


def _chain_enc(value: Any) -> bytes:
    return _enc("" if value is None else str(value))


#: The ten keys of a record's canonical JSON, in the order the note gives (ascending).
RECORD_KEYS = ("attr", "entity_id", "entity_kind", "flags", "graph", "new", "op", "ordinal", "prior", "seq")
_SHORT_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _json_string(value: str) -> str:
    """The note's escaping rule, written out: a quote, a backslash and the control characters below U+0020 are escaped
    (the five with a short form use it, the rest are ``\\u00`` and two lowercase hex digits); every other character, the
    slash, U+007F and anything not ASCII included, is written as itself."""
    out = []
    for ch in value:
        if ch in _SHORT_ESCAPES:
            out.append(_SHORT_ESCAPES[ch])
        elif ord(ch) < 0x20:
            out.append("\\u%04x" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _json_value(key: str, value: Any) -> str:
    if key in ("ordinal", "seq"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{key} is an integer, not {value!r}")
        return str(value)
    if key == "flags":
        return "[" + ",".join(_json_string(f) for f in value) + "]"
    if value is None:
        if key not in ("graph", "new", "prior"):
            raise TypeError(f"{key} is a string, never null")
        return "null"
    return _json_string(value)


def canonical_json(record: Dict[str, Any]) -> str:
    """The text a record is digested as, written from the note: the ten keys in ascending order, no spaces, the text
    fields as strings (an absent ``graph``, ``new`` or ``prior`` is ``null``), ``flags`` an array of strings in their
    stored order, ``ordinal`` and ``seq`` integers."""
    if sorted(record) != list(RECORD_KEYS):
        raise ValueError(f"a record has exactly the keys {RECORD_KEYS}, not {sorted(record)}")
    return "{" + ",".join(_json_string(k) + ":" + _json_value(k, record[k]) for k in RECORD_KEYS) + "}"


def graph_of_view(value: Optional[str]) -> Optional[str]:
    """A record's graph as the digest has it, from the ``graph`` column of the SQL view ``ledger_records``: SQL NULL is a
    record with no graph (JSON ``null``) and the empty string is the NUL character a genesis keeps for the default graph
    of a statement (JSON ``"\\u0000"``). A named graph is itself."""
    if value is None:
        return None
    return "\x00" if value == "" else value


def record_digest(record: Dict[str, Any]) -> str:
    """SHA-256 hex of the record's canonical JSON, as UTF-8 bytes."""
    return hashlib.sha256(canonical_json(record).encode("utf-8")).hexdigest()


def records_digest(digests: Sequence[str]) -> str:
    running = ZERO
    for d in digests:
        running = hashlib.sha256((running + d).encode("ascii")).hexdigest()
    return running


def chain_hash(
    *,
    prev: str,
    seq: int,
    kind: str,
    committed_ms: int,
    actor: Optional[str],
    actor_type: Optional[str],
    conn_user: Optional[str],
    op_count: int,
    state_root_hex: Optional[str],
    digests: Sequence[str],
) -> str:
    parts = [
        "ivg-ledger-chain-v1",
        prev,
        seq,
        kind,
        committed_ms,
        actor,
        actor_type,
        conn_user,
        op_count,
        state_root_hex,
        records_digest(digests),
    ]
    return hashlib.sha256(b"".join(_chain_enc(p) for p in parts)).hexdigest()
