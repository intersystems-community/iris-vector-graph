"""Spec 266: the long strings the long-string files write (tests/e2e/test_266_long_string_e2e.py, the direct writers;
tests/e2e/test_266_us4_long_string_e2e.py, the ledger).

The typed classes tell a stored string from a stored number by ``$ASCII($ListBuild(x), 2)``, the type byte of a
one-element list, which is the second byte only while the element is short (under 255 bytes; test_266_long_string_e2e's docstring has
the long form). Every value of ``LONG`` is a string of 254 bytes or more, chosen so that second byte runs through
every type code; ``CONTROLS`` are short values beside them, so
a long string sorted or grouped as another kind lands in the wrong place.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

def _list_text(n_items: int) -> str:
    return "[" + ", ".join(["1"] * n_items) + "]"


#: (case id, value): every value is a string of 254 bytes or more
LONG: Tuple[Tuple[str, str], ...] = (
    *((f"b{n}", "b" * n) for n in range(254, 266)),  # the second byte of $ListBuild runs through every type code
    ("a300", "a" * 300),
    ("d259", "1" * 259),  # digits: an integer to a reader that takes it for a number
    ("d260", "2" * 260),
    ("d300", "7" * 300),
    ("neg300", "-" + "3" * 299),
    ("f300", "0." + "5" * 298),  # spells a float
    ("e300", "1" * 296 + "e+10"),  # spells a float in exponent form
    ("l297", _list_text(99)),  # parses as a JSON list
    ("m300", '{"a": "' + "x" * 291 + '"}'),  # parses as a JSON map
    ("w128", "Ā" * 128),  # wide characters: two bytes each
    ("w132", "Ā" * 132),
    ("w140", "Ā" * 140),
    ("w300", "Ā" * 300),
)
#: short values beside them, so a long string sorted or grouped as another kind lands in the wrong place
CONTROLS: Tuple[Tuple[str, Any], ...] = (("c_a", "a"), ("c_c", "c"), ("c_z", "zz"), ("c_int", 5), ("c_float", 0.5),
                                          ("c_true", True))
#: a second entity holding the same value, so GROUP BY and DISTINCT have a group of two to keep together
TWINS = ("a300", "d259", "b259", "w132", "f300")
VALUES: Dict[str, Any] = dict(LONG + CONTROLS)
ENTITIES: Tuple[Tuple[str, str], ...] = tuple((cid, cid) for cid in VALUES) + tuple((f"{cid}_2", cid) for cid in TWINS)
