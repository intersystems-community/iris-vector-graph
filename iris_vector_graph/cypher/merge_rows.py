"""Run a MERGE once per incoming row when the static translation cannot.

openCypher runs MERGE once per row, and each row sees what earlier rows merged.
The translator emits one static statement set per MERGE, which is right when the
pattern's values are fixed (literals, parameters, an unrolled UNWIND literal) but
not in two shapes:

* the MERGE follows a WITH and its properties are that WITH's values
  (`MATCH (n) WITH n.x AS x MERGE (:N {x: x})`, Merge1 [9], Merge9 [4]) — the
  static MERGE has one node id for all rows and no value to probe with;
* the MERGE follows a DELETE in the same part (`MATCH (a) DELETE a MERGE (b:A)`,
  Merge1 [14]) — the result is read before the DELETE, so it finds the nodes
  the DELETE removes.

For these, the query splits at the first MERGE. The prefix runs as its own query
returning the WITH's values (or `count(*)` when the MERGE reads none of them); the
suffix is then run once per row with the row's values bound in as literals.
Anything else keeps the static translation (`plan_row_merge` returns None).
"""

from __future__ import annotations

import copy
import dataclasses
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from iris_vector_graph.cypher import ast

_SCALAR = (str, int, float, bool, type(None))


def _inlinable(v, lists_ok: bool) -> bool:
    if isinstance(v, _SCALAR):
        return True
    return lists_ok and isinstance(v, list) and all(isinstance(x, _SCALAR) for x in v)


@dataclass
class RowMergePlan:
    prefix: ast.CypherQuery
    row_vars: List[str]  # prefix columns bound into the suffix; [] = count(*) rows
    suffix_parts: List[ast.QueryPart]
    return_clause: Optional[ast.ReturnClause]
    graph_context: Optional[str] = None
    # prefix column -> (variable, property) it reads; those references are inlined
    prop_refs: Dict[str, Tuple[str, str]] = dataclasses.field(default_factory=dict)
    # prefix columns bound as the prefix read them: a node property RETURN reads typed under any driver (R218), so a
    # stored string '7' is no number (4.6.0 R286); the others are re-typed from text (_prefix_value)
    typed_cols: frozenset = frozenset()
    # a list of scalars may be inlined (a CREATE stores it as a list literal; a MERGE matches on scalars only)
    lists_ok: bool = False
    # prefix column -> the node variable whose id it is; the suffix matches the node again by it (4.6.0 R292)
    node_cols: Dict[str, str] = dataclasses.field(default_factory=dict)

    def bind(self, row: Dict[str, Any]) -> Optional[ast.CypherQuery]:
        """The suffix query for one row, or None when a value cannot be inlined."""
        if any(not _inlinable(v, self.lists_ok) for v in row.values()):
            return None
        if any(row.get(c) is None for c in self.node_cols):
            return None  # a null node: the static statements answer it as before
        row = {self.prop_refs.get(k, k): v for k, v in row.items()}
        parts = [_substitute(copy.deepcopy(p), row) for p in self.suffix_parts]
        ret = None
        if self.return_clause is not None:
            items = []
            for it in self.return_clause.items:
                alias = it.alias
                if alias is None and isinstance(it.expression, ast.Variable) and (
                    it.expression.name in row
                ):
                    alias = it.expression.name
                if alias is None and isinstance(it.expression, ast.PropertyReference) and (
                    (it.expression.variable, it.expression.property_name) in row
                ):
                    alias = f"{it.expression.variable}.{it.expression.property_name}"
                items.append(
                    ast.ReturnItem(
                        expression=_substitute(copy.deepcopy(it.expression), row), alias=alias
                    )
                )
            ret = ast.ReturnClause(items=items, distinct=self.return_clause.distinct)
        for p in parts:
            for c in p.clauses:
                if isinstance(c, ast.MergeClause) and not _pattern_is_bound(c.pattern):
                    return None
                # a CREATE after the MATCH of a carried node reads that node as any MATCH ... CREATE does
                if (
                    isinstance(c, ast.CreateClause)
                    and not self.node_cols
                    and not all(_pattern_is_bound(g) for g in c.patterns)
                ):
                    return None
        q = ast.CypherQuery(query_parts=parts, return_clause=ret)
        q.graph_context = self.graph_context
        return q


def plan_row_merge(q: ast.CypherQuery, params: Optional[Dict[str, Any]]) -> Optional[RowMergePlan]:
    if q.pattern_param_maps or q.creates_named_path:
        return None  # `CREATE (n $props)`, `CREATE p = (…)`: the translator binds what this plan does not read
    params = params or {}
    if q.union_queries or q.subsequent_queries:
        return None
    q = _call_head(q)
    if q is None:
        return None
    if q.order_by_clause is not None or q.skip is not None or q.limit is not None:
        return None
    loc = _first_merge(q)
    if loc is None:
        return None
    k, j = loc
    if q.procedure_call is not None and j != 0:
        return None  # a MATCH between the call and the MERGE: the static statements
    part = q.query_parts[k]
    # The suffix is MERGEs only, and the query ends with them.
    if k != len(q.query_parts) - 1 or part.with_clause is not None:
        return None
    suffix_clauses = part.clauses[j:]
    # The MERGEs, and the SETs that follow them (`MERGE (m:L {k: j}) SET m.q = j`, 4.8.0): the SET names the node the
    # MERGE found by the row's value, which the static statements looked up by the value's name
    merges = [c for c in suffix_clauses if isinstance(c, ast.MergeClause)]
    trailing = suffix_clauses[len(merges):]
    if not merges or suffix_clauses[: len(merges)] != merges or not all(isinstance(c, ast.SetClause) for c in trailing):
        return None
    ret = q.return_clause
    if ret is not None and (ret.distinct or any(_has_agg(it.expression) for it in ret.items)):
        return None

    bound_by_suffix = set()
    for c in merges:
        bound_by_suffix |= _pattern_vars(c)
    if q.procedure_call is not None and bound_by_suffix & _yielded_names(q.procedure_call):
        return None  # a yielded node as a MERGE endpoint is that node, which a value inlined in the pattern is not
    used = set()
    for c in suffix_clauses:
        used |= _vars_in(c)
    if ret is not None:
        for it in ret.items:
            used |= _vars_in(it.expression)
    outer = used - bound_by_suffix - set(params)
    for c in trailing:
        for it in c.items:
            # a map (`SET n += row.props`) read from the rows is text by the time it is bound: static statements
            if not isinstance(it.expression, ast.PropertyReference) and _vars_in(it.value) & outer:
                return None

    head_clauses = part.clauses[:j]
    if j == 0:
        # MERGE right after a WITH that projects the values it merges on.
        if k == 0:
            return None
        w = q.query_parts[k - 1].with_clause
        if w is None or w.star:
            return None
        aliases = [_item_name(it) for it in w.items]
        if None in aliases or not outer or not outer <= set(aliases):
            return None
        if any(_has_agg(it.expression) for it in w.items):
            return None
        if not _merges_on(merges, outer):
            return None
        # Only values can be inlined: a node, relationship or path stays static, unless the MERGE patterns and the
        # RETURN read it only through its properties. Those are carried as values, as R286 carries them for a CREATE
        # (4.6.0 R296: `WITH n MERGE (:M {src: n.id})` bound n.id's AST as a parameter, "Unsupported argument type")
        graph_outer = outer & _graph_vars(q.query_parts[:k])
        refs = _outer_prop_refs(merges, ret, graph_outer, trailing) if graph_outer else set()
        if graph_outer and not refs:
            return None
        if _has_updates(q.query_parts[:k]):
            return None
        row_vars = [a for a in aliases if a in outer - graph_outer]
        prop_refs = {f"__rm{i}": r for i, r in enumerate(sorted(refs))}
        prefix = ast.CypherQuery(
            query_parts=list(q.query_parts[:k]),
            return_clause=ast.ReturnClause(
                items=[ast.ReturnItem(expression=ast.Variable(name=a), alias=a) for a in row_vars]
                + [
                    ast.ReturnItem(expression=ast.PropertyReference(variable=v, property_name=pn), alias=a)
                    for a, (v, pn) in prop_refs.items()
                ]
            ),
        )
        prefix.graph_context = q.graph_context
        prefix.procedure_call = q.procedure_call
        return RowMergePlan(
            prefix=prefix,
            row_vars=row_vars + list(prop_refs),
            suffix_parts=[ast.QueryPart(clauses=list(suffix_clauses), with_clause=None)],
            return_clause=ret,
            graph_context=q.graph_context,
            prop_refs=prop_refs,
            # a node property reads typed (R218); the WITH's other columns are re-typed from text as before
            typed_cols=frozenset(prop_refs),
        )
    elif not any(isinstance(c, ast.DeleteClause) for c in head_clauses):
        # MERGE after a MATCH in the same part whose pattern reads properties of the
        # matched rows (`MATCH (p:Person) MERGE (:City {name: p.bornIn})`, Merge1
        # [11]). The MATCH runs as a read-only prefix returning those properties.
        if not outer or _has_updates(q.query_parts[:k]):
            return None
        if not all(isinstance(c, _READING) for c in head_clauses):
            return None
        refs = _outer_prop_refs(merges, ret, outer, trailing)
        if not refs or not _merges_on(merges, {v for v, _p in refs}):
            return None
        prop_refs = {f"__rm{i}": r for i, r in enumerate(sorted(refs))}
        prefix = ast.CypherQuery(
            query_parts=list(q.query_parts[:k])
            + [ast.QueryPart(clauses=list(head_clauses), with_clause=None)],
            return_clause=ast.ReturnClause(
                items=[
                    ast.ReturnItem(
                        expression=ast.PropertyReference(variable=v, property_name=pn),
                        alias=a,
                    )
                    for a, (v, pn) in prop_refs.items()
                ]
            ),
        )
        prefix.graph_context = q.graph_context
        return RowMergePlan(
            prefix=prefix,
            row_vars=list(prop_refs),
            suffix_parts=[ast.QueryPart(clauses=list(suffix_clauses), with_clause=None)],
            return_clause=ret,
            graph_context=q.graph_context,
            prop_refs=prop_refs,
        )
    else:
        # MERGE after a DELETE in the same part, reading none of the part's rows.
        if outer:
            return None
        head_bound = _graph_vars(
            list(q.query_parts[:k])
            + [ast.QueryPart(clauses=list(head_clauses), with_clause=None)]
        )
        if bound_by_suffix & head_bound:
            # The suffix's MERGE reuses a variable the head already bound (and
            # perhaps deleted), e.g. `MATCH (a)-[t:T]->(b) DELETE t MERGE
            # (a)-[t2:T]->(b)` (Merge5 [20], [21]). That entity's identity has
            # to flow row-by-row from the head's MATCH; a bare row count can't
            # carry it, so the static translator handles the whole statement.
            return None
        if _has_updates(q.query_parts[:k]) or any(
            isinstance(c, ast.UpdatingClause) and not isinstance(c, ast.DeleteClause)
            for c in head_clauses
        ):
            return None
        row_vars = []
        prefix_parts = q.query_parts[:k] + [
            ast.QueryPart(clauses=list(head_clauses), with_clause=None)
        ]
        prefix_ret = ast.ReturnClause(
            items=[
                ast.ReturnItem(
                    expression=ast.AggregationFunction(
                        function_name="count", argument=ast.Literal(value="*")
                    ),
                    alias="__rows",
                )
            ]
        )
    prefix = ast.CypherQuery(query_parts=list(prefix_parts), return_clause=prefix_ret)
    prefix.graph_context = q.graph_context
    return RowMergePlan(
        prefix=prefix,
        row_vars=row_vars,
        suffix_parts=[ast.QueryPart(clauses=list(suffix_clauses), with_clause=None)],
        return_clause=ret,
        graph_context=q.graph_context,
    )


def plan_row_create(q: ast.CypherQuery, params: Optional[Dict[str, Any]]) -> Optional[RowMergePlan]:
    """A CREATE right after a WITH that projects the values it stores, run once per row (4.6.0 R120).

    `UNWIND range(1,500) AS i WITH i LIMIT 3 CREATE (:X {i: i})`: the translator names a CREATE's row by the `%ID` of
    the tables a MATCH joined (`_create_row_key`), and a stage's rows have none, so the static statements made one node
    for all of them and its second property insert failed with SQLCODE -119. As for a MERGE after a WITH, the prefix
    runs as a read returning the WITH's values and the CREATEs then run once per row with the row's values inlined.
    A node the WITH carries is carried as the properties the CREATE reads of it (R286), or, when the CREATE links from
    it or the RETURN reads it, as its id: the suffix matches it again by `node_id` (4.6.0 R292: `WITH n CREATE
    (n)-[:R]->(:H)` made one H for every row). A relationship or path the WITH carries keeps the static translation
    (None), as does anything whose WITH aggregates (one row, which the static statements already create once).
    """
    if q.pattern_param_maps or q.creates_named_path:
        return None  # `CREATE (n $props)`, `CREATE p = (…)`: the translator binds what this plan does not read
    params = params or {}
    if q.union_queries or q.subsequent_queries:
        return None
    q = _call_head(q)
    if q is None:
        return None
    if q.order_by_clause is not None or q.skip is not None or q.limit is not None:
        return None
    if not q.query_parts:
        return None  # a call and its RETURN: nothing follows it to write
    k = len(q.query_parts) - 1
    part = q.query_parts[k]
    if part.with_clause is not None or part.procedure_call is not None or not part.clauses:
        return None
    # 4.6.0: the reading clauses ahead of the CREATEs, when they UNWIND (`WITH collect(n.node_id) AS ids UNWIND ids AS
    # i CREATE ...`, `MATCH (n) UNWIND [1, 2] AS k CREATE (... n.node_id ...)`), run in the prefix too, and their
    # variables are the row's: the static statements gave every row one node id (SQLCODE -119) or bound `n.node_id`'s
    # AST. A query that starts with its UNWIND keeps the static unrolling (one statement set per element).
    n_head = next((i for i, c in enumerate(part.clauses) if not isinstance(c, _READING)), len(part.clauses))
    head, creates = part.clauses[:n_head], part.clauses[n_head:]
    if not creates or not all(isinstance(c, ast.CreateClause) for c in creates):
        return None
    if q.procedure_call is not None and head:
        return None  # a clause between the call and the CREATE: the static statements
    if head and k == 0 and all(isinstance(c, ast.UnwindClause) for c in head):
        return None
    if head and not any(isinstance(c, ast.UnwindClause) for c in head) and not _computes_per_row(creates):
        # a MATCH then CREATE names each row by the MATCH's rows, unless a value is a CASE or comparison the static
        # statements cannot compute (`MATCH (n) CREATE (:H {p: CASE WHEN n.k > 1 THEN 'big' END})`, <ARGUMENT ERROR>)
        return None
    if not head and k == 0:
        return None
    ret = q.return_clause
    if ret is not None and (ret.distinct or any(_has_agg(it.expression) for it in ret.items)):
        return None
    w = q.query_parts[k - 1].with_clause if k else None
    if k and (w is None or w.star):
        return None
    prefix_parts = list(q.query_parts[:k])
    aliases = [_item_name(it) for it in w.items] if w is not None else []
    if head:
        prefix_parts.append(ast.QueryPart(clauses=list(head), with_clause=None))
        aliases += [c.alias for c in head if isinstance(c, ast.UnwindClause)]
        aliases += sorted(_graph_vars([prefix_parts[-1]]) - set(aliases))
    part = ast.QueryPart(clauses=list(creates), with_clause=None)
    bound_by_suffix = set()
    for c in part.clauses:
        for g in c.patterns:
            bound_by_suffix |= {el.variable for el in list(g.nodes) + list(g.relationships) if el.variable}
    # a pattern node the WITH carries is that node, not one the CREATE makes (4.6.0 R292)
    endpoints = bound_by_suffix & set(aliases)
    if q.procedure_call is not None and endpoints:
        return None  # a yielded node as an endpoint is that node, which a value inlined in the pattern is not
    bound_by_suffix -= endpoints
    used = _vars_in(part.clauses) | endpoints
    if ret is not None:
        for it in ret.items:
            used |= _vars_in(it.expression)
    outer = used - bound_by_suffix - set(params)
    if None in aliases or not outer or not outer <= set(aliases):
        return None
    if not head and any(_has_agg(it.expression) for it in w.items):
        return None
    if _has_updates(q.query_parts[:k]):
        return None
    graph_outer = outer & _graph_vars(prefix_parts)
    # 4.6.0 R286: a node the WITH carries, read only through its properties (`WITH n CREATE (:H {v: n.k})`), is
    # carried as those values, as R120 carries `WITH n.k AS k`: the static statements bound `n.k`'s AST
    refs = _create_prop_refs(part.clauses, ret, graph_outer) if graph_outer else set()
    node_cols: Dict[str, str] = {}
    if refs is None:
        # 4.6.0 R292: a node used otherwise (an endpoint of a CREATE, read by the RETURN) is carried as its id, and the
        # suffix matches it again: `MATCH (n {node_id: <id>}) CREATE (n)-[:R]->(:H {v: n.k})`, R189's per-row form
        if not graph_outer <= _node_vars(prefix_parts) or _bare_in_props(part.clauses, graph_outer):
            return None
        node_cols = {f"__rn{i}": v for i, v in enumerate(sorted(graph_outer))}
        # where a value is a CASE or comparison, the properties the CREATE's values read are carried too, so it is
        # worked out per row; otherwise the CREATE reads the matched node as a MATCH ... CREATE does
        refs = set()
        if _computes_per_row(part.clauses):
            for c in part.clauses:
                for g in c.patterns:
                    for el in list(g.nodes) + list(g.relationships):
                        for v in (el.properties or {}).values():
                            _only_prop_refs(v, graph_outer, refs)
    row_vars = [a for a in aliases if a in outer - graph_outer]
    prop_refs = {f"__rc{i}": r for i, r in enumerate(sorted(refs))}
    prefix = ast.CypherQuery(
        query_parts=prefix_parts,
        return_clause=ast.ReturnClause(
            items=[ast.ReturnItem(expression=ast.Variable(name=a), alias=a) for a in row_vars]
            + [
                ast.ReturnItem(expression=ast.PropertyReference(variable=v, property_name=pn), alias=a)
                for a, (v, pn) in prop_refs.items()
            ]
            + [
                ast.ReturnItem(expression=ast.PropertyReference(variable=v, property_name="node_id"), alias=a)
                for a, v in node_cols.items()
            ]
        ),
    )
    prefix.graph_context = q.graph_context
    prefix.procedure_call = q.procedure_call
    clauses = list(part.clauses)
    if node_cols:
        clauses.insert(0, ast.MatchClause(patterns=[
            ast.GraphPattern(nodes=[ast.NodePattern(variable=v, properties={"node_id": ast.Variable(name=a)})])
            for a, v in node_cols.items()
        ]))
    # 4.6.0 R292: a WITH column of a node property binds as the prefix read it, as R286's property columns do (a
    # stored string '7' is no number; _prefix_value's re-typing wrote 7). The others keep it: under
    # intersystems-irispython 5.4.1 some read as text (`UNWIND range(1, 3) AS i WITH i` answers '1')
    # (an UNWIND's element is re-typed from text: under 5.4.1 a RETURN of one answers the text of a number)
    prop_cols = frozenset(a for a in row_vars if a in _node_prop_vars(q.query_parts[:k]))
    return RowMergePlan(
        prefix=prefix,
        row_vars=row_vars + list(prop_refs) + list(node_cols),
        suffix_parts=[ast.QueryPart(clauses=clauses, with_clause=None)],
        return_clause=ret,
        graph_context=q.graph_context,
        prop_refs=prop_refs,
        typed_cols=frozenset(prop_refs) | frozenset(node_cols) | prop_cols,
        lists_ok=True,
        node_cols=node_cols,
    )


def _computes_per_row(creates) -> bool:
    """Does a CREATE property value hold a CASE or a comparison (worked out per row once the row's values are in)?"""
    for c in creates:
        for g in c.patterns:
            for el in list(g.nodes) + list(g.relationships):
                if any(isinstance(n, (ast.CaseExpression, ast.BooleanExpression)) for n in _walk(el.properties or {})):
                    return True
    return False


def _create_prop_refs(creates, ret, graph_vars):
    """`{(var, prop)}` the CREATE patterns read of `graph_vars` through their property maps, or None when one is read
    another way: as a pattern's node (an endpoint), bare in a property value, or in the RETURN (a node there must be
    the one the row carried, which inlined values are not)."""
    refs: set = set()
    for c in creates:
        for g in c.patterns:
            for el in list(g.nodes) + list(g.relationships):
                if el.variable in graph_vars:
                    return None
                for v in (el.properties or {}).values():
                    if not _only_prop_refs(v, graph_vars, refs):
                        return None
    if ret is not None and _vars_in([it.expression for it in ret.items]) & graph_vars:
        return None
    return refs


# ── helpers ──────────────────────────────────────────────────────────────────

_READING = (ast.MatchClause, ast.UnwindClause, ast.WhereClause)


def _outer_prop_refs(merges, ret, outer, sets=()):
    """`{(var, prop)}` the suffix reads of `outer` variables, or None when it uses one
    other than through a property in a MERGE pattern, a SET after it or the RETURN (a bare node, or
    anything in ON CREATE / ON MATCH, cannot be inlined)."""
    refs = set()
    for c in sets:
        if not _only_prop_refs(c, outer, refs):
            return None
    for m in merges:
        if _vars_in([m.on_create, m.on_match]) & outer:
            return None
        for el in list(m.pattern.nodes) + list(m.pattern.relationships):
            if el.variable in outer:
                return None
            for v in (el.properties or {}).values():
                if not _only_prop_refs(v, outer, refs):
                    return None
    if ret is not None:
        for it in ret.items:
            if not _only_prop_refs(it.expression, outer, refs):
                return None
    return refs


def _only_prop_refs(expr, outer, refs) -> bool:
    for n in _walk(expr):
        if isinstance(n, ast.Variable) and n.name in outer:
            return False
        if isinstance(n, ast.PropertyReference) and n.variable in outer:
            refs.add((n.variable, n.property_name))
    return True


def _first_merge(q):
    for k, part in enumerate(q.query_parts):
        for j, c in enumerate(part.clauses):
            if isinstance(c, ast.MergeClause):
                return k, j
    return None


def _has_updates(parts) -> bool:
    return any(
        isinstance(c, (ast.UpdatingClause, getattr(ast, "ForeachClause", ())))
        for p in parts
        for c in p.clauses
    )


def _graph_vars(parts) -> set:
    """Variables holding a node, relationship or path, followed through WITH renames."""
    out = set()
    for p in parts:
        for n in _walk(p.clauses):
            if isinstance(n, (ast.NodePattern, ast.RelationshipPattern, ast.NamedPath)):
                if n.variable:
                    out.add(n.variable)
        if p.with_clause is not None:
            for it in p.with_clause.items:
                if isinstance(it.expression, ast.Variable) and it.expression.name in out:
                    if it.alias:
                        out.add(it.alias)
    return out


def _bare_in_props(creates, names) -> bool:
    """Does a CREATE property value use one of `names` itself (`{v: n}`), not a property of it?"""
    for c in creates:
        for g in c.patterns:
            for el in list(g.nodes) + list(g.relationships):
                for v in (el.properties or {}).values():
                    if any(isinstance(n, ast.Variable) and n.name in names for n in _walk(v)):
                        return True
    return False


def _node_vars(parts) -> set:
    """Variables holding a node (a MATCH's node pattern), followed through WITH renames; not one that is also a
    relationship or a path."""
    nodes, others = set(), set()
    for p in parts:
        for n in _walk(p.clauses):
            if isinstance(n, ast.NodePattern) and n.variable:
                nodes.add(n.variable)
            elif isinstance(n, (ast.RelationshipPattern, ast.NamedPath)) and n.variable:
                others.add(n.variable)
        if p.with_clause is not None:
            for it in p.with_clause.items:
                if isinstance(it.expression, ast.Variable) and it.expression.name in nodes and it.alias:
                    nodes.add(it.alias)
    return nodes - others


def _node_prop_vars(parts) -> set:
    """The last WITH's columns that are a node's property (`WITH n.k AS k`), followed through renames (`WITH k AS
    j`)."""
    nodes = _node_vars(parts)
    cols: set = set()
    for p in parts:
        if p.with_clause is None:
            continue
        nxt = set()
        for it in p.with_clause.items:
            name = _item_name(it)
            e = it.expression
            if (isinstance(e, ast.PropertyReference) and e.variable in nodes) or (
                isinstance(e, ast.Variable) and e.name in cols
            ):
                nxt.add(name)
        cols = nxt
    return cols


def _call_head(q: ast.CypherQuery) -> Optional[ast.CypherQuery]:
    """`q` as it is planned: a query that opens with `CALL p() YIELD ...` has its YIELD WHERE as a WITH (the translator
    reads it so), and the call is the prefix's too (4.8.0). None when a call stands inside the query, between clauses:
    those keep the static statements."""
    if q.procedure_call is None:
        return q
    if any(part.procedure_call is not None for part in q.query_parts):
        return None
    from iris_vector_graph.cypher.translator import yield_where_as_with

    return yield_where_as_with(q)


def _yielded_names(proc) -> set:
    return {item[1] if isinstance(item, tuple) else item for item in proc.yield_items or []}


def _item_name(it):
    if it.alias:
        return it.alias
    if isinstance(it.expression, ast.Variable):
        return it.expression.name
    return None


def _has_agg(expr) -> bool:
    return any(isinstance(n, ast.AggregationFunction) for n in _walk(expr))


def _walk(obj):
    if isinstance(obj, (list, tuple)):
        for x in obj:
            yield from _walk(x)
    elif isinstance(obj, dict):
        for x in obj.values():
            yield from _walk(x)
    elif dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        yield obj
        for f in dataclasses.fields(obj):
            yield from _walk(getattr(obj, f.name))


def _vars_in(obj) -> set:
    out = set()
    for n in _walk(obj):
        if isinstance(n, ast.Variable):
            out.add(n.name)
        elif isinstance(n, ast.PropertyReference):
            out.add(n.variable)
    return out


def _pattern_vars(merge) -> set:
    out = set()
    for n in merge.pattern.nodes:
        if n.variable:
            out.add(n.variable)
    for r in merge.pattern.relationships:
        if r.variable:
            out.add(r.variable)
    if merge.path_variable:
        out.add(merge.path_variable)
    return out


def _merges_on(merges, names) -> bool:
    """True when some MERGE property value reads one of `names`."""
    for m in merges:
        for el in list(m.pattern.nodes) + list(m.pattern.relationships):
            for v in (el.properties or {}).values():
                if _vars_in(v) & names:
                    return True
    return False


def _pattern_is_bound(pattern) -> bool:
    """Every property value in the pattern is a literal after substitution."""
    for el in list(pattern.nodes) + list(pattern.relationships):
        for v in (el.properties or {}).values():
            if not isinstance(v, ast.Literal):
                return False
    return True


def _substitute(obj, row):
    """Replace row variables with literals in place (returning the new node)."""
    if isinstance(obj, ast.PropertyReference):
        key = (obj.variable, obj.property_name)
        return ast.Literal(value=row[key]) if key in row else obj
    if isinstance(obj, ast.Variable):
        return ast.Literal(value=row[obj.name]) if obj.name in row else obj
    if isinstance(obj, list):
        return [_substitute(x, row) for x in obj]
    if isinstance(obj, dict):
        return {k: _substitute(v, row) for k, v in obj.items()}
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        for f in dataclasses.fields(obj):
            setattr(obj, f.name, _substitute(getattr(obj, f.name), row))
        if isinstance(obj, ast.FunctionCall):
            obj = _fold(obj)
        if isinstance(obj, (ast.FunctionCall, ast.CaseExpression, ast.BooleanExpression)):
            # a CASE, comparison or string function over the row's values is a literal too (4.6.0: `WITH i CREATE
            # (:X {p: CASE WHEN i > 1 THEN 'big' ELSE 'small' END})` left the CASE, and the row was not bound)
            from iris_vector_graph.cypher.translator import _NOT_CONSTANT, _fold_constant

            value = _fold_constant(obj)
            if value is not _NOT_CONSTANT:
                return ast.Literal(value=value)
        return obj
    return obj


_ROW_INT = re.compile(r"[-+]?\d+")
_ROW_FLOAT = re.compile(r"[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?")


def _row_number(v):
    """A row's value as CY_ARITH reads an operand of `-`, `*`, `/`, `%`: text spelling a number is that number (the
    Python API stores a number as its text, and that stored form stays a number)."""
    if isinstance(v, str):
        if _ROW_INT.fullmatch(v):
            return int(v)
        if _ROW_FLOAT.fullmatch(v):
            return float(v)
    return v


def _raise_as_opencypher(x, y, op) -> None:
    """`x op y` for `-`, `*`, `/`, `%` over a row's values raises as openCypher does (4.6.0 R297): TypeError for a value
    that is no number, ArithmeticError for an integer divided by an integer zero. Unfolded, the row could not be bound
    and the static statements bound the expression's AST ("Unsupported argument type")."""
    from iris_vector_graph.cypher.translator import _ARITH_TYPE_MSG, _ARITH_ZERO_MSG, _is_number_value

    for v in (x, y):
        if not _is_number_value(v):
            raise TypeError(_ARITH_TYPE_MSG.format(op=op))
    if op in ("/", "%") and isinstance(x, int) and isinstance(y, int) and y == 0:
        raise ZeroDivisionError(_ARITH_ZERO_MSG.format(kind="modulo" if op == "%" else "division"))


def _fold(fc):
    """Fold `__arith_<op>` over two literals; anything else is returned unchanged."""
    name = fc.function_name
    if not name.startswith("__arith_") or len(fc.arguments) != 2:
        return fc
    a, b = fc.arguments
    if not (isinstance(a, ast.Literal) and isinstance(b, ast.Literal)):
        return fc
    x, y, op = a.value, b.value, name[len("__arith_") :]
    if x is None or y is None:
        return ast.Literal(value=None)
    num = (int, float)
    if op in ("-", "*", "/", "%"):
        x, y = _row_number(x), _row_number(y)
        _raise_as_opencypher(x, y, op)
        if op in ("/", "%") and y == 0:
            # a float divided by zero is IEEE (4.6.0 R297), as the SQL answers it
            if op == "/" and x > 0:
                return ast.Literal(value=float("inf"))
            if op == "/" and x < 0:
                return ast.Literal(value=float("-inf"))
            return ast.Literal(value=float("nan"))
    if isinstance(x, bool) or isinstance(y, bool):
        return fc
    try:
        if op == "+":
            if isinstance(x, str) or isinstance(y, str):
                if isinstance(x, (str, *num)) and isinstance(y, (str, *num)):
                    return ast.Literal(value=f"{x}{y}")
                return fc
            if isinstance(x, num) and isinstance(y, num):
                return ast.Literal(value=x + y)
            return fc
        if not (isinstance(x, num) and isinstance(y, num)):
            return fc
        if op == "-":
            return ast.Literal(value=x - y)
        if op == "*":
            return ast.Literal(value=x * y)
        if op == "/" and isinstance(x, int) and isinstance(y, int):
            if y == 0:
                return fc
            q = abs(x) // abs(y)
            return ast.Literal(value=q if (x >= 0) == (y >= 0) else -q)
        if op == "%" and isinstance(x, int) and isinstance(y, int):
            if y == 0:
                return fc
            r = abs(x) % abs(y)
            return ast.Literal(value=r if x >= 0 else -r)
    except (TypeError, ValueError, OverflowError):
        return fc
    return fc


# ── UNWIND ... MERGE/CREATE ... WITH m, row ... run once per row ──────────────────────────────────────────────────────


@dataclass
class UnwindLoopPlan:
    """One query per element of the UNWIND's list, each with the element's values in place of the unwound name."""

    queries: List[ast.CypherQuery]
    # `RETURN count(*)`: the rows' counts are added (each query answers its own)
    count_only: bool = False
    return_clause: Optional[ast.ReturnClause] = None


def plan_unwind_loop(q: ast.CypherQuery, params: Optional[Dict[str, Any]]) -> Optional[UnwindLoopPlan]:
    """`UNWIND $rows AS row MERGE (m:L {id: row.id}) WITH m, row SET m.q = row.t` as a loop of single-row statements.

    The static statements unroll the UNWIND for the MERGE or CREATE, but the stage a following WITH builds still names
    the UNWIND's JSON_TABLE alias without selecting from it (SQLCODE -23), and a `row` the WITH carries cannot be read
    from the stage. openCypher runs the clauses once per row and each row sees what the rows before it wrote, which a
    query per element does: the element's values replace the unwound name (`row.id` becomes the literal) and the query
    that remains is the single-row one, which the translator handles.

    Declined (None, the static statements): a query that does not open with one UNWIND of a list the query holds (a
    literal or a parameter), whose first part does not write with a WITH after it, that reads the unwound name nowhere
    after that WITH, that has a UNION, a CALL, an ORDER BY, SKIP or LIMIT, a second UNWIND, or a RETURN other than plain
    items or a lone `count(*)`.
    """
    if q.pattern_param_maps or q.creates_named_path or q.union_queries or q.subsequent_queries:
        return None
    if q.procedure_call is not None or q.order_by_clause is not None or q.skip is not None or q.limit is not None:
        return None
    parts = q.query_parts
    if len(parts) < 2 or parts[0].with_clause is None or parts[0].procedure_call is not None:
        return None
    head = parts[0]
    if not head.clauses or not isinstance(head.clauses[0], ast.UnwindClause):
        return None
    if not any(isinstance(c, (ast.MergeClause, ast.CreateClause)) for c in head.clauses):
        return None
    if any(isinstance(c, ast.UnwindClause) for p in parts for c in p.clauses[(1 if p is head else 0):]):
        return None
    unwind = head.clauses[0]
    items = _unwind_items(unwind.expression, params or {})
    if items is None:
        return None
    names = {unwind.alias}
    for p in parts:
        w = p.with_clause
        if w is None or w.star:
            continue
        for it in w.items:
            carried = isinstance(it.expression, ast.Variable) and it.expression.name in names
            if carried and it.alias:
                names.add(it.alias)  # `WITH m, row AS r`: r is the row too
            elif not carried and it.alias in names:
                return None  # a row name bound again to something else
    after = [head.with_clause] + list(parts[1:]) + ([q.return_clause] if q.return_clause else [])
    if not (_vars_in(after) & names):
        return None
    ret = q.return_clause
    count_only = False
    if ret is not None:
        if ret.distinct:
            return None
        aggs = [it for it in ret.items if _has_agg(it.expression)]
        if aggs:
            only = ret.items[0].expression if len(ret.items) == 1 else None
            if not (
                isinstance(only, ast.AggregationFunction)
                and only.function_name.lower() == "count"
                and not only.distinct
                and isinstance(only.argument, ast.Literal)
                and only.argument.value == "*"
            ):
                return None
            count_only = True
    queries = []
    for item in items:
        bound = _bind_unwound(q, unwind, names, item)
        if bound is None:
            return None
        queries.append(bound)
    return UnwindLoopPlan(queries=queries, count_only=count_only, return_clause=ret)


#: The most rows an UNWIND of a computed list (`range(1, $n)`, a list a read returns) runs the clauses after it for, one
#: statement set per row. Longer lists raise rather than run for minutes: pass them in as a `$parameter` list of rows
#: (no limit) or write them in batches.
UNWIND_LOOP_MAX = 10_000


def _int_arg(expr, params):
    """The integer an argument of `range` works out to from literals and parameters, or None."""
    from types import SimpleNamespace

    from iris_vector_graph.cypher.translator import _NOT_CONSTANT, _fold_constant

    def sized(obj):
        # size($list) of a list parameter is its length
        if isinstance(obj, ast.FunctionCall) and obj.function_name.lower() == "size" and len(obj.arguments) == 1:
            a = obj.arguments[0]
            if isinstance(a, ast.Variable) and a.is_parameter and isinstance(params.get(a.name), (list, tuple, str)):
                return ast.Literal(value=len(params[a.name]))
        if isinstance(obj, list):
            return [sized(x) for x in obj]
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            obj = copy.copy(obj)
            for f in dataclasses.fields(obj):
                setattr(obj, f.name, sized(getattr(obj, f.name)))
        return obj

    ctx = SimpleNamespace(input_params=params, foreach_literals={}, variable_aliases={})
    v = _fold_constant(sized(expr), ctx)
    return v if v is not _NOT_CONSTANT and isinstance(v, int) and not isinstance(v, bool) else None


def _unwind_items(expr, params) -> Optional[list]:
    """The elements of a list the query holds, as Python values, or None."""
    from iris_vector_graph.cypher.translator import _is_fully_literal, _literal_to_python

    if isinstance(expr, ast.Variable) and expr.is_parameter:
        value = params.get(expr.name)
        return list(value) if isinstance(value, (list, tuple)) else None
    if isinstance(expr, ast.Literal) and isinstance(expr.value, list) and _is_fully_literal(expr):
        return list(_literal_to_python(expr))
    if isinstance(expr, ast.FunctionCall) and expr.function_name.lower() == "range" and len(expr.arguments) in (2, 3):
        ints = [_int_arg(a, params) for a in expr.arguments]
        if None in ints or (len(ints) == 3 and ints[2] == 0):
            return None
        step = ints[2] if len(ints) == 3 else 1
        count = max(0, (ints[1] - ints[0]) // step + 1)
        if count > UNWIND_LOOP_MAX:
            raise ValueError(
                f"UNWIND range({', '.join(str(i) for i in ints)}) would run the clauses after it for {count} rows, "
                f"and the limit is {UNWIND_LOOP_MAX}: write the rows in batches, or pass them as a $parameter list"
            )
        return list(range(ints[0], ints[1] + (1 if step > 0 else -1), step))
    return None


@dataclass
class UnwindSourcePlan:
    """`MATCH (s:S) WITH collect(s.k) AS ks UNWIND ks AS i MERGE ... WITH m, i SET ...`, split in two: `prefix` returns
    the list (one read-only query), `rest()` is the query from the UNWIND on with the list as the parameter `param`,
    which `plan_unwind_loop` runs one element at a time."""

    prefix: ast.CypherQuery
    name: str
    param: str
    _query: ast.CypherQuery
    _from: int

    def rest(self) -> ast.CypherQuery:
        parts = copy.deepcopy(self._query.query_parts[self._from:])
        parts[0].clauses[0].expression = ast.Variable(name=self.param, is_parameter=True)
        out = copy.copy(self._query)
        out.query_parts = parts
        return out


def plan_unwind_source(q: ast.CypherQuery, params: Optional[Dict[str, Any]]) -> Optional[UnwindSourcePlan]:
    """A WITH that names a list, then `UNWIND <that name> AS i`, then what `plan_unwind_loop` runs row by row.

    The list is something the statement does not hold until it runs (`collect(s.k)` over a MATCH), so the static
    statements lost the unwound value at the WITH after the MERGE (4.8.0: the node was written under a stringified key
    and no `q`, or the statement failed with SQLCODE -23 / -119 by how many rows were collected). The prefix is run
    first (it only reads), and what it returns is passed to the rest as a parameter.

    Declined (None): a prefix that writes, calls a procedure, or whose last WITH has a second column, a DISTINCT, a
    WHERE, an ORDER BY, a SKIP or a LIMIT; a list name the clauses after the UNWIND read again; a query whose rest
    `plan_unwind_loop` does not run per row.
    """
    if q.pattern_param_maps or q.creates_named_path or q.union_queries or q.subsequent_queries:
        return None
    if q.procedure_call is not None:
        return None
    parts = q.query_parts
    for k in range(1, len(parts)):
        c0 = parts[k].clauses[0] if parts[k].clauses else None
        if isinstance(c0, ast.UnwindClause) and isinstance(c0.expression, ast.Variable) and not c0.expression.is_parameter:
            break
    else:
        return None
    unwind = parts[k].clauses[0]
    name = unwind.expression.name
    w = parts[k - 1].with_clause
    if w is None or w.star or w.distinct or w.where_clause or w.order_by_clause or w.skip is not None or w.limit is not None:
        return None
    if len(w.items) != 1 or w.items[0].alias != name or _has_updates(parts[:k]):
        return None
    if any(p.procedure_call is not None for p in parts[:k]) or not all(
        isinstance(c, _READING) for c in parts[k - 1].clauses
    ):
        return None
    after = [parts[k].clauses[1:], parts[k].with_clause] + list(parts[k + 1:]) + [q.return_clause]
    if name in _vars_in(after):
        return None
    prefix_parts = list(parts[: k - 1]) + [ast.QueryPart(clauses=list(parts[k - 1].clauses), with_clause=None)]
    prefix = ast.CypherQuery(
        query_parts=prefix_parts,
        return_clause=ast.ReturnClause(items=[ast.ReturnItem(expression=w.items[0].expression, alias=name)]),
    )
    prefix.graph_context = q.graph_context
    plan = UnwindSourcePlan(prefix=prefix, name=name, param=f"__unwind_{name}", _query=q, _from=k)
    if plan_unwind_loop(plan.rest(), {**(params or {}), plan.param: []}) is None:
        return None
    return plan


def _bind_unwound(q, unwind, names, item) -> Optional[ast.CypherQuery]:
    """`q` for one element: no UNWIND, the unwound names replaced by the element's values, WITH items that only carried
    the row dropped. None when a name is left over."""
    from iris_vector_graph.cypher.translator import _value_as_ast

    def read(obj):
        if isinstance(obj, ast.PropertyReference) and obj.variable in names:
            return _value_as_ast(item.get(obj.property_name) if isinstance(item, dict) else None)
        if isinstance(obj, ast.Variable) and not obj.is_parameter and obj.name in names:
            return _value_as_ast(item)
        if isinstance(obj, ast.PropertyAccessExpression) and isinstance(obj.expression, ast.Variable) and (
            obj.expression.name in names
        ):
            return _value_as_ast(item.get(obj.property_name) if isinstance(item, dict) else None)
        if (
            isinstance(obj, ast.SubscriptExpression)
            and isinstance(obj.expression, ast.Variable)
            and obj.expression.name in names
            and isinstance(obj.index, ast.Literal)
            and isinstance(obj.index.value, str)
        ):
            return _value_as_ast(item.get(obj.index.value) if isinstance(item, dict) else None)
        if isinstance(obj, list):
            return [read(x) for x in obj]
        if isinstance(obj, dict):
            return {k: read(v) for k, v in obj.items()}
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            for f in dataclasses.fields(obj):
                setattr(obj, f.name, read(getattr(obj, f.name)))
        return obj

    parts = copy.deepcopy(q.query_parts)
    parts[0].clauses = parts[0].clauses[1:]
    for p in parts:
        w = p.with_clause
        if w is not None and not w.star:
            kept = [
                it for it in w.items
                if not (isinstance(it.expression, ast.Variable) and not it.expression.is_parameter
                        and it.expression.name in names)
            ]
            if not kept:
                kept = [ast.ReturnItem(expression=ast.Literal(value=1), alias="__unwound_row")]
            w.items = kept
    parts = [read(p) for p in parts]
    ret = read(copy.deepcopy(q.return_clause)) if q.return_clause is not None else None
    if _vars_in([parts, ret]) & names:
        return None
    out = ast.CypherQuery(query_parts=parts, return_clause=ret)
    out.graph_context = q.graph_context
    return out
