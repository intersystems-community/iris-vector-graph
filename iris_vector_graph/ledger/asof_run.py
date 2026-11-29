"""Run a read-only Cypher statement as of a revision or a time (spec 265 story 3).

The answer comes from the ledger's reconstruction, never the live graph. The reconstruction is loaded into four global
temporary tables of their own (:mod:`asof_scratch`: rows private to the connection's process, not journalled, not
indexed by ``^KG``), and the statement's own SQL translation runs over them: the same translator every read uses, with
only the four data tables named in the scratch schema (``translator.data_schema``). A statement that cannot be answered
that way (a procedure, a variable-length pattern, a temporal edge) is refused by name before it runs; and a gate on the
translated SQL refuses anything that still names a live table or a function that reads the live graph, because such a
read would answer from the present and call it the past.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .errors import AsOfUnreadableError, AsOfUnsupportedError

#: IVG's functions that compute from their arguments alone (or, ``CY_PROPS_MAP``, from the table named in one of them,
#: which is the scratch table here). Any other function of the live schema in the SQL of an as-of read is refused.
_PURE_FUNCTIONS = frozenset(
    {
        "JSON_VALUE",
        "JSON_ARRAYLENGTH",
        "JSON_ARRAYGET",
        "JSON_KEYS",
        "LIST_CONCAT",
        "LIST_TAIL",
        "STR_SPLIT",
        "REGEX_MATCH",
        "RAND",
        "NEWID",
        "CYPHERFN_IVGTYPEERROR",
        "CYPHERFN_IVGRANGE",
    }
)


def _pure(name: str) -> bool:
    up = name.upper()
    return (up.startswith("CY_") and not up.startswith("CY_VLP_")) or up in _PURE_FUNCTIONS


def live_names_in(sql: str, live_schema: str) -> List[str]:
    """The names ``sql`` takes from the live IVG Schema that an as-of read must not: a table (the four data tables are
    the scratch ones here), or a function that is not known to compute from its arguments alone. In order of first
    appearance."""
    out: List[str] = []
    for m in re.finditer(rf"(?<![\w.]){re.escape(live_schema)}\.(\w+)", sql, re.IGNORECASE):
        name = m.group(1)
        if not _pure(name) and name not in out:
            out.append(name)
    return out


def refuse_live_names(sql: str, live_schema: str) -> None:
    names = live_names_in(sql, live_schema)
    if names:
        raise AsOfUnsupportedError(
            f"this statement reads {', '.join(names)} of the live graph, which is not the graph as of a revision; an "
            "as-of read was not run (nothing is answered from the live graph in its place)"
        )
