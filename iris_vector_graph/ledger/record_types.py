"""Kinds in the ledger (spec 266, contracts/ledger-format.md): the wire's canonical text, the record flags, and the
value a recorded text and kind stand for.

A 4.9.0 op sends a value as the canonical text of its kind with the kind beside it (:func:`ledger_value`). A record a
typed apply writes carries ``pt=<prior kind>``, ``nt=<new kind>`` and ``rv=2`` after its other flags
(:func:`type_flags`, the Python twin of ``Graph.KG.TypedLedgerApply.TypeFlags``); a record without them is version 1,
written by 4.8.0 or by an op that sent no kind, and its values are the texts it holds.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, List, Optional, Tuple, Union

from iris_vector_graph.typed_kinds import KIND_LETTERS, _kind_of, node_marker, rel_marker

#: The kind names of the wire and the flags.
KINDS = tuple(KIND_LETTERS)
#: The flag that says a record is version 2 (typed); always the last of the type flags.
VERSION_FLAG = "rv=2"
_PRIOR, _NEW = "pt=", "nt="
#: A typed float's recorded text and the JSON leaf a typed relationship writer stores for it, for a float that JSON
#: cannot spell (typed_kinds.rel_stored, typed_kinds.REL_FLOAT_WORDS).
REL_FLOAT_LEAVES = {"nan": "NAN", "inf": "INF", "-inf": "-INF"}


def _flag_list(flags: Union[str, Iterable[str], None]) -> List[str]:
    if flags is None:
        return []
    if isinstance(flags, str):
        return [f for f in flags.split(",") if f]
    return [str(f) for f in flags if f]


def _check(kind: Any) -> str:
    if kind not in KINDS:
        raise ValueError(f"{kind!r} is no value kind; the kinds are {', '.join(KINDS)}")
    return kind


def type_flags(flags: Union[str, Iterable[str], None], prior_kind: str, new_kind: str) -> List[str]:
    """`flags` with the type flags of a record whose prior value has `prior_kind` and new value `new_kind` appended."""
    return [*_flag_list(flags), _PRIOR + _check(prior_kind), _NEW + _check(new_kind), VERSION_FLAG]


def record_kinds(flags: Union[str, Iterable[str], None]) -> Tuple[Optional[str], Optional[str], int]:
    """(prior kind, new kind, record version) a record's flags say; (None, None, 1) for an untyped record."""
    items = _flag_list(flags)
    if VERSION_FLAG not in items:
        return None, None, 1
    prior = next((f[len(_PRIOR):] for f in items if f.startswith(_PRIOR)), None)
    new = next((f[len(_NEW):] for f in items if f.startswith(_NEW)), None)
    return prior, new, 2


def without_kinds(flags: Union[str, Iterable[str], None]) -> List[str]:
    """`flags` without the type flags: what a tombstone (spec 256) keeps of a typed record's flags."""
    return [f for f in _flag_list(flags) if f != VERSION_FLAG and not f.startswith((_PRIOR, _NEW))]


# --------------------------------------------------------------------------------------------- the wire's values


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _check_elements(value: Any) -> None:
    """A list or map holds only JSON values: TypeError for any other element (bytes, a set, a tuple, an object)."""
    if isinstance(value, list):
        for v in value:
            _check_elements(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(type(k).__name__)
            _check_elements(v)
    elif value is not None and not isinstance(value, (bool, int, float, str)):
        raise TypeError(type(value).__name__)


def ledger_value(value: Any) -> Tuple[str, str]:
    """(kind, canonical text) a changeset sends for `value` (contracts/ledger-format.md, "Wire op").

    TypeError for a value of no kind (bytes, a set, a tuple, any other object, at any depth); ValueError for NaN or
    an infinity inside a list or map, which JSON cannot spell."""
    kind = _kind_of(value)
    if kind == "string" and not isinstance(value, str):
        raise TypeError(type(value).__name__)
    if kind == "null":
        return kind, ""
    if kind == "boolean":
        return kind, "true" if value else "false"
    if kind == "integer":
        return kind, str(int(value))
    if kind == "float":
        return kind, repr(float(value))
    if kind in ("list", "map"):
        _check_elements(value)
        return kind, _canonical(value)
    return kind, value


def plain(kind: str, text: str, store: str) -> bool:
    """Whether a value is a string 4.8.0 reads as that string in `store` ("node" or "rel"): its ``type`` stays out of
    the changeset fingerprint, so the op keeps its 4.8.0 fingerprint."""
    if kind != "string":
        return False
    marker = node_marker if store == "node" else rel_marker
    return marker("string", text) is None


def value_of(text: Optional[str], kind: Optional[str]) -> Any:
    """The value a recorded `text` of `kind` stands for; an untyped (version 1) text is itself."""
    if kind is None:
        return text
    if kind == "null" or text is None:
        return None
    if kind == "integer":
        return int(text)
    if kind == "float":
        return float(text)  # repr's text, 'nan', 'inf' and '-inf' included
    if kind == "boolean":
        return text == "true"
    if kind in ("list", "map"):
        return json.loads(text)
    return text


class TypedText(str):
    """A replayed value: its recorded text, with ``kind`` the kind its typed record carries. It is equal to, and hashes
    as, its text, so a reader of text reads it as before; a reader of kinds asks ``kind_of``."""

    kind: str

    def __new__(cls, text: str, kind: str) -> "TypedText":
        obj = super().__new__(cls, text)
        obj.kind = kind
        return obj

    def __reduce__(self):
        return (TypedText, (str(self), self.kind))


def typed(text: Optional[str], kind: Optional[str]) -> Optional[str]:
    """A record's text as the replay holds it: a :class:`TypedText` when the record is typed, the text itself when
    it is not (version 1), None for no value (a null kind included)."""
    if text is None or kind == "null":
        return None
    return text if kind is None else TypedText(text, kind)


def kind_of(value: Any) -> Optional[str]:
    """The recorded kind of a replayed value, None for an untyped one (and for anything else)."""
    return value.kind if isinstance(value, TypedText) else None


def export_value(value: Any, store: str) -> Any:
    """A replayed value as the export writes it (contracts/ledger-format.md, "Export"): ``{"type", "value"}`` for a
    value with a recorded kind, but for a string 4.8.0 reads as that string in `store`, which is its text."""
    kind = kind_of(value)
    if kind is None or plain(kind, str(value), store):
        return str(value) if isinstance(value, TypedText) else value
    return {"type": kind, "value": str(value)}


_INTEGER_TEXT = re.compile(r"-?[0-9]+")
_FLOAT_TEXT = re.compile(r"-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|nan|inf|-inf")


def import_value(wire: Any) -> Any:
    """The value a ledger export of version 3 writes as `wire` (contracts/ledger-format.md, "Export"): a plain string
    is itself, and ``{"type", "value"}`` the value of that kind its canonical text spells (:func:`value_of`).

    ValueError for anything else, a text its kind cannot spell included (``{"type": "integer", "value": "x"}``)."""
    if isinstance(wire, str):
        return wire
    if not (isinstance(wire, dict) and set(wire) == {"type", "value"} and isinstance(wire["value"], str)):
        raise ValueError(f"{json.dumps(wire)[:200]} is neither a string nor a typed value {{\"type\", \"value\"}}")
    kind, text = wire["type"], wire["value"]
    if kind not in KINDS or kind == "null":
        raise ValueError(f"{kind!r} is no kind a value is exported with")
    if kind == "integer":
        spelled = _INTEGER_TEXT.fullmatch(text) is not None
    elif kind == "float":
        spelled = _FLOAT_TEXT.fullmatch(text) is not None
    elif kind == "boolean":
        spelled = text in ("true", "false")
    elif kind == "list":
        spelled = isinstance(_json_or_none(text), list)
    elif kind == "map":
        spelled = isinstance(_json_or_none(text), dict)
    else:
        spelled = True
    if not spelled:
        raise ValueError(f"{text[:200]!r} is not the text of a {kind}")
    return value_of(text, kind)


def _json_or_none(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


__all__ = ["KINDS", "REL_FLOAT_LEAVES", "VERSION_FLAG", "TypedText", "export_value", "import_value", "kind_of",
           "ledger_value", "plain", "record_kinds", "type_flags", "typed", "value_of", "without_kinds"]
