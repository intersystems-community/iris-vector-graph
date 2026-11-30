"""The decisions about the names 4.7.2 accepted and nothing implemented, and the text of docs/CYPHER_FUNCTIONS.md, written
from `function_catalog` (the doc is that table, so the two cannot differ: tests/unit/test_480_function_catalog.py)."""

from __future__ import annotations

import re

from .function_catalog import FIXTURE_SETUP, IMPLEMENTED, REFUSED, SECTIONS

#: What 4.7.2 accepted and nothing implemented: each name or form, and the decision. `implemented` has a known-answer test
#: on both routes (tests/e2e/test_480_function_catalog_e2e.py); `refused` raises a named error at translation
#: (tests/unit/test_480_function_catalog.py, tests/unit/test_480_function_fixes.py). (name or form, decision, what it is now.)
DECISIONS = (
    ("toIntegerList(list)", "implemented", "each element as `toInteger` converts it; a list written in the query or a parameter's"),
    ("toFloatList(list)", "implemented", "each element as `toFloat` converts it; a list written in the query or a parameter's"),
    ("toBooleanList(list)", "implemented", "each element as `toBoolean` converts it; a list written in the query or a parameter's"),
    ("toStringList(list)", "implemented", "each element as `toString` converts it; a list written in the query or a parameter's"),
    ("lTrim(s, char)", "implemented", "`TRIM(LEADING char FROM s)`, for one character written in the query"),
    ("rTrim(s, char)", "implemented", "`TRIM(TRAILING char FROM s)`, for one character written in the query"),
    ("bTrim(s, char)", "implemented", "`TRIM(BOTH char FROM s)`, for one character written in the query"),
    ("toList(x)", "refused", REFUSED["tolist"]),
    ("valueType(x)", "refused", REFUSED["valuetype"]),
    ("point(map)", "refused", REFUSED["point"]),
    ("distance(a, b)", "refused", REFUSED["distance"]),
    ("normalize(s [, form])", "refused", REFUSED["normalize"]),
    ("values(x)", "refused", REFUSED["values"]),
    (
        "vector_distance(a, b) and vector_similarity(a, b), two vectors",
        "refused",
        "the functions score a node against a query vector; comparing two vectors is `vector.similarity.cosine` in Neo4j, "
        "which IVG does not have",
    ),
    (
        "vector_distance(n, v, metric) and vector_similarity(n, v, metric)",
        "refused",
        "IVG scores by cosine only; there is no metric argument",
    ),
    (
        "nodes(x) and relationships(x) of what is not a path",
        "refused",
        "they read a path; any other argument was the SQL call NODES(..), SQLCODE -359",
    ),
    (
        "duration.realtime(), duration.statement(), duration.transaction()",
        "refused",
        "not Cypher functions (the clocks belong to date, datetime, localdatetime, time and localtime): unknown function",
    ),
    ("duration.truncate(unit, d)", "refused", "not a Cypher function (`date.truncate` and its four kinds are): unknown function"),
    (
        "duration.fromEpoch(s, ns), duration.fromEpochMillis(ms)",
        "refused",
        "not Cypher functions (`datetime.fromEpoch` is): unknown function",
    ),
)

#: Functions that answered wrongly and now answer what the manual says, each with what it answered.
CORRECTED = (
    ("isNaN(x), isInfinite(x)", "answered the number 1 or 0, and 0 for null; now a boolean, and null for null. `isInfinite()` with no argument is an arity error"),
    ("toBoolean(null), toBooleanOrNull(null)", "answered false; now null"),
    ("isEmpty(null)", "answered true; now null"),
    ("labels(null)", "answered the empty list; now null"),
    ("tail(null)", "failed with an SQL error; now null"),
    ("all, any, none, single over a null list", "answered true or false; now null"),
    (
        "date(1), datetime(true), duration([1]) and the other constructors of a number, a boolean or a list",
        "answered the argument as text; now an `InvalidArgumentType` error",
    ),
    (
        "RETURN date('2020-05-17') and every function of constants that folds to text",
        "came back as 2020 (or 0) when an earlier statement of the session was `RETURN 5`, because IRIS cached the select as a number; the text is now cast",
    ),
    ("stDev(x), stDevP(x)", "answered a `decimal.Decimal` (and the integer 0 for one value); now a float"),
    (
        "trim(s, c), ltrim(s, c), rtrim(s, c)",
        "reached SQL with a second argument (SQLCODE -1); `trim` takes one argument, `ltrim` and `rtrim` a character",
    ),
)

_PROSE_TOP = """# Cypher functions

Every function IVG's Cypher accepts, with its signature, one example and the exact answer the example returned, and
what it does with null. A name that is not here is an `UnknownFunction` error, or, when the Cypher manuals define it and
IVG does not implement it, an `UnsupportedFunction` error that says so ([Names IVG does not
implement](#names-ivg-does-not-implement)).

This file is written from `iris_vector_graph/cypher/function_catalog.py`. `tests/unit/test_480_function_catalog.py` fails
when a name the translator accepts is missing from it, or is listed here and not accepted, and
`tests/e2e/test_480_function_catalog_e2e.py` runs every example below on both Cypher routes (the native executor first,
and SQL) and checks the answer shown.

Conventions. Function names are not case sensitive. A function of a null argument is null unless it says otherwise.
Temporal values (`date`, `datetime`, ...) are ISO 8601 text. A function of the wrong kind of argument is a named error
(`InvalidArgumentType`, `InvalidNumberOfArguments`), never a guess.

## Example data

The examples that read a node or a relationship (`labels`, `keys`, `type`, `shortestPath`, `exists` and the others under
[graph elements and paths](#graph-elements-and-paths)) read this data, in a namespace IVG is set up in:

```cypher
{fixture}
```

The vector examples read two nodes of the graph `fn470vec`, each stored with `engine.create_node(id, labels=["FnVec"],
graph="fn470vec")` and `engine.store_embedding(id, vector, graph="fn470vec")`: `fnv:p` holds `[1.0, 0.0, 0.0]` and `fnv:q`
holds `[1.0, 1.0, 0.0]`.

"""


def render_answer(value) -> str:
    """A Python answer as the Cypher text of the same value."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return "'" + value.replace("'", "\\'") + "'"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(render_answer(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {render_answer(v)}" for k, v in value.items()) + "}"
    return repr(value)


def slug(title: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^a-z0-9 _-]", "", title.lower()).strip().replace(" ", "-")


def render_doc() -> str:
    """The text of docs/CYPHER_FUNCTIONS.md."""
    out = [_PROSE_TOP.replace("{fixture}", FIXTURE_SETUP.replace(" -[", "\n  -[", 1))]
    for title, names in SECTIONS:
        out.append(f"## {title}\n")
        for name in names:
            fn = IMPLEMENTED[name]
            out.append(f"### `{fn.signature}`\n")
            if fn.note:
                out.append(fn.note + "\n")
            out.append(f"```cypher\n{fn.example}\n```\n")
            out.append(f"Returns `{render_answer(fn.answer)}`.\n")
            if fn.null_example:
                out.append(f"Null: `{fn.null_example}` returns `null`.\n")
    out.append("## Names IVG does not implement\n")
    out.append(
        "Each is refused when the query is translated, with an error that names the function and says it is not supported, "
        "for example `UnsupportedFunction: point() is not supported by IVG: ...`. None is sent to IRIS.\n"
    )
    out.append("| Name | Why |\n| --- | --- |")
    for name, why in REFUSED.items():
        out.append(f"| `{name}` | {why} |")
    out.append("")
    out.append("## What 4.7.2 accepted and nothing implemented\n")
    out.append(
        "Names and forms the translator let through that no function stood behind (they parsed, then answered wrongly or "
        "failed late in IRIS), with the decision for each: implemented, with a known-answer test on both routes, or refused "
        "by name.\n"
    )
    out.append("| Name or form | Decision | What it is now |\n| --- | --- | --- |")
    for form, decision, what in DECISIONS:
        out.append(f"| `{form}` | {decision} | {what} |")
    out.append("")
    out.append("## Answers corrected in 4.8.0\n")
    out.append("Functions that existed and answered wrongly:\n")
    for form, what in CORRECTED:
        out.append(f"- `{form}`: {what}.")
    out.append("")
    return "\n".join(out)
