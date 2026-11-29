"""A deterministic generator of valid openCypher queries, built from the productions of the openCypher grammar.

The TCK exercises fixed scenarios. This enumerates what it never wrote: every identifier form the grammar allows in
every place an identifier goes (a property key after a dot, a map key, a label, a relationship type, a parameter, a
variable, an alias), every kind of expression in every position that takes one, and the clauses in sequence, each
carrying every kind of variable (node, relationship, path, list of relationships, list, map, scalar) into the next.

It needs no database: a query is *valid* when the grammar derives it, and IVG's parser and translator are the
system under test. ``generate(seed, scale)`` answers the same list for the same arguments. The seed only picks which
members of each tier the ``small`` scale keeps (about 6,700 queries, what the unit tests run); the ``full`` scale is
exhaustive (about 185,000).

``scripts/dev/cypher_grammar_gaps.json`` lists what IVG refuses: one rule per root cause, a documented gap, or a
construct of the vendored GQL-flavoured grammar that openCypher 9 does not have. ``gap_for`` says which rule explains a
refusal. ``tests/unit/test_480_hunt_grammar.py`` holds one strict xfail per root cause.

Run it as a script to print the queries (``python scripts/dev/cypher_grammar_gen.py --count``).
"""

from __future__ import annotations

import itertools
import json
import os
import random
import re
import sys
from dataclasses import dataclass, field
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

# --------------------------------------------------------------------------------------------------------------------
# identifiers

#: every word the grammar lists as <non-reserved word>, which <identifier> accepts, plus the words openCypher 9 reserves
KEYWORDS: Tuple[str, ...] = (
    "ALLSHORTESTPATHS ALL AND ANY AS ASC ASCENDING BY CALL CASE CONTAINS COUNT CREATE DELETE DESC DESCENDING DETACH "
    "DISTINCT ELSE END ENDS EXISTS FALSE GROUP GROUPS IN INF INFINITY IS LIMIT MATCH MERGE NAN NONE NOT NULL OFFSET ON "
    "OPTIONAL OR ORDER PATH PATHS REDUCE REMOVE RETURN SET SHORTEST SHORTESTPATH SINGLE SKIP STARTS THEN TRIM TRUE "
    "UNION UNWIND WHEN WHERE WITH XOR YIELD "
    "CONSTRAINT DO FOR REQUIRE UNIQUE MANDATORY SCALAR OF ADD DROP FILTER EXTRACT FOREACH"
).split()

#: identifier forms that are not keywords: plain, unicode, and the ones with a character a plain name cannot hold
PLAIN_FORMS: Tuple[str, ...] = (
    "name", "Name", "_x", "x1", "x_y", "a", "E", "e1", "f", "x", "id", "type", "labels", "keys", "size", "node",
    "naïve", "名前", "Ünï", "日本語", "ñ", "ß", "αβγ", "café", "x́",
)
DELIMITED_FORMS: Tuple[str, ...] = (
    "`a b`", "`order`", "`a-b`", "`1x`", "`a``b`", "`é`", "`名前`", "`a.b`", "`a:b`", "`$x`", "`}`", "`x y z`",
    "`MATCH`", "`n`", "`a;b`", "`a'b`", '`a"b`', "`a\\b`", "`(x)`", "`[x]`", "`-`",
)


def keyword_forms() -> List[str]:
    out: List[str] = []
    for k in KEYWORDS:
        out += [k.lower(), k]
    out += [k.capitalize() for k in ("order", "match", "return", "end", "where")]
    return out


def identifier_forms() -> List[str]:
    """Every identifier form a name position takes (no duplicates, a stable order)."""
    return list(dict.fromkeys(list(PLAIN_FORMS) + list(DELIMITED_FORMS) + keyword_forms()))


def param_name(ident: str) -> str:
    """The key a parameter dictionary holds for ``$ident`` (a delimited name is held without its backticks)."""
    if ident.startswith("`") and ident.endswith("`"):
        return ident[1:-1].replace("``", "`")
    return ident


#: parameter names beyond identifiers: the grammar's <parameter name> is an extended identifier, so digits may start it
EXTENDED_PARAM_NAMES: Tuple[str, ...] = ("1", "0", "12x", "_", "_1", "9lives")

DEFAULT_PARAMS: Dict[str, object] = {
    "pint": 1, "pstr": "str", "lim": 2, "list": [1, 2, 3], "map": {"a": 1}, "props": {"a": 1, "b": "x"},
    "empty": [], "nid": "n1", "nids": ["n1", "n2"], "rows": [{"a": 1}, {"a": 2}],
}


@dataclass
class Q:
    """One generated query with the parameters it needs and the tier that made it."""

    text: str
    params: Dict[str, object] = field(default_factory=dict)
    tier: str = ""
    ext: bool = False  # derived by the vendored grammar but beyond openCypher 9 (GQL-style syntax)
    parse_only: bool = False  # a procedure the engine answers: translating it without an engine proves nothing


def _mk(text: str, tier: str, extra: Optional[Dict[str, object]] = None, ext: bool = False) -> Q:
    p = dict(DEFAULT_PARAMS)
    if extra:
        p.update(extra)
    return Q(text, p, tier, ext, parse_only=("CALL db." in text or "CALL dbms." in text or "CALL `db`" in text))


# --------------------------------------------------------------------------------------------------------------------
# tier 1: identifier forms in every identifier position

# (template, kind of the parameter value when the position is a parameter, "ext" when beyond openCypher 9)
# X is the identifier form under test, Y a second identifier form
_POSITIONS: List[Tuple[str, str]] = [
    # property key after a dot
    ("MATCH (n) RETURN n.{X}", ""),
    ("MATCH (n) WHERE n.{X} = 1 RETURN n", ""),
    ("MATCH (n) WHERE n.{X} IS NOT NULL RETURN n.{X} AS v ORDER BY n.{X}", ""),
    ("MATCH (n) RETURN n ORDER BY n.{X} DESC", ""),
    ("MATCH (n) SET n.{X} = 1", ""),
    ("MATCH (n) SET n.{X} = n.{X} + 1 RETURN n.{X}", ""),
    ("MATCH (n) REMOVE n.{X}", ""),
    ("MATCH ()-[r]->() RETURN r.{X}", ""),
    ("MATCH ()-[r]->() WHERE r.{X} > 1 RETURN r", ""),
    ("MATCH ()-[r]->() SET r.{X} = 1", ""),
    ("MATCH ()-[r]->() REMOVE r.{X}", ""),
    ("WITH {{a: 1}} AS m RETURN m.{X}", ""),
    ("WITH {{{X}: 1}} AS m RETURN m.{X}", ""),
    ("MATCH (n) RETURN n.{X}.{Y}", ""),
    ("MATCH (n) WITH n.{X} AS v RETURN v", ""),
    ("MATCH (n) RETURN count(n.{X})", ""),
    ("MATCH (n) RETURN n.{X}, count(*)", ""),
    ("MATCH (n) RETURN n {{.{X}}}", ""),
    ("MATCH (n) RETURN n {{.{X}, .{Y}}}", ""),
    ("MATCH (n) RETURN n {{{X}: n.a}}", ""),
    ("MATCH (n) WITH n, 1 AS {X} RETURN n {{{X}}}", ""),
    ("CREATE (n {{{X}: 1}}) RETURN n.{X}", ""),
    ("CREATE (n:L {{{X}: 1, {Y}: 2}}) RETURN n", ""),
    ("MATCH (n {{{X}: 1}}) RETURN n", ""),
    ("MATCH (n:L {{{X}: 'v'}}) RETURN n", ""),
    ("MATCH (n)-[r:T {{{X}: 1}}]->(m) RETURN r", ""),
    ("CREATE (a)-[r:T {{{X}: 1}}]->(b)", ""),
    ("MERGE (n:L {{{X}: 1}})", ""),
    ("MERGE (n:L {{{X}: 1}}) ON CREATE SET n.{Y} = 1", ""),
    ("MERGE (n:L {{k: 1}}) ON MATCH SET n.{X} = 2", ""),
    ("MERGE (n:L {{k: 1}}) ON CREATE SET n += {{{X}: 1}}", ""),
    ("MATCH (n) SET n += {{{X}: 1}}", ""),
    ("MATCH (n) SET n = {{{X}: 1, {Y}: 2}}", ""),
    ("RETURN {{{X}: 1}} AS m", ""),
    ("RETURN {{{X}: 1, {Y}: [1, 2], z: {{{X}: null}}}} AS m", ""),
    ("RETURN {{{X}: 1}}.{X} AS v", ""),
    ("RETURN {{a: {{{X}: 5}}}}.a.{X} AS v", ""),
    ("MATCH (n) RETURN properties(n).{X}", ""),
    ("MATCH (n) RETURN keys(n)[0] = '{SX}'", ""),
    # label
    ("MATCH (n:{X}) RETURN n", ""),
    ("MATCH (n:{X}:{Y}) RETURN n", ""),
    ("MATCH (:{X}) RETURN count(*)", ""),
    ("OPTIONAL MATCH (n:{X}) RETURN n", ""),
    ("MATCH (n) WHERE n:{X} RETURN n", ""),
    ("MATCH (n) WHERE n:{X}:{Y} RETURN n", ""),
    ("MATCH (n) WHERE NOT n:{X} RETURN n", ""),
    ("MATCH (n) RETURN n:{X}", ""),
    ("CREATE (n:{X})", ""),
    ("CREATE (n:{X}:{Y} {{a: 1}}) RETURN n", ""),
    ("CREATE (:{X})-[:T]->(:{Y})", ""),
    ("MATCH (n) SET n:{X}", ""),
    ("MATCH (n) SET n:{X}:{Y}", ""),
    ("MATCH (n) REMOVE n:{X}", ""),
    ("MATCH (n) REMOVE n:{X}:{Y}", ""),
    ("MERGE (n:{X})", ""),
    ("MERGE (n:{X} {{k: 1}})", ""),
    ("MERGE (n:{X}:{Y} {{k: 1}})", ""),
    ("MATCH (n) WHERE EXISTS {{ (n)-[:T]->(:{X}) }} RETURN n", ""),
    ("MATCH (n:{X}) RETURN labels(n)", ""),
    ("MATCH (n) RETURN labels(n) = ['{SX}']", ""),
    ("MATCH (n) WHERE '{SX}' IN labels(n) RETURN n", ""),
    # relationship type
    ("MATCH (a)-[:{X}]->(b) RETURN a", ""),
    ("MATCH (a)<-[:{X}]-(b) RETURN a", ""),
    ("MATCH (a)-[:{X}]-(b) RETURN a", ""),
    ("MATCH (a)-[r:{X}]->(b) RETURN type(r)", ""),
    ("MATCH (a)-[r:{X}|{Y}]->(b) RETURN r", ""),
    ("MATCH (a)-[r:{X}|:{Y}]->(b) RETURN r", ""),
    ("MATCH (a)-[:{X}*1..3]->(b) RETURN b", ""),
    ("MATCH (a)-[r:{X}*]->(b) RETURN r", ""),
    ("MATCH (a)-[r:{X}*2]->(b) RETURN b", ""),
    ("MATCH p = (a)-[:{X}*..2]->(b) RETURN p", ""),
    ("MATCH (a)-[r:{X}]->(b) WHERE type(r) = '{SX}' RETURN a", ""),
    ("MATCH (a)-[r]->(b) WHERE type(r) = '{SX}' RETURN a", ""),
    ("MATCH (a)-[r]->(b) WHERE type(r) IN ['{SX}', '{SY}'] RETURN a", ""),
    ("MATCH (a), (b) CREATE (a)-[:{X}]->(b)", ""),
    ("MATCH (a), (b) CREATE (a)-[r:{X} {{w: 1}}]->(b) RETURN r", ""),
    ("MATCH (a), (b) CREATE (a)<-[:{X}]-(b)", ""),
    ("MATCH (a), (b) MERGE (a)-[:{X}]->(b)", ""),
    ("MATCH (a), (b) MERGE (a)-[r:{X}]->(b) ON CREATE SET r.w = 1", ""),
    ("MATCH (a), (b) MERGE (a)-[r:{X}]->(b) ON MATCH SET r.w = 2", ""),
    ("MATCH (n) WHERE (n)-[:{X}]->() RETURN n", ""),
    ("MATCH (n) WHERE NOT (n)-[:{X}]->() RETURN n", ""),
    ("MATCH (n) RETURN size((n)-[:{X}]->())", ""),
    ("MATCH (n) RETURN [(n)-[:{X}]->(m) | m.a]", ""),
    ("MATCH (n) WHERE EXISTS {{ (n)-[:{X}]->() }} RETURN n", ""),
    ("MATCH p = (a)-[:{X}]->(b) RETURN length(p)", ""),
    ("MATCH p = shortestPath((a)-[:{X}*..4]->(b)) RETURN p", ""),
    # parameter
    ("RETURN ${X} AS v", "int"),
    ("MATCH (n) WHERE n.k = ${X} RETURN n", "int"),
    ("MATCH (n {{k: ${X}}}) RETURN n", "int"),
    ("MATCH (n) WHERE n.k IN ${X} RETURN n", "list"),
    ("MATCH (n) RETURN n SKIP ${X}", "int"),
    ("MATCH (n) RETURN n LIMIT ${X}", "int"),
    ("MATCH (n) RETURN n SKIP ${X} LIMIT ${Y}", "int"),
    ("UNWIND ${X} AS x RETURN x", "list"),
    ("UNWIND ${X} AS row RETURN row.a", "rows"),
    ("CREATE (n {{k: ${X}}})", "int"),
    ("CREATE (n:L ${X})", "map"),
    ("CREATE (n ${X}) RETURN n", "map"),
    ("MERGE (n:L {{k: ${X}}})", "int"),
    ("MATCH (n) SET n += ${X}", "map"),
    ("MATCH (n) SET n = ${X}", "map"),
    ("MATCH (n) SET n.k = ${X}", "int"),
    ("MATCH (n) WHERE n.name STARTS WITH ${X} RETURN n", "str"),
    ("MATCH (n) WHERE n.name = ${X} OR n.k = ${Y} RETURN n", "int"),
    ("RETURN ${X} + 1 AS v", "int"),
    ("RETURN [${X}, ${Y}] AS v", "int"),
    ("RETURN {{k: ${X}}} AS v", "int"),
    ("RETURN CASE ${X} WHEN 1 THEN 'a' ELSE 'b' END AS v", "int"),
    ("RETURN coalesce(${X}, 0) AS v", "int"),
    ("RETURN ${X}.a AS v", "map"),
    ("RETURN ${X}[0] AS v", "list"),
    ("RETURN size(${X}) AS v", "list"),
    ("MATCH (n) WHERE n.k > ${X} AND n.k < ${Y} RETURN n", "int"),
    ("MATCH (a)-[r:T {{w: ${X}}}]->(b) RETURN r", "int"),
    ("MATCH (a)-[r:T*1..3]->(b) WHERE b.k = ${X} RETURN b", "int"),
    ("MATCH (n) WITH n, ${X} AS lim RETURN n LIMIT lim", "int"),
    ("MATCH (n) WHERE n.id = ${X} RETURN n", "str"),
    ("MATCH (n {{id: ${X}}}) RETURN n", "str"),
    ("CALL db.labels() YIELD label WHERE label = ${X} RETURN label", "str"),
    ("MATCH (n) RETURN n.a = ${X} AS v", "int"),
    # variable
    ("MATCH ({X}) RETURN {X}", ""),
    ("MATCH ({X}:L) RETURN {X}.a", ""),
    ("MATCH ({X}) WHERE {X}.a = 1 RETURN {X}", ""),
    ("MATCH ({X}) RETURN {X} AS {Y}", ""),
    ("MATCH (a)-[{X}]->(b) RETURN {X}", ""),
    ("MATCH (a)-[{X}:T]->(b) RETURN {X}.w", ""),
    ("MATCH {X} = (a)-->(b) RETURN {X}", ""),
    ("MATCH {X} = (a)-->(b) RETURN length({X}), nodes({X})", ""),
    ("MATCH {X} = (a)-[:T*1..2]->(b) RETURN {X}", ""),
    ("MATCH (a)-[{X}:T*1..2]->(b) RETURN {X}", ""),
    ("UNWIND [1, 2] AS {X} RETURN {X}", ""),
    ("UNWIND [1, 2] AS {X} RETURN {X} + 1 AS v ORDER BY v", ""),
    ("UNWIND [1, 2] AS {X} WITH {X} WHERE {X} > 1 RETURN {X}", ""),
    ("WITH 1 AS {X} RETURN {X}", ""),
    ("WITH 1 AS {X}, 2 AS {Y} RETURN {X} + {Y}", ""),
    ("MATCH (n) WITH n AS {X} RETURN {X}.a", ""),
    ("MATCH (n) WITH n.a AS {X} ORDER BY {X} RETURN {X}", ""),
    ("MATCH (n) RETURN n.a AS {X} ORDER BY {X}", ""),
    ("MATCH (n) RETURN count(*) AS {X}", ""),
    ("MATCH (n) RETURN n.a AS {X}, count(*) AS {Y}", ""),
    ("MATCH (n) WITH count(*) AS {X} RETURN {X}", ""),
    ("MATCH (n) WITH collect(n) AS {X} RETURN size({X})", ""),
    ("MATCH (n) WITH collect(n) AS {X} UNWIND {X} AS m RETURN m", ""),
    ("RETURN [{X} IN [1, 2] | {X} * 2] AS v", ""),
    ("RETURN [{X} IN [1, 2] WHERE {X} > 1] AS v", ""),
    ("RETURN [{X} IN [1, 2] WHERE {X} > 1 | {X}] AS v", ""),
    ("RETURN ALL({X} IN [1, 2] WHERE {X} > 0) AS v", ""),
    ("RETURN ANY({X} IN [1, 2] WHERE {X} > 1) AS v", ""),
    ("RETURN NONE({X} IN [1, 2] WHERE {X} > 5) AS v", ""),
    ("RETURN SINGLE({X} IN [1, 2] WHERE {X} > 1) AS v", ""),
    ("RETURN reduce({X} = 0, y IN [1, 2] | {X} + y) AS v", ""),
    ("RETURN reduce(a = 0, {X} IN [1, 2] | a + {X}) AS v", ""),
    ("MATCH (n) RETURN [({X})-->(m) WHERE {X} = n | m.a]", ""),
    ("MATCH (n) RETURN [{X} = (n)-->(m) | length({X})]", ""),
    ("CREATE ({X}:L) RETURN {X}", ""),
    ("CREATE ({X}:L {{a: 1}})-[{Y}:T]->(:M) RETURN {X}, {Y}", ""),
    ("MERGE ({X}:L {{a: 1}}) RETURN {X}", ""),
    ("MERGE ({X}:L {{a: 1}}) ON CREATE SET {X}.b = 1 RETURN {X}", ""),
    ("MATCH ({X}) SET {X}.a = 1", ""),
    ("MATCH ({X}) SET {X} += {{a: 1}}", ""),
    ("MATCH ({X}) SET {X}:L", ""),
    ("MATCH ({X}) REMOVE {X}.a", ""),
    ("MATCH ({X}) DETACH DELETE {X}", ""),
    ("MATCH ({X})-[{Y}]->() DELETE {Y}", ""),
    ("CALL db.labels() YIELD label AS {X} RETURN {X}", ""),
    ("CALL db.labels() YIELD label AS {X} WHERE {X} <> 'z' RETURN {X}", ""),
    ("MATCH (n) WITH n, count(*) AS {X} WHERE {X} > 0 RETURN n, {X}", ""),
    ("MATCH ({X}), ({Y}) RETURN {X}, {Y}", ""),
    ("MATCH ({X})-[:T]->({Y}) RETURN {X}, {Y}", ""),
    ("MATCH ({X})-[:T]->({Y}) WHERE {X} <> {Y} RETURN count(*)", ""),
    ("MATCH ({X}) WITH {X} ORDER BY {X}.a LIMIT 1 RETURN {X}", ""),
    ("MATCH (n) RETURN n AS {X}", ""),
    ("MATCH (n) RETURN DISTINCT n.a AS {X}", ""),
    ("MATCH (n) UNWIND labels(n) AS {X} RETURN {X}", ""),
    ("MATCH (n) UNWIND [1] AS {X} CREATE (m {{k: {X}}})", ""),
    ("MATCH (n) WITH n, [1, 2] AS {X} UNWIND {X} AS y RETURN n, y", ""),
    ("MATCH (n) WITH n, {{a: 1}} AS {X} RETURN {X}.a", ""),
    ("MATCH (n) RETURN CASE WHEN n.a = 1 THEN 1 END AS {X}", ""),
]

_PARAM_VALUE = {"int": 1, "list": [1, 2, 3], "map": {"a": 1}, "str": "str",
                "rows": [{"a": 1}, {"a": 2}]}


_VAR_START = "MATCH ({X}) RETURN {X}"
#: words that begin an expression of their own, so a variable of that name is ambiguous in the grammar itself
_LITERAL_WORDS = {"NULL", "TRUE", "FALSE", "INF", "INFINITY", "NAN", "NOT", "CASE"}


def _sq(name: str) -> str:
    """``name`` as the inside of a single-quoted string literal."""
    return name.replace("\\", "\\\\").replace("'", "\\'")


_FIXED_NAME = re.compile(r"(?<![\w.:$'`{])([a-z])(?![\w'`:])")


def _collides(name: str, tmpl: str) -> bool:
    """A variable position whose name is one the template already binds is a redeclaration, not a test of the name."""
    bare = name.strip("`")
    fixed = set(_FIXED_NAME.findall(tmpl.replace("{X}", "").replace("{Y}", "")))
    return bare in fixed


def _ident_queries(ids: List[str]) -> Iterator[Q]:
    var_from = [t for t, _ in _POSITIONS].index(_VAR_START)
    for idx, (tmpl, pk) in enumerate(_POSITIONS):
        uses_y = "{Y}" in tmpl
        is_var = idx >= var_from
        for x in ids:
            if is_var and (x.upper() in _LITERAL_WORDS or _collides(x, tmpl)):
                continue
            ys = _second_forms(ids, x) if uses_y else [None]
            for y in ys:
                if is_var and y is not None and (y.upper() in _LITERAL_WORDS or _collides(y, tmpl)):
                    continue
                text = tmpl.format(X=x, Y=y, SX=_sq(param_name(x)), SY=_sq(param_name(y)) if y else "")
                extra = None
                if pk:
                    extra = {param_name(x): _PARAM_VALUE[pk]}
                    if y is not None and "$" + str(y) in text:
                        extra[param_name(y)] = _PARAM_VALUE[pk]
                # a reserved word as a variable or alias is derived by the vendored grammar, not by openCypher 9
                bnf_only = is_var and (x.upper() in KEYWORDS or (y is not None and y.upper() in KEYWORDS))
                yield _mk(text, "ident", extra, ext=bnf_only)
    for n in EXTENDED_PARAM_NAMES:
        for tmpl, pk in _POSITIONS:
            if pk and "{Y}" not in tmpl and "${X}" in tmpl:
                yield _mk(tmpl.format(X=n, SX=n), "ident", {n: _PARAM_VALUE[pk]}, ext=True)
    # a delimited parameter name has the backticks in the query and none in the dictionary
    for tmpl, pk in _POSITIONS:
        if pk and "{Y}" not in tmpl and "${X}" in tmpl:
            for d in ("`a b`", "`order`", "`1`", "`a-b`"):
                yield _mk(tmpl.format(X=d, SX=_sq(param_name(d))), "ident", {param_name(d): _PARAM_VALUE[pk]})


def _second_forms(ids: List[str], x: str) -> List[str]:
    """The second identifier for a two-name position: a short, deterministic and varied choice, never ``x`` itself."""
    pool = ["name", "`a b`", "order", "MATCH", "`order`", "名前", "limit", "a", "ID", "end"]
    return [y for y in pool if y != x][:3]


# --------------------------------------------------------------------------------------------------------------------
# tier 2: every kind of expression in every position that takes one

PRELUDES: Dict[str, str] = {
    "graph": "MATCH p = (n:L)-[r:T]->(m:L) WITH p, n, r, m, [1, 2, 3] AS l, {a: 1, b: 'x'} AS mp, 5 AS s, 'str' AS t",
    "unwind": "UNWIND [1, 2, 3] AS s UNWIND ['a', 'b'] AS t WITH s, t, [1, 2, 3] AS l, {a: 1, b: 'x'} AS mp",
    "node": "MATCH (n:L)-[r:T]->(m:L) WITH n, r, m, 5 AS s, 'str' AS t, [1, 2, 3] AS l, {a: 1} AS mp",
    "": "",
}
_P_SCOPE = {"graph": {"p", "n", "r", "m", "l", "mp", "s", "t"}, "unwind": {"s", "t", "l", "mp"},
            "node": {"n", "r", "m", "s", "t", "l", "mp"}, "": set()}

# (expression, type, variables it reads)
# types: bool num str list map node rel path any agg
_E = [
    # literals
    ("1", "num"), ("0", "num"), ("-1", "num"), ("1.5", "num"), (".5", "num"), ("1e3", "num"), ("1E-3", "num"),
    ("0x1F", "num"), ("0o17", "num"), ("1.0e+2", "num"), ("2147483648", "num"), ("-9223372036854775808", "num"),
    ("'a'", "str"), ('"b"', "str"), ("'it\\'s'", "str"), ("'\\n\\t'", "str"), ("'\\u00e9'", "str"), ("''", "str"),
    ('"say \\"hi\\""', "str"), ("'a\\\\b'", "str"), ("'名前'", "str"),
    ("true", "bool"), ("FALSE", "bool"), ("null", "any"), ("NULL", "any"),
    ("[]", "list"), ("[1, 2]", "list"), ("['a', 1, null]", "list"), ("[[1], [2, 3]]", "list"), ("[1, [2, [3]]]", "list"),
    ("{}", "map"), ("{a: 1}", "map"), ("{a: {b: 2}}", "map"), ("{a: [1, 2]}", "map"), ("{`a b`: 1}", "map"),
    ("{a: 1, b: 'x', c: null, d: [1], e: {f: true}}", "map"),
    # parameters
    ("$pint", "num"), ("$pstr", "str"), ("$list", "list"), ("$map", "map"), ("$pint + 1", "num"), ("$map.a", "any"),
    ("$list[0]", "any"), ("$list[0..1]", "list"), ("$props.a", "any"), ("[$pint, $pint]", "list"), ("{k: $pint}", "map"),
    # property access, map access, index and slice
    ("n.a", "any", {"n"}), ("n.a.b", "any", {"n"}), ("r.w", "any", {"r"}), ("m.a", "any", {"m"}),
    ("mp.a", "any", {"mp"}), ("mp['a']", "any", {"mp"}), ("mp[t]", "any", {"mp", "t"}), ("mp.b", "any", {"mp"}),
    ("l[0]", "num", {"l"}), ("l[-1]", "num", {"l"}), ("l[s]", "num", {"l", "s"}), ("l[0..1]", "list", {"l"}),
    ("l[..2]", "list", {"l"}), ("l[1..]", "list", {"l"}), ("l[-2..-1]", "list", {"l"}), ("l[0][0]", "any", {"l"}),
    ("[[1], [2]][0][0]", "any"), ("{a: [1, 2]}.a[0]", "any"), ("{a: {b: 2}}.a.b", "any"), ("[1, 2, 3][1]", "num"),
    ("[1, 2, 3][1..]", "list"), ("n['a']", "any", {"n"}), ("n[t]", "any", {"n", "t"}), ("r['w']", "any", {"r"}),
    ("(mp).a", "any", {"mp"}), ("(l)[0]", "num", {"l"}), ("(n).a", "any", {"n"}), ("n.a[0]", "any", {"n"}),
    ("n.a[0..1]", "any", {"n"}), ("properties(n).a", "any", {"n"}), ("head(l)", "num", {"l"}),
    ("head(nodes(p)).a", "any", {"p"}), ("last(nodes(p)).a", "any", {"p"}), ("nodes(p)[0].a", "any", {"p"}),
    ("relationships(p)[0].w", "any", {"p"}),
    # function calls
    ("id(n)", "any", {"n"}), ("labels(n)", "list", {"n"}), ("type(r)", "str", {"r"}), ("keys(n)", "list", {"n"}),
    ("keys(mp)", "list", {"mp"}), ("keys(r)", "list", {"r"}), ("properties(n)", "map", {"n"}),
    ("properties(r)", "map", {"r"}), ("properties(mp)", "map", {"mp"}), ("size(l)", "num", {"l"}),
    ("size(t)", "num", {"t"}), ("size([1, 2])", "num"), ("size('abc')", "num"), ("length(p)", "num", {"p"}),
    ("nodes(p)", "list", {"p"}), ("relationships(p)", "list", {"p"}), ("last(nodes(p))", "node", {"p"}),
    ("head(l)", "num", {"l"}), ("tail(l)", "list", {"l"}), ("last(l)", "num", {"l"}), ("range(1, 3)", "list"),
    ("range(1, 10, 2)", "list"), ("range(s, 10)", "list", {"s"}), ("reverse(l)", "list", {"l"}),
    ("reverse(t)", "str", {"t"}), ("toInteger(t)", "num", {"t"}), ("toInteger('1')", "num"), ("toFloat(s)", "num", {"s"}),
    ("toString(s)", "str", {"s"}), ("toBoolean('true')", "bool"), ("toUpper(t)", "str", {"t"}),
    ("toLower(t)", "str", {"t"}), ("trim(t)", "str", {"t"}), ("trim('  a ')", "str"), ("TRIM(t)", "str", {"t"}),
    ("ltrim(' a')", "str"), ("rtrim('a ')", "str"), ("replace(t, 's', 'x')", "str", {"t"}),
    ("split(t, 't')", "list", {"t"}), ("substring(t, 1)", "str", {"t"}), ("substring(t, 1, 2)", "str", {"t"}),
    ("left(t, 1)", "str", {"t"}), ("right(t, 1)", "str", {"t"}), ("abs(s)", "num", {"s"}), ("abs(-1)", "num"),
    ("ceil(1.5)", "num"), ("floor(1.5)", "num"), ("round(1.5)", "num"), ("sign(s)", "num", {"s"}),
    ("sqrt(s)", "num", {"s"}), ("rand()", "num"), ("e()", "num"), ("pi()", "num"), ("exp(1)", "num"),
    ("log(10)", "num"), ("log10(10)", "num"), ("sin(1)", "num"), ("cos(1)", "num"), ("atan2(1, 2)", "num"),
    ("coalesce(n.a, 1)", "any", {"n"}), ("coalesce(null, 1)", "any"), ("coalesce(mp.a, mp.b, 0)", "any", {"mp"}),
    ("startNode(r)", "node", {"r"}), ("endNode(r)", "node", {"r"}), ("exists(n.a)", "bool", {"n"}),
    ("exists(r.w)", "bool", {"r"}), ("exists(mp.a)", "bool", {"mp"}), ("isEmpty(l)", "bool", {"l"}),
    ("timestamp()", "num"), ("size(nodes(p))", "num", {"p"}), ("size(relationships(p))", "num", {"p"}),
    ("[x IN nodes(p) | x.a]", "list", {"p"}), ("head(collect(n.a))", "agg", {"n"}),
    ("toInteger(n.a)", "num", {"n"}), ("toString(n.a)", "str", {"n"}), ("size(keys(n))", "num", {"n"}),
    ("size(labels(n))", "num", {"n"}), ("elementId(n)", "any", {"n"}), ("nodes(p)[0]", "node", {"p"}),
    # aggregates
    ("count(*)", "agg"), ("count(n)", "agg", {"n"}), ("count(DISTINCT n)", "agg", {"n"}), ("count(n.a)", "agg", {"n"}),
    ("count(r)", "agg", {"r"}), ("sum(s)", "agg", {"s"}), ("sum(n.a)", "agg", {"n"}), ("avg(s)", "agg", {"s"}),
    ("min(s)", "agg", {"s"}), ("max(t)", "agg", {"t"}), ("collect(n)", "agg", {"n"}), ("collect(n.a)", "agg", {"n"}),
    ("collect(DISTINCT n.a)", "agg", {"n"}), ("collect(r)", "agg", {"r"}), ("collect(p)", "agg", {"p"}),
    ("size(collect(n))", "agg", {"n"}), ("count(*) + 1", "agg"), ("sum(s) * 2", "agg", {"s"}),
    ("collect(n.a)[0]", "agg", {"n"}), ("collect(n.a)[0..2]", "agg", {"n"}), ("count(DISTINCT n.a)", "agg", {"n"}),
    ("sum(DISTINCT s)", "agg", {"s"}), ("max(n.a) - min(n.a)", "agg", {"n"}), ("collect(mp)", "agg", {"mp"}),
    ("collect(l)", "agg", {"l"}), ("count(l)", "agg", {"l"}), ("collect({a: n.a})", "agg", {"n"}),
    # arithmetic
    ("s + 1", "num", {"s"}), ("s - 1", "num", {"s"}), ("s * 2", "num", {"s"}), ("s / 2", "num", {"s"}),
    ("s % 3", "num", {"s"}), ("s ^ 2", "num", {"s"}), ("-s", "num", {"s"}), ("+s", "num", {"s"}),
    ("1 + 2 * 3", "num"), ("(1 + 2) * 3", "num"), ("t + 'x'", "str", {"t"}), ("l + [4]", "list", {"l"}),
    ("l + 4", "list", {"l"}), ("[0] + l", "list", {"l"}), ("n.a + 1", "num", {"n"}), ("n.a * n.b", "num", {"n"}),
    ("2 ^ 3 ^ 2", "num"), ("- -1", "num"), ("-(s)", "num", {"s"}), ("s - -1", "num", {"s"}),
    ("s + s * s - s / s % s", "num", {"s"}), ("1 - 1 - 1", "num"), ("2 * 3 % 4", "num"), ("-s ^ 2", "num", {"s"}),
    ("1 + n.a + r.w", "num", {"n", "r"}), ("l[0] + l[1]", "num", {"l"}), ("size(l) * 2", "num", {"l"}),
    ("mp.a + 1", "num", {"mp"}), ("toInteger(s) + 1", "num", {"s"}), ("'a' + 1", "str"), ("1 + 'a'", "str"),
    ("[1] + [2]", "list"), ("t + t", "str", {"t"}), ("s + 0.5", "num", {"s"}), ("n.a - m.a", "num", {"n", "m"}),
    # comparison and boolean logic
    ("s = 5", "bool", {"s"}), ("s <> 5", "bool", {"s"}), ("s < 5", "bool", {"s"}), ("s <= 5", "bool", {"s"}),
    ("s > 1", "bool", {"s"}), ("s >= 1", "bool", {"s"}), ("1 < s < 10", "bool", {"s"}),
    ("1 <= s <= 5 <= 10", "bool", {"s"}), ("n.a = n.b", "bool", {"n"}), ("n = m", "bool", {"n", "m"}),
    ("n <> m", "bool", {"n", "m"}), ("r = r", "bool", {"r"}), ("p = p", "bool", {"p"}), ("l = [1, 2, 3]", "bool", {"l"}),
    ("mp = {a: 1}", "bool", {"mp"}), ("t = 'str'", "bool", {"t"}), ("NOT s = 5", "bool", {"s"}),
    ("NOT NOT true", "bool"), ("s = 5 AND t = 'str'", "bool", {"s", "t"}), ("s = 5 OR t = 'str'", "bool", {"s", "t"}),
    ("s = 5 XOR true", "bool", {"s"}), ("(s = 5) = true", "bool", {"s"}), ("s IN [1, 2, 3]", "bool", {"s"}),
    ("s IN l", "bool", {"s", "l"}), ("n.a IN $list", "bool", {"n"}), ("t STARTS WITH 's'", "bool", {"t"}),
    ("t ENDS WITH 'r'", "bool", {"t"}), ("t CONTAINS 't'", "bool", {"t"}), ("t =~ 's.*'", "bool", {"t"}),
    ("n.a IS NULL", "bool", {"n"}), ("n.a IS NOT NULL", "bool", {"n"}), ("n:L", "bool", {"n"}),
    ("n:L:M", "bool", {"n"}), ("NOT n:L", "bool", {"n"}), ("n.a = 1 AND n.b = 2 OR n.c = 3", "bool", {"n"}),
    ("NOT (n.a = 1 OR n.b = 2)", "bool", {"n"}), ("n.a = 1 AND NOT n.b = 2", "bool", {"n"}),
    ("null = null", "bool"), ("null IS NULL", "bool"), ("1 IN []", "bool"), ("[1] = [1]", "bool"),
    ("n.a STARTS WITH 'a' AND n.b ENDS WITH 'b'", "bool", {"n"}), ("n.name CONTAINS $pstr", "bool", {"n"}),
    ("n.a IN [1, 2] AND m.a IN [3]", "bool", {"n", "m"}), ("s IS NOT NULL AND s > 1", "bool", {"s"}),
    ("mp.a IS NULL", "bool", {"mp"}), ("(n)-->()", "bool", {"n"}), ("(n)-[:T]->(m)", "bool", {"n", "m"}),
    ("NOT (n)-->()", "bool", {"n"}), ("(n)<--(m)", "bool", {"n", "m"}), ("(n)--(m)", "bool", {"n", "m"}),
    ("(n)-[:T*1..2]->(m)", "bool", {"n", "m"}), ("(n)-[:T]->(:L {a: 1})", "bool", {"n"}),
    ("(n)-[:T]->(m)", "bool", {"n", "m"}), ("(n)-->()-->()", "bool", {"n"}), ("s = 5 AND (n)-->()", "bool", {"n", "s"}),
    ("exists((n)-->())", "bool", {"n"}),
    # CASE
    ("CASE s WHEN 5 THEN 'a' ELSE 'b' END", "str", {"s"}), ("CASE s WHEN 5 THEN 'a' END", "str", {"s"}),
    ("CASE s WHEN 1 THEN 'x' WHEN 5 THEN 'y' ELSE 'z' END", "str", {"s"}),
    ("CASE WHEN s > 1 THEN 'a' WHEN s < 0 THEN 'b' ELSE 'c' END", "str", {"s"}),
    ("CASE n.a WHEN 1 THEN n.b ELSE n.c END", "any", {"n"}), ("CASE WHEN n:L THEN 1 ELSE 0 END", "num", {"n"}),
    ("CASE WHEN s > 1 THEN CASE WHEN s > 4 THEN 'big' ELSE 'mid' END ELSE 'small' END", "str", {"s"}),
    ("CASE CASE WHEN true THEN 1 END WHEN 1 THEN 'x' END", "str"), ("CASE WHEN s > 1 THEN null END", "any", {"s"}),
    ("CASE WHEN n.a IS NULL THEN 0 ELSE n.a END", "any", {"n"}), ("CASE t WHEN 'str' THEN true ELSE false END", "bool", {"t"}),
    ("CASE WHEN s > 1 THEN [1] ELSE [] END", "list", {"s"}), ("CASE WHEN s > 1 THEN {a: 1} ELSE {} END", "map", {"s"}),
    ("CASE WHEN s > 1 THEN n ELSE m END", "node", {"n", "m", "s"}), ("CASE WHEN s > 1 THEN n END.a", "any", {"n", "s"}),
    ("CASE s WHEN 1 THEN 1 END + 1", "num", {"s"}), ("CASE WHEN true THEN count(*) END", "agg"),
    # list comprehension, pattern comprehension
    ("[x IN l WHERE x > 1]", "list", {"l"}), ("[x IN l | x * 2]", "list", {"l"}), ("[x IN l WHERE x > 1 | x * 2]", "list", {"l"}),
    ("[x IN range(1, 3) | x]", "list"), ("[x IN nodes(p) WHERE x:L | id(x)]", "list", {"p"}),
    ("[x IN [1, 2] | [y IN [3, 4] | x + y]]", "list"), ("[x IN l | s]", "list", {"l", "s"}),
    ("[x IN l | x + s]", "list", {"l", "s"}), ("[x IN l WHERE x > s]", "list", {"l", "s"}),
    ("[x IN relationships(p) | x.w]", "list", {"p"}), ("[x IN l | mp.a]", "list", {"l", "mp"}),
    ("[x IN keys(mp) | mp[x]]", "list", {"mp"}), ("[x IN [] | x]", "list"), ("[x IN l | CASE WHEN x > 1 THEN x END]", "list", {"l"}),
    ("[x IN l WHERE x IN [1, 2] | toString(x)]", "list", {"l"}), ("size([x IN l WHERE x > 1])", "num", {"l"}),
    ("[(n)-->(k) | k.a]", "list", {"n"}), ("[(n)-[:T]->(k) WHERE k.a > 1 | k.a]", "list", {"n"}),
    ("[q = (n)-->(k) | length(q)]", "list", {"n"}), ("[(n)-[x:T]->() | x.w]", "list", {"n"}),
    ("[(n)-->() | 1]", "list", {"n"}), ("size([(n)-->() | 1])", "num", {"n"}), ("[(n)<-[:T]-(k) | id(k)]", "list", {"n"}),
    ("[(n)-[:T*1..2]->(k) | k.a]", "list", {"n"}), ("[(n)--(k) WHERE k:L | k]", "list", {"n"}),
    ("[(n)-->(k)-->(j) | j.a]", "list", {"n"}), ("[(n)-[x]->(k) | type(x)]", "list", {"n"}),
    ("[(n)-->(k) | {a: k.a, i: id(k)}]", "list", {"n"}), ("[(n)-->(k) | [(k)-->(j) | j.a]]", "list", {"n"}),
    ("[(n)-->(k) | k]", "list", {"n"}), ("[(n)-[x:T]->(k) | x]", "list", {"n"}),
    # EXISTS subquery, quantifiers, reduce, map projection
    ("EXISTS { (n)-->() }", "bool", {"n"}), ("EXISTS { MATCH (n)-->(k) WHERE k.a > 1 }", "bool", {"n"}),
    ("EXISTS { MATCH (n)-[:T]->(k) RETURN k }", "bool", {"n"}), ("NOT EXISTS { (n)-->() }", "bool", {"n"}),
    ("EXISTS { (n)-->() } AND s = 5", "bool", {"n", "s"}), ("EXISTS { MATCH (n)-->(k) WHERE k.a = n.a }", "bool", {"n"}),
    ("EXISTS { (n)-[:T*1..2]->(k) }", "bool", {"n"}), ("EXISTS { (n)-->(:L {a: 1}) }", "bool", {"n"}),
    ("EXISTS { (n)-[r2:T]->() WHERE r2.w > 1 }", "bool", {"n"}), ("EXISTS { (n)-->(), (n)<--() }", "bool", {"n"}),
    ("ALL(x IN l WHERE x > 0)", "bool", {"l"}), ("ANY(x IN l WHERE x > 2)", "bool", {"l"}),
    ("NONE(x IN l WHERE x > 5)", "bool", {"l"}), ("SINGLE(x IN l WHERE x = 1)", "bool", {"l"}),
    ("all(x IN nodes(p) WHERE x.a > 0)", "bool", {"p"}), ("any(x IN relationships(p) WHERE x.w > 0)", "bool", {"p"}),
    ("ANY(x IN labels(n) WHERE x = 'L')", "bool", {"n"}), ("all(x IN [] WHERE false)", "bool"),
    ("ALL(x IN l WHERE x > s)", "bool", {"l", "s"}), ("ANY(x IN keys(mp) WHERE mp[x] > 0)", "bool", {"mp"}),
    ("none(x IN [(n)-->(k) | k.a] WHERE x IS NULL)", "bool", {"n"}),
    ("reduce(acc = 0, x IN l | acc + x)", "num", {"l"}), ("reduce(acc = '', x IN l | acc + toString(x))", "str", {"l"}),
    ("reduce(acc = 0, x IN nodes(p) | acc + x.a)", "num", {"p"}), ("reduce(acc = [], x IN l | acc + [x * 2])", "list", {"l"}),
    ("reduce(acc = s, x IN l | acc + x)", "num", {"l", "s"}), ("reduce(acc = 0, x IN relationships(p) | acc + x.w)", "num", {"p"}),
    ("n {.a, .b}", "map", {"n"}), ("n {.*}", "map", {"n"}), ("n {.a, b: 1}", "map", {"n"}), ("n {.a, s}", "map", {"n", "s"}),
    ("mp {.a}", "map", {"mp"}), ("n {a: n.b, c: [x IN l | x]}", "map", {"n", "l"}), ("m {.*, extra: 1}", "map", {"m"}),
    ("n {}", "map", {"n"}), ("r {.w}", "map", {"r"}), ("n {.a, .b, c: s, t}", "map", {"n", "s", "t"}),
    ("n {.*}.a", "any", {"n"}), ("n {.a}.a", "any", {"n"}),
]

# expressions beyond openCypher 9 that the vendored grammar derives (GQL-style); kept apart
_E_EXT = [
    ("1_000", "num"), ("0x1_F", "num"), ("1.5f", "num"), ("1d", "num"), ("NaN", "num"), ("Infinity", "num"),
    ("-Infinity", "num"), ("'it''s'", "str"), ("CASE s WHEN 1, 2 THEN 'x' END", "str", {"s"}), ("l[..]", "list", {"l"}),
    ("0o1_7", "num"), ("INF", "num"),
]


def _norm(e):
    return (e[0], e[1], e[2] if len(e) > 2 else set())


_BARE = [("n", "node", {"n"}), ("m", "node", {"m"}), ("r", "rel", {"r"}), ("p", "path", {"p"}), ("l", "list", {"l"}),
         ("mp", "map", {"mp"}), ("s", "num", {"s"}), ("t", "str", {"t"})]
#: a pattern used as a predicate: openCypher allows it in a WHERE and raises a SyntaxError in a RETURN or WITH (TCK Pattern1)
_PATTERN_PRED = re.compile(r"^(NOT )?\(n\)[-<]|^s = 5 AND \(n\)|^exists\(\(")
#: maps whose values are all scalars or lists of scalars: a node's property map can hold exactly these
FLAT_MAPS = {"{}", "{a: 1}", "{a: [1, 2]}", "{`a b`: 1}", "$map", "$props", "properties(n)", "properties(r)", "properties(mp)",
             "mp", "n {.a, .b}", "n {.*}", "n {.a, b: 1}", "n {.a, s}", "mp {.a}", "n {}", "r {.w}", "m {.*, extra: 1}",
             "n {.a, .b, c: s, t}", "n {a: n.b, c: [x IN l | x]}", "{k: $pint}"}


_NESTED_LISTS = {"[[1], [2, 3]]", "[1, [2, [3]]]", "[[1], [2]][0][0]"}


def _tag(e):
    text, typ, needs = e
    if text in _NESTED_LISTS and typ == "list":
        typ = "nlist"
    if typ == "bool" and re.match(r"^\w+ IN ", text):
        text = "(" + text + ")"  # `[s IN l, 1]` is not a list of two items
    if typ == "bool" and _PATTERN_PRED.search(text):
        typ = "pbool"
    return (text, typ, needs)


EXPRS = [_tag(_norm(e)) for e in _E] + _BARE
#: values for SKIP and LIMIT: an integer with no variable in it
CONST_INTS = ["1", "0", "2", "0x1F", "$pint", "$pint + 1", "1 + 1", "2 * 3", "10 / 2", "7 % 4", "(1)", "-0", "toInteger($pint)",
              "toInteger(2.5)", "abs(-1)", "size([1, 2])", "range(1, 3)[0]", "head([1, 2])", "1 + 2 * 3", "$pint * 2"]
EXPRS_EXT = [_norm(e) for e in _E_EXT]

# positions: (template, accepted expression types)
_ANY = {"num", "str", "bool", "list", "map", "node", "any", "rel", "path"}
_SCALAR = {"num", "str", "bool", "any"}
_POS: List[Tuple[str, set]] = [
    ("RETURN {E} AS x", _ANY),
    ("RETURN {E}", _ANY),
    ("RETURN 1 AS one, {E} AS x", _ANY),
    ("RETURN {E} AS x ORDER BY x", _SCALAR | {"list"}),
    ("RETURN DISTINCT {E} AS x", _ANY),
    ("WITH {E} AS x RETURN x", _ANY),
    ("WITH {E} AS x RETURN x.a", {"map", "node"}),
    ("WITH {E} AS x WHERE x IS NOT NULL RETURN x", _ANY),
    ("WITH {E} AS x ORDER BY x LIMIT 5 RETURN x", _SCALAR),
    ("WITH {E} AS x ORDER BY x DESC SKIP 1 RETURN x", _SCALAR),
    ("WITH DISTINCT {E} AS x RETURN x", _ANY),
    ("RETURN count(DISTINCT {E}) AS c", _ANY),
    ("RETURN collect({E}) AS c", _ANY),
    ("RETURN coalesce({E}, 0) AS x", _SCALAR),
    ("RETURN [{E}, 1] AS x", _ANY),
    ("RETURN {{k: {E}}} AS x", _ANY),
    ("RETURN ({E}) IS NULL AS x", _ANY),
    ("RETURN toString({E}) AS x", _SCALAR),
    ("RETURN size({E}) AS x", {"list", "str"}),
    ("RETURN ({E})[0] AS x", {"list"}),
    ("RETURN ({E})[0..1] AS x", {"list"}),
    ("RETURN ({E}).a AS x", {"map", "node"}),
    ("RETURN head({E}) AS x", {"list"}),
    ("RETURN CASE {E} WHEN 1 THEN 'a' ELSE 'b' END AS x", _SCALAR),
    ("RETURN CASE WHEN {E} THEN 'a' ELSE 'b' END AS x", {"bool"}),
    ("RETURN [y IN {E} | y] AS x", {"list"}),
    ("RETURN [y IN [1, 2] | y + {E}] AS x", {"num"}),
    ("RETURN [y IN [1, 2] WHERE {E}] AS x", {"bool"}),
    ("RETURN reduce(a = 0, y IN {E} | a + 1) AS x", {"list"}),
    ("RETURN ALL(y IN {E} WHERE y IS NOT NULL) AS x", {"list"}),
    ("WITH {E} AS x UNWIND x AS y RETURN y", {"list"}),
    ("UNWIND {E} AS x RETURN x", {"list"}),
    ("UNWIND {E} AS x RETURN x ORDER BY x", {"list"}),
    ("UNWIND {E} AS x WITH x WHERE x IS NOT NULL RETURN x", {"list"}),
    ("MATCH (c:L) WHERE {E} RETURN c", {"bool"}),
    ("MATCH (c:L) WHERE {E} RETURN c ORDER BY c.a LIMIT 1", {"bool"}),
    ("MATCH (c:L) WHERE c.a = 1 AND {E} RETURN c", {"bool"}),
    ("MATCH (c:L) WHERE c.a = 1 OR NOT {E} RETURN c", {"bool"}),
    ("MATCH (c:L {{k: {E}}}) RETURN c", _SCALAR),
    ("MATCH (c:L {{k: {E}, j: 1}}) RETURN c", _SCALAR | {"list"}),
    ("MATCH (c)-[q:T {{w: {E}}}]->(d) RETURN q", _SCALAR | {"list"}),
    ("MATCH (c:L) WITH c, {E} AS x WHERE x IS NOT NULL RETURN c, x", _ANY),
    ("MATCH (c:L) RETURN c SKIP {E}", {"num"}),
    ("MATCH (c:L) RETURN c LIMIT {E}", {"num"}),
    ("MATCH (c:L) RETURN c SKIP {E} LIMIT {E}", {"num"}),
    ("MATCH (c:L) WITH c SKIP {E} LIMIT 1 RETURN c", {"num"}),
    ("CREATE (c:L {{k: {E}}}) RETURN c", _SCALAR | {"list"}),
    ("CREATE (c:L {{k: {E}, j: {E}}})", _SCALAR | {"list"}),
    ("CREATE (c:L)-[:T {{w: {E}}}]->(d:L)", _SCALAR | {"list"}),
    ("CREATE (c:L) SET c.k = {E}", _SCALAR | {"list"}),
    ("CREATE (c:L) SET c += {{k: {E}}}", _SCALAR | {"list"}),
    ("MERGE (c:L {{k: {E}}})", _SCALAR),
    ("MERGE (c:L {{k: 1}}) ON CREATE SET c.v = {E}", _SCALAR | {"list"}),
    ("MERGE (c:L {{k: 1}}) ON MATCH SET c.v = {E}", _SCALAR | {"list"}),
    ("MERGE (c:L {{k: 1}}) ON CREATE SET c += {{v: {E}}}", _SCALAR | {"list"}),
    ("MATCH (c:L) SET c.v = {E}", _SCALAR | {"list"}),
    ("MATCH (c:L) SET c.v = {E}, c.w = {E}", _SCALAR | {"list"}),
    ("MATCH (c:L) SET c += {{v: {E}}}", _SCALAR | {"list"}),
    ("MATCH (c:L) SET c = {{v: {E}}}", _SCALAR | {"list"}),
    ("MATCH (c:L) SET c += {E}", {"pmap"}),
    ("MATCH (c:L) SET c = {E}", {"pmap"}),
    ("MATCH (c)-[q:T]->(d) SET q.v = {E}", _SCALAR | {"list"}),
    ("MATCH (c)-[q:T]->(d) SET q += {{v: {E}}}", _SCALAR | {"list"}),
    ("MATCH (c)-[q:T]->(d) SET q += {E}", {"pmap"}),
    ("MATCH (c:L) DELETE {E}", {"node"}),
    ("MATCH (c:L) DETACH DELETE {E}", {"node"}),
    ("MATCH (c:L) WHERE {E} DETACH DELETE c", {"bool"}),
    ("MATCH (c:L) SET c.v = 1 RETURN {E} AS x", _ANY),
    ("MATCH (c:L) WITH c ORDER BY {E} RETURN c", _SCALAR),
    ("MATCH (c:L) WITH c ORDER BY {E} DESC LIMIT 1 RETURN c", _SCALAR),
    ("MATCH (c:L) RETURN c ORDER BY {E}", _SCALAR),
    ("MATCH (c:L) RETURN c ORDER BY {E} DESC, c.a ASC", _SCALAR),
    ("MATCH (c:L) RETURN c.a, {E} AS x", _ANY),
    ("RETURN 1 AS a UNION RETURN {E} AS a", _ANY),
    ("RETURN {E} AS a UNION ALL RETURN 1 AS a", _ANY),
    ("CALL db.labels() YIELD label RETURN label, {E} AS x", _ANY),
    ("CALL db.labels() YIELD label WHERE {E} RETURN label", {"bool"}),
    ("RETURN [x IN [1, 2, 3] WHERE x > 1 | {E}] AS v", _ANY),
    ("RETURN ({E}) = ({E}) AS v", _SCALAR),
    ("RETURN ({E}) IN [1, 2] AS v", _SCALAR),
    ("RETURN [{E}] = [{E}] AS v", _SCALAR),
    ("RETURN {E} AS `order`, {E} AS `a b`", _ANY),
]


_EXT_TEXTS = {e[0] for e in EXPRS_EXT}
_NUMS_STRS = {"num", "str", "bool"}


def _fill(prelude: str, tmpl: str, expr: str) -> str:
    """``tmpl`` with every ``{E}`` hole holding ``expr``, after ``prelude`` when there is one."""
    body = tmpl.replace("{E}", "\x00").replace("{{", "{").replace("}}", "}").replace("\x00", expr)
    return f"{prelude} {body}" if prelude else body


def _expr_queries(include_ext: bool = False) -> Iterator[Q]:
    exprs = EXPRS + (EXPRS_EXT if include_ext else [])
    for pname, prelude in PRELUDES.items():
        scope = _P_SCOPE[pname]
        for tmpl, types in _POS:
            if "SKIP {E}" in tmpl or "LIMIT {E}" in tmpl:
                for c in CONST_INTS:
                    yield _mk(_fill(prelude, tmpl, c), "expr")
                continue
            union = "UNION" in tmpl
            agg_arg = "count(DISTINCT {E})" in tmpl or "collect({E})" in tmpl
            for text, typ, needs in exprs:
                if typ == "agg":
                    if not _agg_allowed(tmpl):
                        continue
                elif typ == "pbool":
                    if not ("WHERE {E}" in tmpl or "AND {E}" in tmpl or "NOT {E}" in tmpl):
                        continue
                elif typ == "nlist":
                    if "list" not in types or any(w in tmpl for w in ("SET ", "CREATE", "MERGE")):
                        continue
                elif typ == "any":
                    if not (types & _NUMS_STRS):
                        continue
                elif typ not in types and not (types == {"pmap"} and typ == "map"):
                    continue
                if types == {"pmap"} and text not in FLAT_MAPS:
                    continue
                if not needs <= scope or (union and needs):
                    continue
                if agg_arg and ("rand()" in text or "timestamp()" in text):
                    continue
                if text.lower() == "null" and "MERGE" in tmpl:
                    continue  # MERGE on a null property is a runtime error in every openCypher implementation
                yield _mk(_fill(prelude, tmpl, text), "expr", ext=text in _EXT_TEXTS)


def _agg_allowed(tmpl: str) -> bool:
    """An aggregate sits in a RETURN or WITH item that is the whole item, not inside WHERE, SET, CREATE and the like."""
    return tmpl.startswith(("RETURN {E}", "RETURN 1 AS one", "WITH {E} AS x RETURN x", "MATCH (c:L) RETURN c.a, {E}"))


# --------------------------------------------------------------------------------------------------------------------
# tier 3: clause sequences carrying every kind of variable forward

Scope = Dict[str, str]  # variable -> kind: node rel path rels list nodes map scalar

_FRESH = {"node": ["n", "m", "k", "j"], "rel": ["r", "q", "e"], "path": ["p", "pp"], "rels": ["rs", "rs2"],
          "list": ["l", "l2"], "nodes": ["ns"], "map": ["mp", "mp2"], "scalar": ["x", "s", "y"]}


def _fresh(scope: Scope, kind: str, count: int = 1) -> Optional[List[str]]:
    out = [v for v in _FRESH[kind] if v not in scope][:count]
    return out if len(out) == count else None


def _kill(scope: Scope, *names: str) -> Scope:
    """The scope after a DELETE: the name stays declared (it cannot be declared again) but nothing may read it."""
    return {a: ("dead" if a in names else b) for a, b in scope.items()}


def _of(scope: Scope, *kinds: str) -> List[str]:
    return [v for v, k in scope.items() if k in kinds]


@dataclass(frozen=True)
class Step:
    text: str
    scope: Tuple[Tuple[str, str], ...]
    updating: bool = False


def _sc(scope: Scope) -> Tuple[Tuple[str, str], ...]:
    return tuple(sorted(scope.items()))


def _dup_projection(text: str) -> bool:
    """A WITH that projects one name twice (``WITH c, count(*) AS c``) is not valid, so the enumeration skips it."""
    if not text.startswith("WITH ") or text.startswith("WITH *"):
        return False
    body = text[5:]
    if body.startswith("DISTINCT "):
        body = body[9:]
    for stop in (" ORDER BY ", " SKIP ", " LIMIT ", " WHERE "):
        body = body.split(stop)[0]
    items, depth, cur = [], 0, ""
    for ch in body:
        depth += ch in "([{"
        depth -= ch in ")]}"
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
    items.append(cur.strip())
    names = [i.rsplit(" AS ", 1)[1] if " AS " in i else i for i in items]
    return len(names) != len(set(names))


def _variants(scope: Scope, updating_before: bool) -> Iterator[Step]:
    for st in _variants_raw(scope, updating_before):
        if not _dup_projection(st.text):
            yield st


def _variants_raw(scope: Scope, updating_before: bool) -> Iterator[Step]:
    """Every clause (but RETURN) that can follow a scope, with the scope after it.

    ``updating_before``: the previous clause wrote, so a MATCH needs a WITH between."""
    nodes = _of(scope, "node")
    rels = _of(scope, "rel")
    paths = _of(scope, "path")
    rlists = _of(scope, "rels")
    lists = _of(scope, "list", "nodes")
    maps = _of(scope, "map")
    scalars = _of(scope, "scalar")

    def add(**new: str) -> Scope:
        s = dict(scope)
        s.update(new)
        return s

    # --- reading clauses
    reads: List[Tuple[str, Scope]] = []
    fn = _fresh(scope, "node", 2)
    if fn:
        a, b = fn
        fr = _fresh(scope, "rel")
        fp = _fresh(scope, "path")
        frs = _fresh(scope, "rels")
        pats = [(f"({a})", add(**{a: "node"})), (f"({a}:L)", add(**{a: "node"})),
                (f"({a}:L {{a: 1}})", add(**{a: "node"})), (f"({a}), ({b})", add(**{a: "node", b: "node"}))]
        if fr:
            r = fr[0]
            pats += [
                (f"({a})-[{r}]->({b})", add(**{a: "node", r: "rel", b: "node"})),
                (f"({a})-[{r}:T]->({b})", add(**{a: "node", r: "rel", b: "node"})),
                (f"({a})<-[{r}:T]-({b})", add(**{a: "node", r: "rel", b: "node"})),
                (f"({a})-[{r}:T]-({b})", add(**{a: "node", r: "rel", b: "node"})),
                (f"({a})-[{r}:T|U]->({b})", add(**{a: "node", r: "rel", b: "node"})),
                (f"({a})-[{r}:T {{w: 1}}]->({b})", add(**{a: "node", r: "rel", b: "node"})),
                (f"({a})-[{r}:T]->({a})", add(**{a: "node", r: "rel"})),
            ]
        pats += [(f"({a})-->({b})", add(**{a: "node", b: "node"})), (f"({a})--({b})", add(**{a: "node", b: "node"}))]
        if fp and fr:
            p, r = fp[0], fr[0]
            pats += [
                (f"{p} = ({a})-[{r}]->({b})", add(**{a: "node", r: "rel", b: "node", p: "path"})),
                (f"{p} = ({a})-->({b})", add(**{a: "node", b: "node", p: "path"})),
            ]
        if fp:
            p = fp[0]
            pats += [
                (f"{p} = ({a})-[:T*1..3]->({b})", add(**{a: "node", b: "node", p: "path"})),
                (f"{p} = ({a})-[*]->({b})", add(**{a: "node", b: "node", p: "path"})),
                (f"{p} = ({a})-[:T*2]->({b})", add(**{a: "node", b: "node", p: "path"})),
                (f"{p} = shortestPath(({a})-[*..4]->({b}))", add(**{a: "node", b: "node", p: "path"})),
                (f"{p} = allShortestPaths(({a})-[:T*]->({b}))", add(**{a: "node", b: "node", p: "path"})),
            ]
        if frs:
            rs = frs[0]
            pats += [
                (f"({a})-[{rs}:T*1..2]->({b})", add(**{a: "node", b: "node", rs: "rels"})),
                (f"({a})-[{rs}*]->({b})", add(**{a: "node", b: "node", rs: "rels"})),
                (f"({a})-[{rs}:T*..2]->({b})", add(**{a: "node", b: "node", rs: "rels"})),
            ]
            if fp:
                pats.append((f"{fp[0]} = ({a})-[{rs}:T*1..2]->({b})",
                             add(**{a: "node", b: "node", rs: "rels", fp[0]: "path"})))
        reads += pats
    # anchored on a node already in scope
    for x in nodes:
        f2 = _fresh(scope, "node")
        fr = _fresh(scope, "rel")
        fp = _fresh(scope, "path")
        frs = _fresh(scope, "rels")
        if f2:
            b = f2[0]
            reads += [(f"({x})-->({b})", add(**{b: "node"})), (f"({x})<--({b})", add(**{b: "node"})),
                      (f"({x})--({b})", add(**{b: "node"})), (f"({x})-[:T]->({b}:L)", add(**{b: "node"}))]
            if fr:
                r = fr[0]
                reads += [(f"({x})-[{r}:T]->({b})", add(**{b: "node", r: "rel"})),
                          (f"({x})<-[{r}]-({b})", add(**{b: "node", r: "rel"}))]
            if fp:
                reads.append((f"{fp[0]} = ({x})-[:T*1..2]->({b})", add(**{b: "node", fp[0]: "path"})))
                reads.append((f"{fp[0]} = ({x})-->({b})", add(**{b: "node", fp[0]: "path"})))
            if frs:
                reads.append((f"({x})-[{frs[0]}:T*1..2]->({b})", add(**{b: "node", frs[0]: "rels"})))
        reads.append((f"({x}:L)", dict(scope)))
        reads.append((f"({x} {{a: 1}})", dict(scope)))
        for y in nodes:
            if y != x:
                reads.append((f"({x})-[:T]->({y})", dict(scope)))
                reads.append((f"({x})-->({y})", dict(scope)))
                if fr:
                    reads.append((f"({x})-[{fr[0]}:T]->({y})", add(**{fr[0]: "rel"})))
                if fp:
                    reads.append((f"{fp[0]} = ({x})-[:T*1..2]->({y})", add(**{fp[0]: "path"})))
        # a bound relationship between bound or fresh nodes
    for rv in rels:
        f2 = _fresh(scope, "node", 2)
        if f2:
            a, b = f2
            reads.append((f"({a})-[{rv}]->({b})", add(**{a: "node", b: "node"})))
            reads.append((f"({a})-[{rv}:T]-({b})", add(**{a: "node", b: "node"})))
        for x in nodes[:2]:
            for y in nodes[:2]:
                reads.append((f"({x})-[{rv}]->({y})", dict(scope)))
    if not updating_before:
        for kw in ("MATCH", "OPTIONAL MATCH"):
            for pat, ns in reads:
                yield Step(f"{kw} {pat}", _sc(ns))
                refs = _of(ns, "node")
                if refs:
                    yield Step(f"{kw} {pat} WHERE {refs[0]}.a > 1", _sc(ns))
                    yield Step(f"{kw} {pat} WHERE {refs[0]}.a IS NOT NULL AND {refs[0]}:L", _sc(ns))
    # --- UNWIND
    fs = _fresh(scope, "scalar")
    if fs:
        x = fs[0]
        for src in ("[1, 2, 3]", "range(1, 3)", "$list", "[]", "[null, 1]", "['a', 'b']", "range(0, 2)"):
            yield Step(f"UNWIND {src} AS {x}", _sc(add(**{x: "scalar"})))
        for src in ("[{a: 1}, {a: 2}]", "$rows"):
            yield Step(f"UNWIND {src} AS {x}", _sc(add(**{x: "map"})))
        yield Step(f"UNWIND [[1, 2], [3]] AS {x}", _sc(add(**{x: "list"})))
        for lv in lists:
            yield Step(f"UNWIND {lv} AS {x}", _sc(add(**{x: "node" if scope[lv] == "nodes" else "scalar"})))
        for pv in paths:
            yield Step(f"UNWIND nodes({pv}) AS {x}", _sc(add(**{x: "node"})))
            yield Step(f"UNWIND relationships({pv}) AS {x}", _sc(add(**{x: "rel"})))
        for rv in rlists:
            yield Step(f"UNWIND {rv} AS {x}", _sc(add(**{x: "rel"})))
        for mv in maps:
            yield Step(f"UNWIND keys({mv}) AS {x}", _sc(add(**{x: "scalar"})))
        for nv in nodes:
            yield Step(f"UNWIND labels({nv}) AS {x}", _sc(add(**{x: "scalar"})))
            yield Step(f"UNWIND keys({nv}) AS {x}", _sc(add(**{x: "scalar"})))
    # --- WITH
    allv = sorted(v for v, k in scope.items() if k != "dead")
    if allv:
        yield Step("WITH *", _sc(scope))
        yield Step("WITH " + ", ".join(allv), _sc(scope))
        yield Step("WITH *, 1 AS one", _sc(add(one="scalar")))
        yield Step("WITH " + ", ".join(allv) + ", 1 AS one", _sc(add(one="scalar")))
        yield Step("WITH *, count(*) AS c", _sc(add(c="scalar")))
    for v in allv:
        k = scope[v]
        one = {v: k}
        yield Step(f"WITH {v}", _sc(one))
        yield Step(f"WITH DISTINCT {v}", _sc(one))
        yield Step(f"WITH {v} AS w", _sc({"w": k}))
        yield Step(f"WITH {v} AS {v}", _sc(one))
        yield Step(f"WITH {v}, count(*) AS c", _sc({v: k, "c": "scalar"}))
        yield Step(f"WITH collect({v}) AS cs", _sc({"cs": {"node": "nodes", "rel": "rels", "scalar": "list"}.get(k, "coll")}))
        yield Step(f"WITH {v} LIMIT 1", _sc(one))
        yield Step(f"WITH {v} SKIP 1", _sc(one))
        yield Step(f"WITH {v} SKIP 1 LIMIT 2", _sc(one))
        if k in ("node", "rel"):
            yield Step(f"WITH {v} WHERE {v}.a > 1", _sc(one))
            yield Step(f"WITH {v} ORDER BY {v}.a", _sc(one))
            yield Step(f"WITH {v} ORDER BY {v}.a DESC LIMIT 1", _sc(one))
            yield Step(f"WITH {v} ORDER BY {v}.a SKIP 1 LIMIT 2 WHERE {v}.b = 1", _sc(one))
            yield Step(f"WITH DISTINCT {v} ORDER BY {v}.a", _sc(one))
            yield Step(f"WITH {v}.a AS a", _sc({"a": "scalar"}))
            yield Step(f"WITH {v}, {v}.a AS a", _sc({v: k, "a": "scalar"}))
            yield Step(f"WITH {v}, {v}.a AS a ORDER BY a", _sc({v: k, "a": "scalar"}))
            yield Step(f"WITH {v}.a AS a, count(*) AS c", _sc({"a": "scalar", "c": "scalar"}))
            yield Step(f"WITH {v}, properties({v}) AS pr", _sc({v: k, "pr": "map"}))
        if k in ("scalar",):
            yield Step(f"WITH {v} WHERE {v} > 1", _sc(one))
            yield Step(f"WITH {v} ORDER BY {v}", _sc(one))
            yield Step(f"WITH {v} + 1 AS {v}2", _sc({f"{v}2": "scalar"}))
        if k == "path":
            yield Step(f"WITH {v}, length({v}) AS len", _sc({v: k, "len": "scalar"}))
            yield Step(f"WITH nodes({v}) AS ns", _sc({"ns": "nodes"}))
            yield Step(f"WITH relationships({v}) AS rs", _sc({"rs": "rels"}))
        if k in ("list", "nodes", "rels"):
            yield Step(f"WITH {v}, size({v}) AS sz", _sc({v: k, "sz": "scalar"}))
            yield Step(f"WITH {v}[0] AS first", _sc({"first": "node" if k == "nodes" else ("rel" if k == "rels" else "scalar")}))
        if k == "map":
            yield Step(f"WITH {v}, {v}.a AS a", _sc({v: k, "a": "scalar"}))
    yield Step("WITH 1 AS x", _sc({"x": "scalar"}))
    yield Step("WITH [1, 2, 3] AS l", _sc({"l": "list"}))
    yield Step("WITH {a: 1, b: 'x'} AS mp", _sc({"mp": "map"}))
    yield Step("WITH count(*) AS c", _sc({"c": "scalar"}))
    # WITH after a node-producing MATCH sequences: aggregation carrying two kinds
    if len(nodes) >= 2:
        a, b = nodes[:2]
        yield Step(f"WITH {a}, collect({b}) AS cs", _sc({a: "node", "cs": "nodes"}))
        yield Step(f"WITH {a} AS {b}", _sc({b: "node"}))
    # --- CREATE
    fn = _fresh(scope, "node", 2)
    if fn:
        a, b = fn
        fr = _fresh(scope, "rel")
        fp = _fresh(scope, "path")
        creates = [(f"({a})", add(**{a: "node"})), (f"({a}:L)", add(**{a: "node"})),
                   (f"({a}:L {{a: 1}})", add(**{a: "node"})), (f"({a}:L:M {{a: 1, b: 'x'}})", add(**{a: "node"})),
                   (f"({a} {{a: 1}})", add(**{a: "node"})), (f"({a}:L $props)", add(**{a: "node"})),
                   (f"({a}:L)-[:T]->({b}:M)", add(**{a: "node", b: "node"})),
                   (f"({a}:L)<-[:T]-({b}:M)", add(**{a: "node", b: "node"})),
                   (f"({a}:L), ({b}:M)", add(**{a: "node", b: "node"})),
                   (f"({a}:L)-[:T {{w: 1}}]->({b}:M)-[:U]->(:N)", add(**{a: "node", b: "node"}))]
        if fr:
            creates.append((f"({a}:L)-[{fr[0]}:T {{w: 1}}]->({b}:M)", add(**{a: "node", b: "node", fr[0]: "rel"})))
        if fp:
            creates.append((f"{fp[0]} = ({a}:L)-[:T]->({b}:M)", add(**{a: "node", b: "node", fp[0]: "path"})))
        for pat, ns in creates:
            yield Step(f"CREATE {pat}", _sc(ns), updating=True)
        for x in nodes:
            yield Step(f"CREATE ({x})-[:T]->(:M)", _sc(scope), updating=True)
            yield Step(f"CREATE (:M)-[:T]->({x})", _sc(scope), updating=True)
            yield Step(f"CREATE ({x})-[:T {{w: 1}}]->({a}:M)", _sc(add(**{a: "node"})), updating=True)
            yield Step(f"CREATE ({x})-[:T {{w: {x}.a}}]->({a}:M)", _sc(add(**{a: "node"})), updating=True)
            if fr:
                yield Step(f"CREATE ({x})-[{fr[0]}:T]->({a}:M)", _sc(add(**{a: "node", fr[0]: "rel"})), updating=True)
            for y in nodes:
                if y != x:
                    yield Step(f"CREATE ({x})-[:T]->({y})", _sc(scope), updating=True)
                    yield Step(f"CREATE ({x})-[:T {{w: 1}}]->({y})", _sc(scope), updating=True)
                    if fr:
                        yield Step(f"CREATE ({x})-[{fr[0]}:T]->({y})", _sc(add(**{fr[0]: "rel"})), updating=True)
                    if fp:
                        yield Step(f"CREATE {fp[0]} = ({x})-[:T]->({y})", _sc(add(**{fp[0]: "path"})), updating=True)
        for sv in scalars:
            yield Step(f"CREATE ({a}:L {{k: {sv}}})", _sc(add(**{a: "node"})), updating=True)
        for mv in maps:
            yield Step(f"CREATE ({a}:L) SET {a} = {mv}", _sc(add(**{a: "node"})), updating=True)
    # --- MERGE
    if fn:
        a, b = fn
        fr = _fresh(scope, "rel")
        fp = _fresh(scope, "path")
        merges = [(f"({a}:L {{k: 1}})", add(**{a: "node"})), (f"({a})", add(**{a: "node"})), (f"({a}:L)", add(**{a: "node"})),
                  (f"({a}:L {{k: 1}})-[:T]->({b}:M {{k: 2}})", add(**{a: "node", b: "node"})),
                  (f"({a}:L {{k: 1}})<-[:T]-({b}:M {{k: 2}})", add(**{a: "node", b: "node"})),
                  (f"({a}:L {{k: $pint}})", add(**{a: "node"}))]
        if fr:
            merges.append((f"({a}:L {{k: 1}})-[{fr[0]}:T]->({b}:M {{k: 2}})", add(**{a: "node", b: "node", fr[0]: "rel"})))
        if fp:
            merges.append((f"{fp[0]} = ({a}:L {{k: 1}})-[:T]->({b}:M {{k: 2}})", add(**{a: "node", b: "node", fp[0]: "path"})))
        for pat, ns in merges:
            yield Step(f"MERGE {pat}", _sc(ns), updating=True)
            yield Step(f"MERGE {pat} ON CREATE SET {a}.c = 1", _sc(ns), updating=True)
            yield Step(f"MERGE {pat} ON MATCH SET {a}.m = 1", _sc(ns), updating=True)
            yield Step(f"MERGE {pat} ON CREATE SET {a}.c = 1 ON MATCH SET {a}.m = 2", _sc(ns), updating=True)
            yield Step(f"MERGE {pat} ON MATCH SET {a}.m = 2 ON CREATE SET {a}.c = 1", _sc(ns), updating=True)
            yield Step(f"MERGE {pat} ON CREATE SET {a} += {{c: 1}}, {a}.d = 2", _sc(ns), updating=True)
            yield Step(f"MERGE {pat} ON CREATE SET {a}:X", _sc(ns), updating=True)
        for x in nodes:
            yield Step(f"MERGE ({x})-[:T]->({a}:M {{k: 2}})", _sc(add(**{a: "node"})), updating=True)
            yield Step(f"MERGE ({x})-[:T]->(:M)", _sc(scope), updating=True)
            yield Step(f"MERGE ({a}:L {{k: {x}.a}})", _sc(add(**{a: "node"})), updating=True)
            if fr:
                yield Step(f"MERGE ({x})-[{fr[0]}:T]->({a}:M)", _sc(add(**{a: "node", fr[0]: "rel"})), updating=True)
            for y in nodes:
                if y != x:
                    yield Step(f"MERGE ({x})-[:T]->({y})", _sc(scope), updating=True)
                    yield Step(f"MERGE ({x})-[:T]-({y})", _sc(scope), updating=True)
                    if fr:
                        yield Step(f"MERGE ({x})-[{fr[0]}:T]->({y}) ON CREATE SET {fr[0]}.w = 1",
                                   _sc(add(**{fr[0]: "rel"})), updating=True)
                        yield Step(f"MERGE ({x})-[{fr[0]}:T]->({y}) ON MATCH SET {fr[0]}.w = 2",
                                   _sc(add(**{fr[0]: "rel"})), updating=True)
        for sv in scalars:
            yield Step(f"MERGE ({a}:L {{k: {sv}}})", _sc(add(**{a: "node"})), updating=True)
    # --- SET and REMOVE
    for v in nodes + rels:
        k = scope[v]
        yield Step(f"SET {v}.a = 1", _sc(scope), updating=True)
        yield Step(f"SET {v}.a = 1, {v}.b = 'x'", _sc(scope), updating=True)
        yield Step(f"SET {v}.a = {v}.b + 1", _sc(scope), updating=True)
        yield Step(f"SET {v}.a = null", _sc(scope), updating=True)
        yield Step(f"SET {v}.a = [1, 2]", _sc(scope), updating=True)
        yield Step(f"SET {v} += {{a: 1}}", _sc(scope), updating=True)
        yield Step(f"SET {v} += {{a: 1, b: null}}", _sc(scope), updating=True)
        yield Step(f"SET {v} = {{a: 1}}", _sc(scope), updating=True)
        yield Step(f"SET {v} += $map", _sc(scope), updating=True)
        yield Step(f"SET {v} = $map", _sc(scope), updating=True)
        yield Step(f"SET {v}.a = $pint", _sc(scope), updating=True)
        yield Step(f"REMOVE {v}.a", _sc(scope), updating=True)
        yield Step(f"REMOVE {v}.a, {v}.b", _sc(scope), updating=True)
        for sv in scalars:
            yield Step(f"SET {v}.a = {sv}", _sc(scope), updating=True)
            yield Step(f"SET {v}.a = {sv} + 1", _sc(scope), updating=True)
        for mv in maps:
            yield Step(f"SET {v} += {mv}", _sc(scope), updating=True)
            yield Step(f"SET {v} = {mv}", _sc(scope), updating=True)
            yield Step(f"SET {v}.a = {mv}.a", _sc(scope), updating=True)
        for lv in _of(scope, "list"):
            yield Step(f"SET {v}.a = {lv}", _sc(scope), updating=True)
        for lv in lists:
            yield Step(f"SET {v}.a = size({lv})", _sc(scope), updating=True)
        for rv in rlists:
            yield Step(f"SET {v}.a = size({rv})", _sc(scope), updating=True)
        if k == "node":
            yield Step(f"SET {v}:L", _sc(scope), updating=True)
            yield Step(f"SET {v}:L:M", _sc(scope), updating=True)
            yield Step(f"SET {v}:L, {v}.a = 1", _sc(scope), updating=True)
            yield Step(f"REMOVE {v}:L", _sc(scope), updating=True)
            yield Step(f"REMOVE {v}:L:M", _sc(scope), updating=True)
            yield Step(f"REMOVE {v}:L, {v}.a", _sc(scope), updating=True)
            for w in nodes:
                if w != v:
                    yield Step(f"SET {v}.a = {w}.a", _sc(scope), updating=True)
                    yield Step(f"SET {v} += {w}", _sc(scope), updating=True)
                    yield Step(f"SET {v} = {w}", _sc(scope), updating=True)
                    yield Step(f"SET {v}.a = 1, {w}.a = 2", _sc(scope), updating=True)
            for rv in rels:
                yield Step(f"SET {v}.a = {rv}.w", _sc(scope), updating=True)
        if k == "rel":
            for nv in nodes:
                yield Step(f"SET {v}.w = {nv}.a", _sc(scope), updating=True)
    # --- DELETE
    for v in nodes + rels:
        rest = _kill(scope, v)
        yield Step(f"DELETE {v}", _sc(rest), updating=True)
        yield Step(f"DETACH DELETE {v}", _sc(rest), updating=True)
    for pv in paths:
        rest = _kill(scope, pv)
        yield Step(f"DELETE {pv}", _sc(rest), updating=True)
        yield Step(f"DETACH DELETE {pv}", _sc(rest), updating=True)
    for lv in _of(scope, "nodes"):
        rest = _kill(scope, lv)
        yield Step(f"DETACH DELETE {lv}", _sc(rest), updating=True)
        yield Step(f"DETACH DELETE {lv}[0]", _sc(rest), updating=True)
    if len(nodes) >= 2:
        a, b = nodes[:2]
        rest = _kill(scope, a, b)
        yield Step(f"DETACH DELETE {a}, {b}", _sc(rest), updating=True)
    if nodes and rels:
        rest = _kill(scope, nodes[0], rels[0])
        yield Step(f"DELETE {rels[0]}, {nodes[0]}", _sc(rest), updating=True)
    # --- CALL (procedures the translator answers itself)
    fn1 = _fresh(scope, "node")
    if fn1:
        nb = fn1[0]
        yield Step("CALL ivg.neighbors($nid) YIELD neighbor", _sc(add(neighbor="node")))
        yield Step(f"CALL ivg.neighbors($nid) YIELD neighbor AS {nb}", _sc(add(**{nb: "node"})))
        yield Step("CALL ivg.neighbors('a') YIELD neighbor WHERE neighbor.k > 1", _sc(add(neighbor="node")))
        yield Step("CALL ivg.ppr($nids) YIELD node, score", _sc(add(node="node", score="scalar")))
        yield Step("CALL ivg.ppr($nids) YIELD node AS " + nb + ", score AS sc", _sc(add(**{nb: "node", "sc": "scalar"})))
        yield Step("CALL ivg.ppr($nids) YIELD node, score WITH node, score ORDER BY score DESC LIMIT 3",
                   _sc({"node": "node", "score": "scalar"}))


def _terminals(scope: Scope) -> List[str]:
    out: List[str] = ["RETURN count(*) AS cnt"] + (["RETURN *"] if "dead" not in scope.values() and scope else [])
    for v, k in scope.items():
        if k == "dead":
            continue
        out += [f"RETURN {v}", f"RETURN {v} AS out", f"RETURN DISTINCT {v}", f"RETURN {v} LIMIT 1", f"RETURN count({v}) AS cnt",
                f"RETURN {v}, count(*) AS cnt", f"RETURN collect({v}) AS cs"]
        if k in ("node", "rel"):
            out += [f"RETURN {v}.a", f"RETURN {v}.a AS a ORDER BY a", f"RETURN {v} ORDER BY {v}.a DESC SKIP 1 LIMIT 1",
                    f"RETURN properties({v}) AS pr", f"RETURN keys({v})",
                    f"RETURN {v}.a, count(*)", f"RETURN {v}, {v}.a AS a ORDER BY a", f"RETURN DISTINCT {v}.a"]
        if k == "node":
            out += [f"RETURN labels({v})", f"RETURN id({v})", f"RETURN {v}:L", f"RETURN {v} {{.a, .b}}",
                    f"RETURN CASE WHEN {v}:L THEN 1 ELSE 0 END AS c"]
        if k == "rel":
            out += [f"RETURN type({v})", f"RETURN startNode({v})", f"RETURN endNode({v})", f"RETURN id({v})"]
        if k == "path":
            out += [f"RETURN length({v})", f"RETURN nodes({v})", f"RETURN relationships({v})",
                    f"RETURN [x IN nodes({v}) | x.a]", f"RETURN size(nodes({v}))", f"RETURN last(nodes({v}))",
                    f"RETURN {v} ORDER BY length({v})"]
        if k == "coll":
            out += [f"RETURN size({v})", f"RETURN {v}[0]", f"RETURN head({v})"]
        if k in ("list", "nodes", "rels"):
            out += [f"RETURN size({v})", f"RETURN {v}[0]", f"RETURN {v}[0..1]", f"RETURN head({v})",
                    f"RETURN [x IN {v} | x]", f"RETURN reverse({v})"]
        if k == "rels":
            out += [f"RETURN [x IN {v} | x.w]", f"RETURN all(x IN {v} WHERE x.w > 0)", f"RETURN size({v}) AS sz ORDER BY sz"]
        if k == "nodes":
            out += [f"RETURN [x IN {v} | x.a]", f"RETURN {v}[0].a"]
        if k == "map":
            out += [f"RETURN {v}.a", f"RETURN keys({v})", f"RETURN {v}['a']"]
        if k == "scalar":
            out += [f"RETURN {v} + 1", f"RETURN {v} ORDER BY {v}", f"RETURN {v} AS a ORDER BY a DESC LIMIT 2"]
    return out


#: every kind of variable at once, as a query leaves them after a MATCH and a WITH
_RICH_PRELUDE = ("MATCH p = (n:L)-[r:T]->(m:L) MATCH (n)-[rs:T*1..2]->(k) "
                 "WITH p, n, r, m, rs, [1, 2, 3] AS l, {a: 1, b: 'x'} AS mp, 5 AS s")
_RICH_SCOPE: Scope = {"p": "path", "n": "node", "r": "rel", "m": "node", "rs": "rels", "l": "list", "mp": "map",
                      "s": "scalar"}


def _seq_queries(seed: int, scale: str) -> Iterator[Q]:
    rng = random.Random(seed)
    pair_keep = {"small": 0.04, "full": 0.35}[scale]
    triple_budget = {"small": 700, "full": 7000}[scale]
    quad_budget = {"small": 100, "full": 1500}[scale]
    carry_pairs = {"small": 500, "full": 9000}[scale]

    def emit(text: str, sc: Scope, upd: bool, tier: str, prefix: str = "") -> Q:
        """``text`` and one seeded terminal; an update clause may also end the query."""
        if not (upd and rng.random() < 0.5):
            ts = _terminals(sc)
            if ts:
                text = f"{text} {ts[rng.randrange(len(ts))]}"
        return _mk(prefix + text, tier)

    layer1 = [(st.text, dict(st.scope), st.updating) for st in _variants({}, False)]
    # a single clause then every terminal
    for text, sc, upd in layer1:
        for t in _terminals(sc) + ([None] if upd else []):
            yield _mk(text if t is None else f"{text} {t}", "seq1")
    # every ordered pair of clauses (a seeded share of them), then one terminal
    pairs: List[Tuple[str, Scope, bool]] = []
    for text, sc, upd in layer1:
        for st in _variants(sc, upd):
            pairs.append((f"{text} {st.text}", dict(st.scope), st.updating))
    for text, sc, upd in pairs:
        if rng.random() < pair_keep:
            yield emit(text, sc, upd, "seq2")
    # triples and quadruples: a seeded sample of the expansion of the pairs
    triples_keep: List[Tuple[str, Scope, bool]] = []
    for depth, budget in ((3, triple_budget), (4, quad_budget)):
        pool = pairs if depth == 3 else triples_keep
        chosen = rng.sample(range(len(pool)), min(len(pool), budget * 3))
        made = 0
        for i in chosen:
            text, sc, upd = pool[i]
            vs = list(_variants(sc, upd))
            if not vs:
                continue
            st = vs[rng.randrange(len(vs))]
            full = f"{text} {st.text}"
            if depth == 3:
                triples_keep.append((full, dict(st.scope), st.updating))
            yield emit(full, dict(st.scope), st.updating, f"seq{depth}")
            made += 1
            if made >= budget:
                break
    # carry: one prelude holding a variable of every kind, then every clause that can read them, then pairs of them
    rich1: List[Tuple[str, Scope, bool]] = []
    for st in _variants(_RICH_SCOPE, False):
        rich1.append((st.text, dict(st.scope), st.updating))
        ts = _terminals(dict(st.scope))
        for t in rng.sample(ts, min(2, len(ts))):
            yield _mk(f"{_RICH_PRELUDE} {st.text} {t}", "carry1")
        if st.updating:
            yield _mk(f"{_RICH_PRELUDE} {st.text}", "carry1")
    chosen = rng.sample(range(len(rich1)), min(len(rich1), carry_pairs))
    for i in chosen:
        text, sc, upd = rich1[i]
        vs = list(_variants(sc, upd))
        if vs:
            st = vs[rng.randrange(len(vs))]
            yield emit(f"{text} {st.text}", dict(st.scope), st.updating, "carry2", _RICH_PRELUDE + " ")


# --------------------------------------------------------------------------------------------------------------------
# tier 4: variable-length patterns and path functions in every clause

_LENGTHS = ["*", "*1", "*2", "*3", "*0", "*1..3", "*..3", "*2..", "*0..1", "*0..", "*2..2", "*1..1", "*10", "*0..0"]
_REL_BODIES = [("", ""), (":T", ""), (":T|U", ""), (":T|:U", ""), (":`a b`", ""), (":T", " {w: 1}"), ("", " {w: 1}")]


def _vlp_patterns() -> Iterator[Tuple[str, str]]:
    """(pattern text, relationship-list variable or '')."""
    for ln in _LENGTHS:
        for body, props in _REL_BODIES:
            for var in ("", "rs"):
                for left, right in (("-", "->"), ("<-", "-"), ("-", "-")):
                    yield f"(a){left}[{var}{body}{ln}{props}]{right}(b)", var


_VLP_CONTEXTS: List[Tuple[str, bool]] = [
    # (template over {PAT}, wants the relationship list var)
    ("MATCH {PAT} RETURN b", False),
    ("MATCH {PAT} RETURN count(*)", False),
    ("MATCH {PAT} RETURN DISTINCT b", False),
    ("MATCH {PAT} RETURN a, b ORDER BY b", False),
    ("MATCH {PAT} WHERE a <> b RETURN b", False),
    ("MATCH {PAT} WHERE b.k = 1 RETURN b LIMIT 1", False),
    ("OPTIONAL MATCH {PAT} RETURN b", False),
    ("MATCH (a:L) OPTIONAL MATCH {PAT} RETURN a, b", False),
    ("MATCH (a:L {{k: 1}}) MATCH {PAT} RETURN b", False),
    ("MATCH (a:L) WITH a MATCH {PAT} RETURN a, b", False),
    ("MATCH (a:L), (b:L) WITH a, b MATCH {PAT} RETURN a, b", False),
    ("MATCH (a:L) MATCH {PAT} WITH a, count(b) AS c RETURN a, c", False),
    ("MATCH (a:L) MATCH {PAT} WITH a, collect(b) AS bs RETURN a, size(bs)", False),
    ("MATCH {PAT} WITH b RETURN b", False),
    ("MATCH {PAT} WITH DISTINCT b ORDER BY b.k LIMIT 3 RETURN b", False),
    ("MATCH {PAT} SET b.x = 1", False),
    ("MATCH {PAT} SET b:M", False),
    ("MATCH {PAT} REMOVE b.x", False),
    ("MATCH {PAT} DETACH DELETE b", False),
    ("MATCH {PAT} CREATE (b)-[:T]->(:M)", False),
    ("MATCH {PAT} MERGE (b)-[:T]->(c:M)", False),
    ("MATCH {PAT} UNWIND [1, 2] AS x RETURN b, x", False),
    ("MATCH (a) WHERE EXISTS {{ MATCH {PAT} }} RETURN a", False),
    ("MATCH (a) WHERE EXISTS {{ {PAT} }} RETURN a", False),
    ("MATCH (a) RETURN [{PAT} | b.k]", False),
    ("MATCH (a) WHERE size([{PAT} | b]) > 1 RETURN a", False),
    ("MATCH (a) RETURN size([{PAT} | 1])", False),
    ("MATCH (a), (b) WHERE {PAT} RETURN a", False),
    ("MATCH (a), (b) WHERE NOT {PAT} RETURN a", False),
    ("MATCH {PAT} RETURN b UNION MATCH {PAT} RETURN b", False),
    ("MATCH {PAT} RETURN size(rs) AS n", True),
    ("MATCH {PAT} RETURN rs", True),
    ("MATCH {PAT} RETURN rs, b", True),
    ("MATCH {PAT} RETURN [x IN rs | x.w] AS ws", True),
    ("MATCH {PAT} RETURN [x IN rs | type(x)] AS ts", True),
    ("MATCH {PAT} RETURN [x IN rs | id(x)] AS ids", True),
    ("MATCH {PAT} RETURN ALL(x IN rs WHERE x.w > 0)", True),
    ("MATCH {PAT} RETURN any(x IN rs WHERE x.w > 0)", True),
    ("MATCH {PAT} RETURN none(x IN rs WHERE x.w > 0)", True),
    ("MATCH {PAT} RETURN single(x IN rs WHERE x.w > 0)", True),
    ("MATCH {PAT} RETURN reduce(t = 0, x IN rs | t + x.w)", True),
    ("MATCH {PAT} RETURN head(rs)", True),
    ("MATCH {PAT} RETURN last(rs)", True),
    ("MATCH {PAT} RETURN rs[0]", True),
    ("MATCH {PAT} RETURN rs[0].w", True),
    ("MATCH {PAT} RETURN rs[-1]", True),
    ("MATCH {PAT} RETURN rs[0..1]", True),
    ("MATCH {PAT} RETURN tail(rs)", True),
    ("MATCH {PAT} RETURN reverse(rs)", True),
    ("MATCH {PAT} UNWIND rs AS x RETURN x", True),
    ("MATCH {PAT} UNWIND rs AS x RETURN x.w, count(*)", True),
    ("MATCH {PAT} UNWIND rs AS x RETURN type(x), startNode(x), endNode(x)", True),
    ("MATCH {PAT} UNWIND rs AS x WITH x WHERE x.w > 0 RETURN x", True),
    ("MATCH {PAT} UNWIND rs AS x SET x.seen = true", True),
    ("MATCH {PAT} UNWIND rs AS x DELETE x", True),
    ("MATCH {PAT} WITH rs, b WHERE size(rs) > 1 RETURN b", True),
    ("MATCH {PAT} WITH rs AS path_rels RETURN size(path_rels)", True),
    ("MATCH {PAT} WITH collect(rs) AS all_rs RETURN size(all_rs)", True),
    ("MATCH {PAT} WITH b, rs ORDER BY size(rs) DESC LIMIT 1 RETURN b, rs", True),
    ("MATCH {PAT} WHERE size(rs) > 1 RETURN b", True),
    ("MATCH {PAT} WHERE ALL(x IN rs WHERE x.w > 0) RETURN b", True),
    ("MATCH {PAT} WHERE rs[0].w = 1 RETURN b", True),
    ("MATCH {PAT} WHERE NONE(x IN rs WHERE x.w < 0) RETURN b", True),
    ("MATCH {PAT} RETURN b ORDER BY size(rs)", True),
    ("MATCH {PAT} DELETE rs", True),
    ("MATCH {PAT} SET b.n = size(rs)", True),
]

_PATH_FUNCS = ["p", "length(p)", "nodes(p)", "relationships(p)", "size(nodes(p))", "size(relationships(p))",
               "[x IN nodes(p) | x.k]", "[x IN relationships(p) | type(x)]", "head(nodes(p))", "last(nodes(p))",
               "nodes(p)[0]", "nodes(p)[-1]", "relationships(p)[0]", "head(relationships(p))", "last(relationships(p))",
               "nodes(p)[1..]", "reverse(nodes(p))", "length(p) + 1", "p = p", "id(head(nodes(p)))",
               "[x IN nodes(p) WHERE x:L | id(x)]", "all(x IN nodes(p) WHERE x.k > 0)", "any(x IN relationships(p) WHERE x.w > 0)",
               "reduce(t = 0, x IN relationships(p) | t + x.w)", "tail(nodes(p))", "nodes(p) + nodes(p)",
               "startNode(head(relationships(p)))", "endNode(last(relationships(p)))", "{path: p}", "[p]", "collect(p)",
               "count(p)", "collect(DISTINCT length(p))", "max(length(p))"]
_PATH_POS = ["RETURN {F}", "RETURN {F} AS v", "WITH {F} AS v RETURN v", "RETURN length(p) AS len, {F} AS v ORDER BY len",
             "WITH p WHERE length(p) > 0 RETURN {F}", "RETURN DISTINCT {F}"]
_PATH_BINDERS = [
    "MATCH p = (a)-[:T*1..3]->(b)", "MATCH p = (a)-[*]->(b)", "MATCH p = (a)-[:T]->(b)", "MATCH p = (a)-->(b)-->(c)",
    "MATCH p = (a)-[:T*0..2]-(b)", "MATCH p = (a)<-[:T*1..2]-(b)", "MATCH p = shortestPath((a)-[*..5]-(b))",
    "MATCH p = allShortestPaths((a)-[:T*]->(b))", "MATCH p = (a:L {k: 1})-[:T*2]->(b:L)",
    "MATCH (a:L) OPTIONAL MATCH p = (a)-[:T*1..2]->(b)", "MATCH p = (a)-[:T*1..2]->(b) WITH p, a",
    "MATCH p = (a)-[:T*1..2]->(b) WITH p ORDER BY length(p) LIMIT 5", "MATCH p = (a) ", "MATCH p = (a)-[r:T]->(b)",
    "MATCH p = (a)-[r:T]->(b)-[:U*1..2]->(c)", "MATCH p1 = (a)-[:T]->(b), p = (b)-[:U*1..2]->(c)",
    "MATCH (a), (b) MATCH p = shortestPath((a)-[:T*..4]->(b))", "MATCH q = (a)-[:T]->(b) MATCH p = (b)-[:U*1..2]->(c)",
    "CREATE p = (a:L)-[:T]->(b:M)", "MERGE p = (a:L {k: 1})-[:T]->(b:M {k: 2})",
]


def _vlp_queries() -> Iterator[Q]:
    pats = list(_vlp_patterns())
    for tmpl, wants_rs in _VLP_CONTEXTS:
        pattern_expr = any(w in tmpl for w in ("EXISTS", "[{PAT}", "WHERE {PAT}", "NOT {PAT}"))
        for pat, var in pats:
            if wants_rs and not var:
                continue
            if not wants_rs and var and pattern_expr:
                continue
            yield _mk(tmpl.replace("{{", "{").replace("}}", "}").replace("{PAT}", pat), "vlp")
    for binder in _PATH_BINDERS:
        for pos in _PATH_POS:
            for f in _PATH_FUNCS:
                if binder.endswith("(a) ") and f != "p":
                    continue
                if f.startswith(("collect", "count", "max")) and "DISTINCT" in pos:
                    continue
                if f.startswith(("collect", "count", "max")) and pos.startswith("WITH p WHERE"):
                    continue
                yield _mk(binder + " " + pos.replace("{F}", f), "path")
    # a path built by CREATE or MERGE read back
    for f in ("length(p)", "nodes(p)", "relationships(p)", "p"):
        yield _mk(f"CREATE p = (a:L)-[:T]->(b:M) RETURN {f}", "path")
        yield _mk(f"MERGE p = (a:L {{k: 1}})-[:T]->(b:M {{k: 2}}) RETURN {f}", "path")


# --------------------------------------------------------------------------------------------------------------------
# tier 5: UNION, standalone CALL, and constructs only the vendored grammar derives

_UNION_SIDES = [
    "MATCH (n:L) RETURN n.a AS x", "MATCH (n:L) RETURN n AS x", "MATCH (n:L) RETURN DISTINCT n.a AS x",
    "MATCH (n:L) RETURN count(*) AS x", "MATCH (n:L) WITH n ORDER BY n.a LIMIT 1 RETURN n AS x",
    "UNWIND [1, 2] AS x RETURN x", "WITH 1 AS x RETURN x", "RETURN 1 AS x", "RETURN null AS x", "RETURN [1] AS x",
    "RETURN {a: 1} AS x", "MATCH (a)-[r:T]->(b) RETURN r AS x", "MATCH p = (a)-[:T*1..2]->(b) RETURN p AS x",
    "MATCH (a)-[:T*1..2]->(b) RETURN b.a AS x", "OPTIONAL MATCH (n:L) RETURN n AS x",
    "MATCH (n:L) RETURN n.a AS x ORDER BY x LIMIT 1", "CALL db.labels() YIELD label RETURN label AS x",
    "MATCH (n:L) WHERE n.a > 1 RETURN n.a AS x", "MATCH (n) WITH n.a AS x RETURN x", "MATCH (n) RETURN labels(n) AS x",
    "CREATE (n:L {a: 1}) RETURN n.a AS x", "MERGE (n:L {a: 1}) RETURN n.a AS x", "MATCH (n:L) SET n.a = 1 RETURN n.a AS x",
    "MATCH (n:L) RETURN collect(n.a) AS x", "MATCH (n:L) RETURN {k: n.a} AS x", "UNWIND $list AS x RETURN x",
    "RETURN $pint AS x", "MATCH (n:L) RETURN CASE WHEN n.a > 1 THEN 'big' ELSE 'small' END AS x",
]


def _union_queries() -> Iterator[Q]:
    for a, b in itertools.product(_UNION_SIDES, repeat=2):
        for u in ("UNION", "UNION ALL"):
            yield _mk(f"{a} {u} {b}", "union")
    for a, b, c in itertools.islice(itertools.product(_UNION_SIDES[:10], repeat=3), 0, 400, 3):
        yield _mk(f"{a} UNION {b} UNION {c}", "union")
        yield _mk(f"{a} UNION ALL {b} UNION ALL {c}", "union")


_CALLS = [
    "CALL db.labels()", "CALL db.labels() YIELD label", "CALL db.labels() YIELD label RETURN label",
    "CALL db.labels() YIELD label AS l RETURN l", "CALL db.labels() YIELD *", "CALL db.labels() YIELD label WHERE label <> 'a'",
    "CALL db.labels() YIELD label RETURN label ORDER BY label LIMIT 1", "CALL db.relationshipTypes() YIELD relationshipType",
    "CALL db.propertyKeys() YIELD propertyKey RETURN count(*)", "CALL db.labels() YIELD label WITH label ORDER BY label RETURN label",
    "CALL db.labels() YIELD label UNWIND [1] AS x RETURN label, x", "MATCH (n) CALL db.labels() YIELD label RETURN n, label",
    "MATCH (n) CALL db.labels() YIELD label WITH n, label WHERE n.a = 1 RETURN n, label",
    "UNWIND [1, 2] AS x CALL db.labels() YIELD label RETURN x, label",
    "CALL db.labels() YIELD label CREATE (n:L {name: label})", "CALL db.labels() YIELD label MATCH (n) WHERE labels(n) = [label] RETURN n",
    "CALL db.labels() YIELD label MERGE (n:L {name: label})",
    "CALL db.labels() YIELD label WITH collect(label) AS ls RETURN size(ls)",
    "CALL db.labels() YIELD label RETURN label UNION CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType AS label",
    "CALL dbms.components() YIELD name, versions, edition RETURN name",
    "CALL db.schema.nodeTypeProperties() YIELD nodeType, propertyName RETURN nodeType, propertyName",
    "CALL ivg.neighbors('a') YIELD neighbor RETURN neighbor", "CALL ivg.neighbors($nid) YIELD neighbor RETURN neighbor",
    "CALL ivg.ppr(['a']) YIELD node, score RETURN node, score ORDER BY score DESC LIMIT 3",
    "CALL ivg.ppr($nids) YIELD node, score RETURN node, score",
    "CALL ivg.degreeCentrality() YIELD node, score, degree RETURN node, degree",
]


def _call_queries() -> Iterator[Q]:
    for c in _CALLS:
        yield _mk(c, "call")
    for kw in ("db.labels", "`db`.labels", "db.`labels`"):
        yield _mk(f"CALL {kw}() YIELD label RETURN label", "call")


#: constructs the vendored grammar derives that openCypher 9 does not: GQL-style syntax, kept apart and labelled
_EXT_QUERIES = [
    "MATCH (n:A&B) RETURN n", "MATCH (n:!A) RETURN n", "MATCH (n:(A|B)&!C) RETURN n", "MATCH (n:A|B) RETURN n",
    "MATCH (n:%) RETURN n", "MATCH (n IS A) RETURN n", "MATCH (n) WHERE n IS A RETURN n", "MATCH (n) WHERE n IS A|B RETURN n",
    "MATCH (a)-[r IS T]->(b) RETURN r", "MATCH (a)-[r:T&U]->(b) RETURN r", "MATCH (a)-[:!T]->(b) RETURN b",
    "MATCH (a)-[:%]->(b) RETURN b",
    "MATCH ((a)-[:T]->(b))+ RETURN a", "MATCH ((a)-[:T]->(b)){1,3} RETURN a", "MATCH ((a)-[:T]->(b)){2} RETURN a",
    "MATCH (a) ((x)-[:T]->(y))* (b) RETURN a, b", "MATCH (a)-[:T]->+(b) RETURN b", "MATCH (a)-[:T]->*(b) RETURN b",
    "MATCH ((a)-[:T]->(b) WHERE a.k = 1)+ RETURN a", "MATCH (a) (()-[:T]->())+ (b) RETURN a, b",
    "MATCH ANY SHORTEST (a)-[:T]->+(b) RETURN b", "MATCH ALL SHORTEST (a)-[:T]->+(b) RETURN b",
    "MATCH SHORTEST 2 (a)-[:T]->+(b) RETURN b", "MATCH SHORTEST 2 GROUPS (a)-[:T]->+(b) RETURN b",
    "MATCH ANY (a)-[:T]->(b) RETURN b", "MATCH ANY 2 PATHS (a)-[:T]->(b) RETURN b", "MATCH ALL PATHS (a)-[:T]->(b) RETURN b",
    "MATCH (n WHERE n.a = 1) RETURN n", "MATCH (n:L WHERE n.a = 1) RETURN n", "MATCH (a)-[r:T WHERE r.w = 1]->(b) RETURN r",
    "MATCH (n) RETURN n OFFSET 1", "MATCH (n) RETURN ALL n.a", "MATCH (n) RETURN ALL n.a ORDER BY n.a",
    "MATCH (n) WITH ALL n.a AS a RETURN a", "MATCH (n) SET n['a'] = 1", "MATCH (n) SET (n).a = 1",
    "MATCH (n) REMOVE n['a']", "MATCH (n) WITH n OFFSET 1 RETURN n",
]

#: queries openCypher 9 derives that no other tier builds
_MISC_QUERIES = [
    "MATCH (n) RETURN n ORDER BY n.a ASCENDING", "MATCH (n) RETURN n ORDER BY n.a DESCENDING",
    "MATCH (n) RETURN n ORDER BY n.a ASCENDING, n.b DESCENDING SKIP 1 LIMIT 2",
    "MATCH (a)-[r:T|U]->(b) RETURN r", "MATCH (a)-[r:T|:U]->(b) RETURN r",
    "MATCH (n) SET n.a = 1 SET n.b = 2", "MATCH (n) SET n.a = 1 REMOVE n.b SET n:L RETURN n",
    "MATCH (n) SET n.a = 1 WITH n SET n.b = 2 RETURN n", "RETURN 1 AS v UNION RETURN 2 AS v",
    "MATCH (a), (b) CREATE (a)-[:T]->(b)<-[:U]-(a)", "MATCH (a)-[:T]->(b)<-[:U]-(c) RETURN a, c", "MATCH (a)<-[:T]->(b) RETURN a",
    "MATCH (n) WHERE n.a = 1 AND n.b = 2 RETURN n", "MATCH (n) RETURN n.a XOR true", "MATCH (n) RETURN n:A:B",
    "MATCH (n) RETURN n IS NOT NULL", "MATCH (n) WHERE n.name =~ '(?i)a.*' RETURN n", "RETURN [x IN [1, 2] | x][0]",
    "MATCH (n) RETURN n SKIP 1 LIMIT 1", "MATCH (n) RETURN n LIMIT 1 + 1", "MATCH (n) RETURN n SKIP 1 + 1 LIMIT 2 * 3",
    "MATCH (n) RETURN n LIMIT toInteger($pint)", "MATCH (n) RETURN n SKIP $pint LIMIT $lim", "MATCH (n) RETURN n LIMIT 0x2",
    "MATCH (n) RETURN n SKIP abs(-1)", "MATCH (n) RETURN n LIMIT size([1, 2])", "MATCH (n) WITH n LIMIT 1 + 1 RETURN n",
    "MATCH (n) WHERE EXISTS { (n)-->(), (n)<--() } RETURN n",
    "MATCH (n) WHERE EXISTS { MATCH (n)-->(), (n)<--() } RETURN n",
    "MATCH (n) RETURN n {.a, .b}", "MATCH (n) RETURN n {.*}", "MATCH (n) RETURN n {a: 1}", "MATCH (n) RETURN n {.a, b: 1}",
    "MATCH (n) WITH n, 1 AS x RETURN n {x}", "MATCH (n) WITH n, 1 AS x RETURN n {.a, x}", "MATCH (n) RETURN n {.*, a: 1}",
    "MATCH (n) RETURN n {a: n.a, b: n.b}", "MATCH (n) RETURN n {}", "MATCH (n)-[r]->() RETURN r {.*}", "WITH {a: 1} AS m RETURN m {.a}",
    "WITH {a: 1} AS m RETURN m {.*}", "WITH {a: 1} AS m RETURN m {b: 2, .a}",
    "MATCH (n) WITH n.a AS a RETURN a ORDER BY a SKIP 1", "MATCH (n) RETURN n.a AS a ORDER BY a SKIP 1 LIMIT 1",
    "RETURN 1 AS x UNION RETURN 2 AS x UNION RETURN 3 AS x",
    "RETURN DISTINCT 1 AS x", "MATCH (n) RETURN *", "MATCH (n) RETURN *, 1 AS one", "MATCH (n) WITH * RETURN *",
    "MATCH (n) WITH *, 1 AS one RETURN *", "MATCH (n) WITH *, n.a AS a WHERE a > 1 RETURN n",
    "MATCH (n) WITH * ORDER BY n.a LIMIT 1 RETURN n",
]


def _ext_queries() -> Iterator[Q]:
    for t in _EXT_QUERIES:
        yield _mk(t, "ext", ext=True)
    for t in _MISC_QUERIES:
        yield _mk(t, "misc")


# --------------------------------------------------------------------------------------------------------------------
# entry points

def generate(seed: int = 480, scale: str = "small") -> List[Q]:
    """The queries, deduplicated by text, in a stable order. ``scale`` is ``small`` (about 5,000, for unit tests) or
    ``full`` (tens of thousands: what the hunt ran)."""
    if scale not in ("small", "full"):
        raise ValueError("scale is 'small' or 'full'")
    seen: Dict[str, Q] = {}

    def take(it: Iterable[Q]) -> None:
        for q in it:
            seen.setdefault(q.text, q)

    take(_ident_queries(identifier_forms()))
    take(_expr_queries(include_ext=True))
    take(_seq_queries(seed, "full"))
    take(_vlp_queries())
    take(_union_queries())
    take(_call_queries())
    take(_ext_queries())
    out = list(seen.values())
    if scale == "small":
        out = _sample(out, seed)
    return out


#: how many queries of each tier the ``small`` scale keeps (a tier not listed is kept whole)
SMALL_QUOTA = {"ident": 1500, "expr": 2000, "seq1": 350, "seq2": 700, "seq3": 300, "seq4": 100, "carry1": 150,
               "carry2": 80, "vlp": 900, "path": 400, "union": 150}


def _sample(qs: List[Q], seed: int) -> List[Q]:
    """A seeded sample of each tier, in the order the full list has them."""
    rng = random.Random(seed)
    by: Dict[str, List[int]] = {}
    for i, q in enumerate(qs):
        by.setdefault(q.tier, []).append(i)
    keep = set()
    for tier in sorted(by):
        idx = by[tier]
        quota = SMALL_QUOTA.get(tier)
        keep.update(idx if quota is None or quota >= len(idx) else rng.sample(idx, quota))
    return [q for i, q in enumerate(qs) if i in keep]


# --------------------------------------------------------------------------------------------------------------------
# the documented gaps: what IVG does not take, one rule per root cause

GAPS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cypher_grammar_gaps.json")


def load_gaps(path: str = GAPS_PATH) -> List[dict]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def gap_for(q: Q, stage: str, message: str, gaps: Optional[List[dict]] = None) -> Optional[str]:
    """The id of the first documented gap that explains ``q`` failing at ``stage`` (PARSE or TRANS) with ``message``, or
    None. An ``ext`` query (a GQL form the vendored grammar adds to openCypher 9) is only explained by an ``ext`` rule,
    and any other query only by a rule that is not."""
    for r in gaps if gaps is not None else load_gaps():
        if r["ext"] != q.ext or r["stage"] != stage:
            continue
        if r["tier"] is not None and r["tier"] != q.tier:
            continue
        if r["message"] is not None and not re.search(r["message"], message):
            continue
        if r["query"] is not None and not re.search(r["query"], q.text):
            continue
        return r["id"]
    return None


def main(argv: List[str]) -> int:
    scale = "full" if "--full" in argv else "small"
    qs = generate(480, scale)
    if "--count" in argv:
        by: Dict[str, int] = {}
        for q in qs:
            by[q.tier] = by.get(q.tier, 0) + 1
        print(len(qs), by)
        return 0
    for q in qs:
        print(q.text.replace("\n", " "))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
