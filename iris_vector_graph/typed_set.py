"""Spec 266: a Cypher SET whose value is an expression over the row, worked out as typed text.

A SET value known before the statement runs is written with its kind by the translator (``typed_kinds``). One known
only when it runs (``SET r.w = r.w + 1``, ``SET n.p = coalesce(n.q, $v)``) is computed per row as *typed text*, the
marked text ``prop_values.decode_typed_text`` reads:

* ``"\\x01N" + digits``: an integer; ``"\\x01D" + text``: a float (``NAN``, ``INF``, ``-INF`` for NaN and the
  infinities); ``"\\x01S" + text``: a string; ``"\\x01J" + JSON``: a boolean, list or map;
* text with no mark: a node's stored bytes, which read as 4.8.0 reads them (CY_TYPED_ID answers an unmarked value as
  it is, FR-017);
* SQL NULL: null.

Each function here is the Python twin of a SQL function of the same job (Graph.KG.Cypher.TypedSet), held to it by
tests/e2e/test_266_typed_set_udfs_e2e.py, and to openCypher and ``typed_kinds`` by tests/unit/test_266_typed_set.py.
"""

from __future__ import annotations

import json
import math
from typing import Any, Optional, Tuple

from iris_vector_graph import typed_kinds as tk

MARK = "\x01"
_FLOAT_WORDS = {"NAN": math.nan, "INF": math.inf, "-INF": -math.inf}


def _float_text(x: float) -> str:
    if math.isnan(x):
        return "NAN"
    if math.isinf(x):
        return "INF" if x > 0 else "-INF"
    return repr(x)


def typed_text(value: Any) -> Optional[str]:
    """The typed text of a Python value: what a parameter or literal binds as. ValueError for NaN inside a list or map
    (JSON cannot spell it, and a marker types a whole leaf)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return MARK + "J" + ("true" if value else "false")
    if isinstance(value, int):
        return MARK + "N" + str(value)
    if isinstance(value, float):
        return MARK + "D" + _float_text(value)
    if isinstance(value, (list, dict)):
        try:
            return MARK + "J" + json.dumps(value, allow_nan=False)
        except ValueError as exc:
            raise ValueError("a list or map holding NaN or an infinity cannot be stored") from exc
    return MARK + "S" + str(value)


def decode(t: Any) -> Tuple[str, Any]:
    """``(kind, value)`` of typed text `t` (a non-text value, such as an IRIS number, is itself)."""
    if t is None:
        return "null", None
    if not isinstance(t, str):
        return tk._kind_of(t), t
    if not t.startswith(MARK) or len(t) < 2:
        return tk.node_reading_480(t)
    tag, text = t[1], t[2:]
    if tag == "N":
        if any(c in text for c in ".eE"):
            return "float", float(text)
        return "integer", int(text)
    if tag == "D":
        return "float", _FLOAT_WORDS[text.upper()] if text.upper() in _FLOAT_WORDS else float(text)
    if tag == "S":
        return "string", text
    if tag == "J":
        got = json.loads(text)
        return tk._kind_of(got), got
    return tk.node_reading_480(t)


def tmark(v: Any, kind: str) -> Optional[str]:
    """Typed text of native SQL value `v` of an expression whose kind the query fixes (`kind`: "string", "boolean",
    "integer", "float", "number", "list", "map"), or "" for none: an IRIS number is its kind, text a node's bytes."""
    if v is None:
        return None
    if kind == "string":
        return MARK + "S" + (_float_text(v) if isinstance(v, float) else str(v))
    if kind == "boolean":
        if v in (1, "1", "true") or v is True:
            return MARK + "Jtrue"
        if v in (0, "0", "false") or v is False:
            return MARK + "Jfalse"
        raise ValueError(f"not a boolean: {v!r}")
    if kind in ("integer", "float", "number"):
        if isinstance(v, str):
            v = float(v) if any(c in v for c in ".eE") or v.upper() in _FLOAT_WORDS else int(v)
        if kind == "integer":
            v = int(v)
        elif kind == "float":
            v = float(v)
        return typed_text(v)
    if kind in ("list", "map"):
        return MARK + "J" + (v if isinstance(v, str) else json.dumps(v))
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    return typed_text(v)


def _number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def java_float_text(x: float) -> str:
    """openCypher's `toString()` of a float (Java's Double.toString): `1.5`, `5.0`, `1.0E20`, `1.0E-7`, `NaN`."""
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "-0.0" if math.copysign(1.0, x) < 0 else "0.0"
    if 1e-3 <= abs(x) < 1e7:
        text = repr(x)
        return text if "." in text else text + ".0"
    from decimal import Decimal

    sign, digits, exp = Decimal(repr(x)).normalize().as_tuple()
    text = "".join(map(str, digits))
    return f"{'-' if sign else ''}{text[0]}.{text[1:] or '0'}E{len(digits) + exp - 1}"


def _num_text(x: Any) -> str:
    return java_float_text(x) if isinstance(x, float) else str(x)


def tarith(a: Any, op: str, b: Any) -> Optional[str]:
    """openCypher's `a op b` over typed texts (op "+", "-", "*", "/", "%", "^", or "neg" for unary minus of `a`), as
    typed text. TypeError where openCypher raises one, ZeroDivisionError for an integer divided by integer zero."""
    ka, x = decode(a)
    if op == "neg":
        if x is None:
            return None
        if not _number(x):
            raise TypeError("TypeError: InvalidArgumentType: - needs a number")
        return typed_text(-x)
    kb, y = decode(b)
    if x is None or y is None:
        return None
    if op == "+":
        if isinstance(x, list) or isinstance(y, list):
            left = x if isinstance(x, list) else [x]
            right = y if isinstance(y, list) else [y]
            if (not isinstance(x, list) and isinstance(x, dict)) or (not isinstance(y, list) and isinstance(y, dict)):
                raise TypeError("TypeError: InvalidArgumentType: + of a list and a map")
            return typed_text(left + right)
        if isinstance(x, str) and isinstance(y, str):
            return typed_text(x + y)
        if isinstance(x, str) and _number(y):
            return typed_text(x + _num_text(y))
        if _number(x) and isinstance(y, str):
            return typed_text(_num_text(x) + y)
    if not (_number(x) and _number(y)):
        raise TypeError(f"TypeError: InvalidArgumentType: {op} needs two numbers and got a value that is not one")
    both_int = isinstance(x, int) and isinstance(y, int)
    if op == "^":
        return typed_text(float(x) ** float(y))
    if op in ("+", "-", "*"):
        if not both_int:
            x, y = float(x), float(y)
        return typed_text(x + y if op == "+" else x - y if op == "-" else x * y)
    if op in ("/", "%"):
        if both_int:
            if y == 0:
                raise ZeroDivisionError("ArithmeticError: / by zero")
            q = abs(x) // abs(y) * (1 if (x >= 0) == (y >= 0) else -1)
            return typed_text(q if op == "/" else x - q * y)
        x, y = float(x), float(y)
        if op == "%":
            return typed_text(math.fmod(x, y) if y != 0 else math.nan)
        if y == 0:
            return typed_text(math.nan if x == 0 or math.isnan(x) else math.copysign(math.inf, x) * math.copysign(1, y))
        return typed_text(x / y)
    raise ValueError(f"unknown operator {op!r}")


def tlist(acc: Optional[str], e: Any) -> Optional[str]:
    """Typed text list `acc` with element `e` (typed text, None for null) appended: `[a, b]` built from row values."""
    _, items = decode(acc)
    if items is None:
        items = []
    items = list(items) + [decode(e)[1]]
    return typed_text(items)


def pval(t: Any) -> Any:
    """What a node SET stores in ``rdf_props.val`` for typed text `t` (``typed_kinds.node_stored``); unmarked bytes as
    they are, so the value reads as it read; None (no row) for null."""
    if t is None:
        return None
    if not isinstance(t, str) or not t.startswith(MARK) or len(t) < 2 or t[1] not in "NDSJ":
        return t
    kind, value = decode(t)
    return tk.node_stored(kind, value)


def pletter(t: Any) -> str:
    """The marker letter a node SET stores for typed text `t` (``typed_kinds.node_marker``), "" for none."""
    if t is None or not isinstance(t, str) or not t.startswith(MARK) or len(t) < 2 or t[1] not in "NDSJ":
        return ""
    kind, value = decode(t)
    return tk.node_marker(kind, value) or ""


def _leaf_json(t: Any) -> str:
    kind, value = decode(t)
    return tk.rel_stored(kind, value)


def qset(j: Optional[str], lf: str, t: Any) -> str:
    """Relationship qualifiers JSON `j` with leaf `lf` set to typed text `t` as ``typed_kinds.rel_stored`` spells it
    (in its place when `lf` is there, last otherwise), or removed for null. Compact JSON, as CY_QSET_T writes."""
    obj = json.loads(j) if j not in (None, "", "\x00") else {}
    parts = []
    done = False
    for k, v in obj.items():
        if k == lf:
            done = True
            if t is None:
                continue
            parts.append(json.dumps(k) + ":" + _leaf_json(t))
        else:
            parts.append(json.dumps(k) + ":" + json.dumps(v, separators=(",", ":")))
    if not done and t is not None:
        parts.append(json.dumps(lf) + ":" + _leaf_json(t))
    return "{" + ",".join(parts) + "}"


def qwrites(lf: str, t: Any) -> str:
    """The writes map CY_QMERGE_T merges into the row's marker for leaf `lf` set to typed text `t`: its letter
    (``typed_kinds.rel_marker``), "" for none."""
    kind, value = decode(t)
    letter = "" if t is None else (tk.rel_marker(kind, value) or "")
    return json.dumps({lf: letter})
