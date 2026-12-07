"""openCypher's comparison, equality, ordering and equivalence of values, for the spec 266 SC-002 filter matrix's
expected rows (tests/e2e/test_266_filter_matrix_e2e.py).

Written from the openCypher TCK and the Cypher 9 rules it tests, never from IVG output. tests/unit/
test_266_cypher_compare.py checks each function against the TCK scenarios cited here.

* Equality (``=``, ``<>``, ``IN``): TCK expressions/comparison/Comparison1.feature [6]-[9], [15], [16]. A null on
  either side is null; numbers compare by value whatever their kind (``1 = 1.0``); NaN equals nothing, itself
  included; values of different kinds are unequal (``'1' = 1`` is false); lists and maps compare element by element,
  and an element pair that is null makes the whole null unless another pair is unequal.
* Ordering comparisons (``<``, ``<=``, ``>``, ``>=``): TCK Comparison2.feature [3]-[6]. Numbers by value, strings by
  code point, booleans with ``false < true`` (Cypher 9, "Comparison operators"), lists lexicographically
  (Comparison2 [4]); any other pair is null (Comparison2 [3], [6]); NaN against a number is false, against another
  kind null (Comparison2 [5]).
* ``ORDER BY``: TCK clauses/return-orderby/ReturnOrderBy1.feature [1]-[11]: map, node, relationship, list, path,
  string, boolean, number, then null; NaN after every other number ([11]); lists element by element ([9]).
* ``DISTINCT``: equivalence (Cypher 9, "Equality and equivalence"; TCK clauses/return/Return5.feature [2]): equality,
  except that null is equivalent to null and NaN to NaN.
"""

from __future__ import annotations

import math
from typing import Any, Optional, Tuple


def _kind(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, (list, tuple)):
        return "list"
    if isinstance(v, dict):
        return "map"
    raise TypeError(f"no openCypher kind for {v!r}")


def _nan(v: Any) -> bool:
    return isinstance(v, float) and math.isnan(v)


def equals(a: Any, b: Any) -> Optional[bool]:
    """``a = b`` in openCypher: True, False or None (null)."""
    ka, kb = _kind(a), _kind(b)
    if ka == "null" or kb == "null":
        return None
    if ka != kb:
        return False
    if ka == "number":
        return False if _nan(a) or _nan(b) else a == b
    if ka in ("string", "boolean"):
        return a == b
    if ka == "list":
        if len(a) != len(b):
            return False
        return _all(equals(x, y) for x, y in zip(a, b))
    if set(a) != set(b):
        return False
    return _all(equals(a[k], b[k]) for k in a)


def _all(results) -> Optional[bool]:
    unknown = False
    for r in results:
        if r is False:
            return False
        if r is None:
            unknown = True
    return None if unknown else True


def not_equals(a: Any, b: Any) -> Optional[bool]:
    r = equals(a, b)
    return None if r is None else not r


def in_list(a: Any, items: list) -> Optional[bool]:
    """``a IN items``: True when an element equals `a`, null when none does and one comparison is null."""
    unknown = False
    for x in items:
        r = equals(a, x)
        if r is True:
            return True
        if r is None:
            unknown = True
    return None if unknown else False


def _order3(a: Any, b: Any) -> Optional[int]:
    """-1, 0, 1 for an ordering comparison of `a` and `b`; None when openCypher answers null."""
    ka, kb = _kind(a), _kind(b)
    if ka == "null" or kb == "null":
        return None
    if ka != kb:
        return None
    if ka == "number":
        if _nan(a) or _nan(b):
            return 2  # every comparison of NaN with a number is false (Comparison2 [5])
        return (a > b) - (a < b)
    if ka in ("string", "boolean"):
        return (a > b) - (a < b)
    if ka == "list":
        for x, y in zip(a, b):
            if equals(x, y) is True:
                continue
            return _order3(x, y)
        return (len(a) > len(b)) - (len(a) < len(b))
    return None  # maps have no order (Comparison2 [3])


def compare(op: str, a: Any, b: Any) -> Optional[bool]:
    """``a <op> b`` for each FR-007 comparison operator."""
    if op == "=":
        return equals(a, b)
    if op == "<>":
        return not_equals(a, b)
    c = _order3(a, b)
    if c is None:
        return None
    if c == 2:
        return False
    return {"<": c < 0, "<=": c <= 0, ">": c > 0, ">=": c >= 0}[op]


_RANK = {"map": 0, "list": 3, "string": 5, "boolean": 6, "number": 7, "null": 9}


def order_key(v: Any) -> Tuple:
    """A key whose Python order is ``ORDER BY``'s ascending order (ties: values ORDER BY does not tell apart)."""
    k = _kind(v)
    if k == "number":
        return (_RANK[k], 1, 0.0) if _nan(v) else (_RANK[k], 0, float(v))
    if k in ("string", "boolean"):
        return (_RANK[k], v)
    if k == "list":
        return (_RANK[k], tuple(order_key(x) for x in v))
    return (_RANK[k],)


def equivalent(a: Any, b: Any) -> bool:
    """Whether DISTINCT keeps `a` and `b` as one row."""
    ka, kb = _kind(a), _kind(b)
    if ka == "null" or kb == "null":
        return ka == kb
    if ka != kb:
        return False
    if ka == "number":
        return (_nan(a) and _nan(b)) or a == b
    if ka == "list":
        return len(a) == len(b) and all(equivalent(x, y) for x, y in zip(a, b))
    if ka == "map":
        return set(a) == set(b) and all(equivalent(a[k], b[k]) for k in a)
    return a == b
