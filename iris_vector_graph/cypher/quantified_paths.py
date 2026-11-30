"""Parenthesised quantified path patterns, lowered to what the translator already runs (4.8.0).

`MATCH (a) ((x)-[:R]->(y)){1,3} (b)`, `MATCH ((x)-[:R]->(y)){2}`, `MATCH (a) (-[:R]->(b))+ ...`: the parser reads the group
into an `ast.PathGroup` between two nodes, and `lower_path_groups` replaces it before anything else sees the tree.

* A group of one relationship whose nodes and relationship carry nothing but names and a type (no label, property or
  WHERE) is the variable-length hop `-[r:R*low..high]->`, the form `(a)-[:R]->{1,3}(b)` already is. The group's node
  variables are lists: a path variable is named for the pattern, and the lists are `reverse(tail(reverse(nodes(p))))`
  (each repetition's first node) and `tail(nodes(p))` (its last); the relationship variable is the hop's own list.
* Any other group (several relationships, labels or properties on its nodes, a WHERE of its own) is written out once
  per repetition count, `low` to `high` of them, as fixed-length patterns. The repetitions share the node where one ends
  and the next begins; a group variable is the list of that position's nodes, `[x_1, x_2]`. Each count is one branch of
  a UNION ALL of the whole query, so a query that a UNION cannot carry (an aggregate, DISTINCT, ORDER BY, SKIP, LIMIT,
  a UNION of its own) is refused by name when the counts differ. The count is capped at `QPP_MAX_REPETITIONS`.
* A group variable a query reads is replaced where it is read by its list: the expression over the path above, or the
  list literal of the repetitions' node variables. The group's own WHERE is a WHERE of the MATCH, once per repetition.
"""

from __future__ import annotations

import copy
import dataclasses
from typing import Any, List, Optional

from . import ast
from .parser import CypherParseError

#: The most repetitions a group written out per count takes: `{1,8}` is eight branches. A group that is one
#: relationship is the variable-length hop and has the hop's own limit (100 for an open end).
QPP_MAX_REPETITIONS = 8


def _refuse(group: ast.PathGroup, why: str):
    raise CypherParseError(f"UnsupportedFeature: parenthesised path pattern: {why}", group.line, group.column)


# --- generic tree helpers ---------------------------------------------------------------------------------------------


def _walk(obj):
    """Every object in a tree of dataclasses, lists, tuples and dicts, `obj` first."""
    stack = [obj]
    while stack:
        cur = stack.pop()
        yield cur
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
        elif isinstance(cur, dict):
            stack.extend(cur.values())
        elif dataclasses.is_dataclass(cur) and not isinstance(cur, type):
            stack.extend(getattr(cur, f.name) for f in dataclasses.fields(cur))


def _mentions(obj, names: set, skip: Optional[object] = None) -> bool:
    """Whether a variable of one of `names` is read anywhere in `obj` (a pattern's own variable counts: harmless)."""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if cur is skip:
            continue
        if isinstance(cur, ast.Variable):
            if not cur.is_parameter and cur.name in names:
                return True
            continue
        if isinstance(cur, (ast.PropertyReference, ast.LabelPredicate, ast.MapProjection, ast.NodePattern,
                            ast.RelationshipPattern)):
            if cur.variable in names:
                return True
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
        elif isinstance(cur, dict):
            stack.extend(cur.values())
        elif dataclasses.is_dataclass(cur) and not isinstance(cur, type):
            stack.extend(getattr(cur, f.name) for f in dataclasses.fields(cur))
    return False


def _rename(expr, mapping: dict):
    """A copy of `expr` with each variable in `mapping` renamed (a variable read, a property of one, a label test)."""
    out = copy.deepcopy(expr)
    for node in _walk(out):
        if isinstance(node, ast.Variable) and not node.is_parameter and node.name in mapping:
            node.name = mapping[node.name]
        elif isinstance(node, (ast.PropertyReference, ast.LabelPredicate, ast.MapProjection)):
            if node.variable in mapping:
                node.variable = mapping[node.variable]
    return out


def _and(conds: List[Any]):
    out = None
    for c in conds:
        out = c if out is None else ast.BooleanExpression(ast.BooleanOperator.AND, [out, c])
    return out


# --- finding the group --------------------------------------------------------------------------------------------------


def _find_groups(q: ast.CypherQuery) -> list:
    """(part index, clause index, pattern index, relationship index) of each PathGroup of `q`'s own MATCH clauses."""
    found = []
    for pi, part in enumerate(q.query_parts):
        for ci, clause in enumerate(part.clauses):
            if not isinstance(clause, ast.MatchClause):
                continue
            for pati, pat in enumerate(clause.patterns):
                for ri, rel in enumerate(pat.relationships):
                    if isinstance(rel, ast.PathGroup):
                        found.append((pi, ci, pati, ri))
    return found


def _nested_queries(q: ast.CypherQuery):
    """(query, may take a UNION) for each query held by `q`: a CALL body, a UNION branch, a chained query."""
    for part in q.query_parts:
        for clause in part.clauses:
            if isinstance(clause, ast.SubqueryCall):
                yield clause.inner_query
    for b in q.union_queries:
        yield b.get("query") if isinstance(b, dict) else b
    yield from q.subsequent_queries


def lower_path_groups(query: ast.CypherQuery) -> ast.CypherQuery:
    """`query` with each parenthesised path pattern lowered; raises CypherParseError for one that cannot be."""
    counter = [0]
    result = _lower(query, counter, nested=False)
    for node in _walk(result):
        if isinstance(node, ast.PathGroup):  # a group where the parser did not expect one: never left unlowered
            _refuse(node, "this position is not supported")
    return result


def _lower(q: ast.CypherQuery, counter: list, nested: bool) -> ast.CypherQuery:
    # nested queries first: a group in a CALL body or a UNION branch is that query's own
    for inner in list(_nested_queries(q)):
        if inner is not None:
            _lower(inner, counter, nested=True)
    found = _find_groups(q)
    if not found:
        return q
    if len(found) > 1:
        group = q.query_parts[found[1][0]].clauses[found[1][1]].patterns[found[1][2]].relationships[found[1][3]]
        _refuse(group, "one per query is supported; write the others as relationships or as `-[:R]->{m,n}`")
    pi, ci, pati, ri = found[0]
    clause = q.query_parts[pi].clauses[ci]
    group = clause.patterns[pati].relationships[ri]
    counter[0] += 1
    tag = f"__ivg_qp{counter[0]}"
    _refuse_name_clash(clause, group)
    if _is_single_hop(group):
        _lower_single_hop(q, pi, ci, pati, ri, group, tag)
        return q
    return _lower_expanded(q, pi, ci, pati, ri, group, tag, nested)


def _refuse_name_clash(clause: ast.MatchClause, group: ast.PathGroup) -> None:
    """A group variable is a list; a node or relationship of the pattern outside the group with its name is one node."""
    inner = {n.variable for n in group.pattern.nodes if n.variable} | {
        r.variable for r in group.pattern.relationships if r.variable
    }
    outside = set()
    for pat in clause.patterns:
        outside.update(n.variable for n in pat.nodes if n.variable)
        outside.update(r.variable for r in pat.relationships if isinstance(r, ast.RelationshipPattern) and r.variable)
        for r in pat.relationships:
            if isinstance(r, ast.PathGroup) and r is not group:
                outside.update(n.variable for n in r.pattern.nodes if n.variable)
    outside.update(np.variable for np in clause.named_paths)
    clash = sorted(inner & outside)
    if clash:
        _refuse(group, f"`{clash[0]}` names a variable inside the group and one outside it: rename one")


# --- a group of one plain relationship: the variable-length hop -----------------------------------------------------


def _bare_node(n: ast.NodePattern) -> bool:
    return not (n.labels or n.properties or n.has_property_map or n.properties_param)


def _is_single_hop(group: ast.PathGroup) -> bool:
    inner = group.pattern
    rel = inner.relationships[0]
    return (
        len(inner.relationships) == 1
        and group.where is None
        and all(_bare_node(n) for n in inner.nodes)
        and not rel.properties
        and not rel.properties_param
    )


def _lower_single_hop(q, pi, ci, pati, ri, group: ast.PathGroup, tag: str) -> None:
    part = q.query_parts[pi]
    clause = part.clauses[ci]
    pat = clause.patterns[pati]
    rel = group.pattern.relationships[0]
    if group.high < group.low:
        rel.types = [ast.EMPTY_INTERVAL_TYPE]  # an empty interval (`{3,1}`) matches no path, as `*3..1` does
    else:
        rel.variable_length = ast.VariableLength(group.low, group.high)
    pat.relationships[ri] = rel
    starts, ends = group.pattern.nodes[0].variable, group.pattern.nodes[1].variable
    names = {n for n in (starts, ends) if n}
    if not names or not _group_names_read(q, names, clause):
        return
    if clause.optional:
        _refuse(
            group,
            "the variables of a group in an OPTIONAL MATCH are read through the path, which is null when nothing "
            "matched; MATCH the group and read its variables there, or read only the nodes around it",
        )
    path_var = next((np.variable for np in clause.named_paths if np.pattern is pat), None)
    if path_var is None:
        path_var = f"{tag}_p"
        clause.named_paths.append(ast.NamedPath(variable=path_var, pattern=pat))

    def nodes_of():
        return ast.FunctionCall(function_name="nodes", arguments=[ast.Variable(path_var)])

    mapping = {}
    if starts:  # the first node of each repetition: every node of the path but the last
        mapping[starts] = ast.FunctionCall(
            "reverse", [ast.FunctionCall("tail", [ast.FunctionCall("reverse", [nodes_of()])])]
        )
    if ends:  # the last node of each repetition: every node of the path but the first
        mapping[ends] = ast.FunctionCall("tail", [nodes_of()])
    _apply_mapping(q, mapping, pi, ci)


# --- binding the group variables ---------------------------------------------------------------------------------------


def _group_names_read(q, names: set, clause) -> bool:
    return _mentions(q, names, skip=clause)


def _apply_mapping(q, mapping: dict, pi: int, ci: int) -> None:
    """Replace the group variables where `q` reads them: after the MATCH (clause `ci` of part `pi`), up to the WITH that
    names what goes on (a WITH of items rebinds the name: `WITH t, x` reads `x` here and calls it `x` after), or
    through to the RETURN."""
    if not mapping:
        return
    for k in range(pi, len(q.query_parts)):
        part = q.query_parts[k]
        _substitute(part.clauses[ci + 1:] if k == pi else part.clauses, mapping)
        w = part.with_clause
        if w is not None:
            _substitute(w, mapping)
            if not w.star:
                return
    _substitute(q.return_clause, mapping)
    _substitute(q.order_by_clause, mapping)


def _substitute(obj, mapping: dict, skip=None):
    """`obj` with each read of a variable in `mapping` replaced by a copy of its expression, in place. A RETURN or WITH
    item that was the bare variable keeps its name as the alias."""
    if not mapping:
        return obj

    def fix(child):
        if isinstance(child, ast.Variable) and not child.is_parameter and child.name in mapping:
            return copy.deepcopy(mapping[child.name])
        return child

    stack = [obj]
    while stack:
        cur = stack.pop()
        if cur is skip:
            continue
        if isinstance(cur, list):
            for i, child in enumerate(cur):
                cur[i] = fix(child)
                stack.append(cur[i])
        elif isinstance(cur, dict):
            for key, child in list(cur.items()):
                cur[key] = fix(child)
                stack.append(cur[key])
        elif dataclasses.is_dataclass(cur) and not isinstance(cur, type):
            if isinstance(cur, (ast.PropertyReference, ast.LabelPredicate, ast.MapProjection)):
                target = mapping.get(cur.variable)
                if isinstance(target, ast.Variable):  # a name that is another variable now: `t.k` of `t` that is `s`
                    cur.variable = target.name
            if isinstance(cur, ast.ReturnItem) and isinstance(cur.expression, ast.Variable):
                v = cur.expression
                if not v.is_parameter and v.name in mapping and cur.alias is None:
                    cur.alias = v.name
            for f in dataclasses.fields(cur):
                child = getattr(cur, f.name)
                if isinstance(child, (list, dict)) or dataclasses.is_dataclass(child):
                    new = fix(child)
                    if new is not child:
                        setattr(cur, f.name, new)
                    stack.append(new)
    return obj


# --- any other group: written out once per repetition count -----------------------------------------------------------


def _merge_node(into: ast.NodePattern, src: ast.NodePattern, group: ast.PathGroup) -> None:
    """The constraints of `src` on the node `into`: two nodes that are one."""
    if (into.labels_or and len(into.labels) > 1) or (src.labels_or and len(src.labels) > 1):
        _refuse(group, "a label alternative (`A|B`) on a node where repetitions meet")
    if src.properties_param or into.properties_param:
        _refuse(group, "a property map from a parameter on a node of a group")
    for lab in src.labels:
        if lab not in into.labels:
            into.labels.append(lab)
    for key, val in src.properties.items():
        if key in into.properties and into.properties[key] != val:
            _refuse(group, f"two different values of `{key}` on the node where two repetitions meet")
        into.properties[key] = val
    into.has_property_map = into.has_property_map or src.has_property_map


def _branch_shape_check(q: ast.CypherQuery, group: ast.PathGroup, nested: bool, clause: ast.MatchClause) -> None:
    """A UNION ALL of the whole query is the query only when each row stands alone."""
    why = None
    if nested:
        why = "inside a CALL body, a UNION branch or a chained query"
    elif q.union_queries or q.subsequent_queries:
        why = "in a query that is already a UNION"
    elif clause.optional:
        why = "in an OPTIONAL MATCH"
    elif q.return_clause is None:
        why = "in a query with no RETURN"
    elif q.return_clause.distinct or q.order_by_clause is not None or q.skip is not None or q.limit is not None:
        why = "in a query that uses DISTINCT, ORDER BY, SKIP or LIMIT"
    elif any(isinstance(n, ast.AggregationFunction) for n in _walk(q)):
        why = "in a query that aggregates"
    else:
        for part in q.query_parts:
            w = part.with_clause
            if w is not None and (w.distinct or w.order_by_clause is not None or w.skip is not None or w.limit is not None):
                why = "in a query that uses DISTINCT, ORDER BY, SKIP or LIMIT in a WITH"
                break
    if why:
        _refuse(
            group,
            f"a group of several relationships, or with a label, a property or a WHERE on its nodes, is written out "
            f"once per repetition count and joined by UNION ALL, which cannot be {why}: fix the count (`{{2}}`), "
            f"or write the pattern with `-[:R]->{{m,n}}` where the group is one relationship",
        )


def _lower_expanded(q, pi, ci, pati, ri, group: ast.PathGroup, tag: str, nested: bool) -> ast.CypherQuery:
    low, high = group.low, group.high
    if high < low:
        # an empty interval matches nothing: a count no repetition satisfies
        _refuse(group, f"the interval {{{low},{high}}} is empty")
    if high > QPP_MAX_REPETITIONS:
        _refuse(
            group,
            f"a group of this shape is written out once per repetition, up to {QPP_MAX_REPETITIONS}; the quantifier "
            f"reaches {high if high < 100 else 'no upper bound'}: write an upper bound of at most {QPP_MAX_REPETITIONS}",
        )
    counts = list(range(low, high + 1))
    base_clause = q.query_parts[pi].clauses[ci]
    if len(counts) > 1:
        _branch_shape_check(q, group, nested, base_clause)
    if len(counts) == 1:
        return _expand_branch(q, pi, ci, pati, ri, counts[0], tag)  # in place: a nested query is lowered in place
    branches = [_expand_branch(copy.deepcopy(q), pi, ci, pati, ri, count, tag) for count in counts]
    head = branches[0]
    if len(branches) > 1:
        head.union_queries = [{"query": b, "all": True} for b in branches[1:]]
    return head


def _expand_branch(q, pi, ci, pati, ri, count: int, tag: str) -> ast.CypherQuery:
    part = q.query_parts[pi]
    clause = part.clauses[ci]
    pat = clause.patterns[pati]
    group = pat.relationships[ri]
    inner = group.pattern
    k = len(inner.relationships)
    left, right = pat.nodes[ri], pat.nodes[ri + 1]
    where_parts: List[Any] = []
    mapping: dict = {}  # group variable -> the expression that is its list

    inner_node_vars = [n.variable for n in inner.nodes]
    inner_rel_vars = [r.variable for r in inner.relationships]

    if count == 0:
        merged = copy.deepcopy(left)
        _merge_node(merged, right, group)
        merged.variable = left.variable if left.variable is not None else right.variable
        alias = None
        if left.variable is not None and right.variable is not None and left.variable != right.variable:
            alias = (right.variable, ast.Variable(left.variable))
        pat.nodes[ri: ri + 2] = [merged]
        del pat.relationships[ri]
        if alias:
            mapping[alias[0]] = alias[1]
        for v in dict.fromkeys(v for v in inner_node_vars + inner_rel_vars if v):
            mapping[v] = ast.Literal(value=[])
        return _finish_branch(q, pi, ci, pat, clause, mapping, where_parts)

    slots: List[ast.NodePattern] = []
    slot_inner: List[list] = []  # the inner node indexes (q) placed at each slot
    for i in range(count):
        for qn in range(k + 1):
            slot = i * k + qn
            if slot == len(slots):
                fresh = copy.deepcopy(inner.nodes[qn])
                fresh.variable = None  # the group's name is for the list; the node gets its own
                slots.append(fresh)
                slot_inner.append([qn])
            else:  # the node where one repetition ends and the next begins
                _merge_node(slots[slot], inner.nodes[qn], group)
                slot_inner[slot].append(qn)
    # the outer nodes are the first and last slot
    _merge_node(left, slots[0], group)
    slots[0] = left
    _merge_node(right, slots[-1], group)
    slots[-1] = right
    node_var = {}
    for slot, node in enumerate(slots):
        if node.variable is None and any(inner_node_vars[qn] for qn in slot_inner[slot]):
            node.variable = f"{tag}_n{slot}"
        node_var[slot] = node.variable
    rels: List[ast.RelationshipPattern] = []
    rel_var = {}
    for i in range(count):
        for j in range(k):
            r = copy.deepcopy(inner.relationships[j])
            if inner_rel_vars[j]:
                r.variable = f"{tag}_r{i}_{j}"
            rel_var[(i, j)] = r.variable
            rels.append(r)
    pat.nodes[ri: ri + 2] = slots
    pat.relationships[ri: ri + 1] = rels
    for i in range(count):
        mapping = {}
        for qn, name in enumerate(inner_node_vars):
            if name:
                mapping[name] = node_var[i * k + qn]
        for j, name in enumerate(inner_rel_vars):
            if name:
                mapping[name] = rel_var[(i, j)]
        if group.where is not None:
            where_parts.append(_rename(group.where, mapping))
    for qn, name in enumerate(inner_node_vars):
        if name:
            mapping[name] = ast.Literal(value=[ast.Variable(node_var[i * k + qn]) for i in range(count)])
    for j, name in enumerate(inner_rel_vars):
        if name:
            mapping[name] = ast.Literal(value=[ast.Variable(rel_var[(i, j)]) for i in range(count)])
    return _finish_branch(q, pi, ci, pat, clause, mapping, where_parts)


def _finish_branch(q, pi, ci, pat, clause, mapping: dict, where_parts: list) -> ast.CypherQuery:
    """The branch with the group's WHERE joined to the MATCH's and its variables replaced where they are read."""
    extra = _and(where_parts)
    if extra is not None:
        _add_where(q, pi, ci, extra)
    _apply_mapping(q, mapping, pi, ci)
    return q


def _add_where(q, pi: int, ci: int, cond) -> None:
    clauses = q.query_parts[pi].clauses
    if ci + 1 < len(clauses) and isinstance(clauses[ci + 1], ast.WhereClause):
        w = clauses[ci + 1]
        clauses[ci + 1] = ast.WhereClause(expression=_and([cond, w.expression]))
    else:
        clauses.insert(ci + 1, ast.WhereClause(expression=cond))
